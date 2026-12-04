"""Check a library from a scheduled job: python health_check.py SOURCE --report health.json.

No browser and no web server. The source is captured read-only by the Source
analyzer into a private folder, the quick integrity checklist runs on that
capture, and the private folder is removed. See docs/HEALTH-CHECK.md.
"""

import argparse
from collections import defaultdict
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
import traceback
from uuid import uuid4

from analyzer import analyze_folder
from journeys import integrity
from platform_paths import default_data_directory
from report_files import save_json
import stored_json
from temporary_files import TemporaryWorkspace

ROOT = Path(__file__).resolve().parent
REPORT = 'Library Workbench health check'
SCHEMA = 1
XML, FOLDER = 'collection XML', 'library folder'
DATABASES = ('master.db', 'datafile.edb', 'extdata.edb')


def tool_version():
    """The VERSION file beside the modules, or one level up in the Windows portable layout.

    ``app.application_version`` reads the same file; importing ``app`` would
    create the data folder and the web application.
    """
    for path in (ROOT / 'VERSION', ROOT.parent / 'VERSION'):
        if path.is_file():
            return path.read_text(encoding='utf-8').strip()
    return 'development'


def data_directory(chosen):
    """``--data-dir``, or the data folder the application itself would use (computed as in ``app``)."""
    default = os.environ.get('LIBRARY_WORKBENCH_DATA_DIR', str(default_data_directory(ROOT)))
    return Path(chosen or default).expanduser().resolve()


@contextmanager
def explained(problem):
    """Turn a refused file operation into a one-line reason that names no path."""
    try:
        yield
    except OSError as error:
        raise ValueError(problem + ': ' + (error.strerror or type(error).__name__)) from error


def locate(source):
    """The absolute source path and its kind, decided before anything is created."""
    path = Path(os.path.abspath(Path(source).expanduser()))
    if not path.exists():
        raise ValueError('The source was not found. Give a rekordbox library folder or a collection XML export.')
    if path.is_file() and path.suffix.lower() == '.xml':
        return path, XML
    if path.is_dir() or path.name.casefold() in DATABASES:
        return path, FOLDER
    raise ValueError('Give a rekordbox library folder, its master.db or a collection XML export.')


def inside(path, container):
    """Whether ``path`` is ``container`` or lies in it, also through a link or another spelling of a name."""
    path = path.resolve()
    return any(place.exists() and os.path.samefile(place, container) for place in (path, *path.parents))


def read_baseline(path, kind):
    """An earlier report of the same kind of source, refused before any work starts if it cannot be compared."""
    try:
        value = json.loads(Path(path).expanduser().read_text(encoding='utf-8'))
    except FileNotFoundError:
        raise ValueError('The baseline report was not found. Run once without --baseline to create it.') from None
    except (OSError, ValueError):
        raise ValueError('The baseline report could not be read as JSON.') from None
    source = value.get('source') if isinstance(value, dict) else None
    if (
        not isinstance(source, dict)
        or value.get('report') != REPORT
        or value.get('schema') != SCHEMA
        or not isinstance(value.get('checks'), list)
        or source.get('kind') not in (XML, FOLDER)
    ):
        raise ValueError('The baseline is not a health check report written by this command.')
    if source['kind'] != kind:
        raise ValueError(
            'The baseline describes a ' + source['kind'] + ' and this source is a ' + kind + '. '
            'Counts of different kinds of source cannot be compared.'
        )
    return value


def regressions(checks, baseline):
    """Checks whose count is higher than in the baseline. A count that either report lacks is not compared."""

    def counted(value):
        return isinstance(value, int) and not isinstance(value, bool)

    before = {
        row['id']: row.get('count')
        for row in baseline['checks']
        if isinstance(row, dict) and isinstance(row.get('id'), str)
    }
    return [
        {'check': check['id'], 'title': check['title'], 'baseline': before[check['id']], 'current': check['count']}
        for check in checks
        if counted(check['count']) and counted(before.get(check['id'])) and check['count'] > before[check['id']]
    ]


def unreadable(capture):
    """Why a capture without a database result and without track metadata cannot be checked."""
    if capture.get('read_status') == 'inventory_only':
        return (
            'Legacy .edb and device export databases are not decoded. '
            'Export the collection as XML in rekordbox and check that file.'
        )
    # The analyzer states the database reader's refusal before any warning about the folder inventory.
    warnings = [row['text'] for row in capture.get('messages', []) if row.get('level') == 'warning']
    return warnings[0] if warnings else 'The source could not be read as a rekordbox library.'


def findings(snapshot, rows, checks):
    """The records behind the counts, for ``--include-paths``: titles, artists and paths as recorded."""
    tracks = snapshot['tracks']
    paths = {track['id']: track.get('current_path') for track in tracks}
    result = []
    for row in rows:
        if 'status' not in row:
            # Every row of the checklist that is not a check is a metadata consistency finding.
            named = {'path': paths.get(row['track_id'])} if row.get('track_id') else {}
            result.append({'check': 'metadata', **row, **named})
    if any(check['id'] == 'duplicate_paths' and check['count'] for check in checks):
        # Grouped as the Source analyzer counts them: slashes and letter case do not distinguish paths.
        groups = defaultdict(list)
        for track in tracks:
            if track.get('current_path'):
                groups[track['current_path'].replace('\\', '/').casefold()].append(track)
        for group in groups.values():
            if len(group) > 1:
                members = [
                    {
                        'track_id': t['id'],
                        'title': t.get('title', ''),
                        'artist': t.get('artist', ''),
                        'path': t['current_path'],
                    }
                    for t in group
                ]
                result.append({'check': 'duplicate_paths', 'section': 'repeated_path', 'tracks': members})
    # A database can hold an infinite number, which JSON cannot: such a value is reported as text.
    return json.loads(json.dumps(result), parse_constant=str)


def examine(source, data, include_paths):
    """Capture ``source`` into a private folder under ``data``, run the quick checklist, remove the folder."""
    with explained('The data folder could not be used'):
        data.mkdir(mode=0o700, parents=True, exist_ok=True)
        workspace = TemporaryWorkspace(data)
    try:
        output = workspace.folder('analyzers', uuid4().hex)
        with explained('The source could not be captured'):
            capture = analyze_folder(str(source), output, lambda *_: None)
        document = stored_json.find(output, 'comparison.json', 'metadata.json')
        if document is None and not capture.get('database'):
            raise ValueError(unreadable(capture))
        # The page offers a capture only when its track metadata was saved. A database that
        # fails its integrity or schema check has none, and still has those results to report.
        snapshot = stored_json.load(document) if document else {'tracks': []}
        _, rows = integrity(snapshot, capture, depth='quick')
    finally:
        try:
            workspace.cleanup()
        except OSError:
            print(
                'health_check: The private working copy could not be removed from the data folder. '
                'The next run, or the next start of the application, removes it.',
                file=sys.stderr,
            )
    checks = [
        {'id': row['section'], 'title': row['title'], 'status': row['status'], 'count': row['count']}
        for row in rows
        if 'status' in row
    ]
    if document:
        tracks = len(snapshot['tracks'])
    else:
        # No track metadata was read. The analyzer's own count stands in when it has one,
        # and the empty list must not be reported as clear.
        tracks = capture['database'].get('counters', {}).get('tracks')
        for check in checks:
            if check['id'] == 'metadata':
                check.update(status='not_checked', count=None)
    return checks, tracks, findings(snapshot, rows, checks) if include_paths else None


def summary(report):
    """A few lines for a job log: statuses and counts, never library content."""

    def number(count, one, many):
        return 'no ' + one if not count else '1 ' + one if count == 1 else str(count) + ' ' + many

    source, read = report['source'], report['source']['tracks']
    tracks = 'tracks not read' if read is None else '1 track' if read == 1 else str(read) + ' tracks'
    lines = ['Library Workbench ' + report['tool_version'] + ' health check: ' + source['kind'] + ', ' + tracks]
    for check in report['checks']:
        counted = '' if check['count'] is None else ' (' + str(check['count']) + ')'
        lines.append('  ' + check['title'] + ': ' + check['status'].replace('_', ' ') + counted)
    result = [number(report['issues'], 'check reports', 'checks report') + ' an issue']
    if report['baseline']:
        worse = report['baseline']['regressions']
        for row in worse:
            lines.append(
                'Baseline: ' + row['title'] + ' rose from ' + str(row['baseline']) + ' to ' + str(row['current'])
            )
        result.append(number(len(worse), 'count is', 'counts are') + ' worse than in the baseline')
    lines.append('Result: ' + '; '.join(result) + '.')
    return '\n'.join(lines)


def run(options):
    source, kind = locate(options.source)
    report_path = Path(os.path.abspath(Path(options.report).expanduser()))
    data = data_directory(options.data_dir)
    if report_path.is_dir():
        raise ValueError('Give a file name for the report, not a folder.')
    if kind == XML:
        if inside(report_path, source):
            raise ValueError('The report would replace the collection XML. Choose another file name.')
    else:
        library = source if source.is_dir() else source.parent
        if inside(report_path, library) or inside(data, library):
            raise ValueError(
                'Write the report and keep the data folder outside the library folder. '
                'Nothing is written into the source.'
            )
    baseline = read_baseline(options.baseline, kind) if options.baseline else None
    checks, tracks, details = examine(source, data, options.include_paths)
    issues = sum(check['status'] == 'issue' for check in checks)
    worse = regressions(checks, baseline) if baseline else []
    status = 1 if issues or worse else 0
    report = {
        'report': REPORT,
        'schema': SCHEMA,
        'tool_version': tool_version(),
        'created': datetime.now(timezone.utc).isoformat(timespec='seconds'),
        'depth': 'quick',
        'source': {'kind': kind, 'tracks': tracks},
        'checks': checks,
        'issues': issues,
        'baseline': None,
        'exit_status': status,
    }
    if baseline:
        report['baseline'] = {
            'created': baseline.get('created'),
            'tool_version': baseline.get('tool_version'),
            'regressions': worse,
        }
    if options.include_paths:
        report['source']['path'] = str(source)
        report['findings'] = details
    with explained('The report could not be written'):
        save_json(report_path, report)
    print(summary(report))
    return status


def arguments():
    parser = argparse.ArgumentParser(
        prog='health_check.py',
        description='Check a rekordbox library read-only and write a JSON report of statuses and counts.',
        epilog='Exit status: 0 no issue and no count worse than the baseline; 1 a check reports an issue '
        'or a count is worse than in the baseline; 2 the check could not run.',
    )
    parser.add_argument('source', help='rekordbox library folder (or its master.db) or a collection XML export')
    parser.add_argument('--report', required=True, metavar='FILE', help='where to write the JSON report')
    parser.add_argument('--baseline', metavar='FILE', help='an earlier report; a count above its count gives status 1')
    parser.add_argument(
        '--data-dir',
        metavar='DIR',
        help='folder for the private working copy, which is removed before the command ends; '
        'only an empty .temporary folder stays (default: the application data folder)',
    )
    parser.add_argument(
        '--include-paths',
        action='store_true',
        help='add the source path and the titles, artists and recorded paths behind the counts to the report',
    )
    return parser


def main(argv=None):
    options = arguments().parse_args(argv)
    try:
        return run(options)
    except ValueError as error:
        print('health_check: ' + str(error), file=sys.stderr)
    except Exception:
        # Python ends with status 1 after a traceback, which here means that a check found something.
        traceback.print_exc()
    return 2


if __name__ == '__main__':
    sys.exit(main())

"""Check a library from a scheduled job: python health_check.py SOURCE --report health.json.

No browser and no web server. The source is captured read-only by the Source
analyzer into a private folder, the quick integrity checklist runs on that
capture, and the private folder is removed. See docs/HEALTH-CHECK.md.
"""

import argparse
from collections import defaultdict
from contextlib import closing, contextmanager
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import signal
from stat import S_ISDIR, S_ISREG
import sys
import threading
import traceback
from uuid import uuid4

try:
    from analyzer import analyze_folder
    from journeys import integrity
    from platform_paths import default_data_directory, frozen_macos_bundle
    from report_files import save_json
    import stored_json
    from temporary_files import TemporaryWorkspace
except Exception as error:
    # Reported by main(). Left to Python, it would end with status 1, which here means a finding.
    UNAVAILABLE = error
else:
    UNAVAILABLE = None

ROOT = Path(__file__).resolve().parent
REPORT = 'Library Workbench health check'
SCHEMA = 1
XML, FOLDER = 'collection XML', 'library folder'
DATABASES = ('master.db', 'datafile.edb', 'extdata.edb')
# The modules of this checkout that a run imports, also through other modules. When one of them cannot be
# imported, the checkout is incomplete and installing packages does not help. test_health_check keeps it complete.
OWN_MODULES = frozenset(
    '''
    analyzer asset_formats cleanup_capture cloud_file_status cue_colours database_journals duplicate_evidence engine ffmpeg_decoder
    hot_cue_banks journey_templates journeys library_checks localization media metadata_concurrency metadata_export
    metadata_overrides migration_readiness native_embedding native_export native_grid path_cache platform_paths playback_preview
    preview_formats report_files report_limits report_pages research_capture resource_policy source_insights stems_formats storage_errors
    storage_sizes stored_json sync_state temporary_files track_playback track_tags user_message waveform_evidence workbench_store
    history_store library_history history_batches history_journal history_maintenance history_watch
    history_plan history_cloud history_routes cloud_twins rekordbox_unreadable
    xml_analysis grid_relation
    '''.split()
)
READER = 'The private database copy could not be read with the available database reader'
# The classes of the database reader's own errors, in sqlite3 and in SQLCipher.
DATABASE_ERRORS = frozenset(
    'DatabaseError DataError IntegrityError InternalError NotSupportedError OperationalError ProgrammingError'.split()
)
# SQLite's text for these result codes is a constant of the library (sqlite3_errstr): it never quotes a stored value.
READER_MESSAGES = (
    'file is not a database',
    'database disk image is malformed',
    'unable to open database file',
    'disk I/O error',
    'database or disk is full',
    'database is locked',
    'out of memory',
)


def tool_version():
    """The VERSION file beside the modules, or one level up in the Windows portable layout.

    ``app.application_version`` reads the same file; importing ``app`` would
    create the data folder and the web application.
    """
    candidates = [ROOT / 'VERSION', ROOT.parent / 'VERSION']
    bundle = frozen_macos_bundle()
    if bundle is not None:
        candidates.insert(0, bundle / 'Contents' / 'Resources' / 'VERSION')
    for path in candidates:
        if path.is_file():
            return path.read_text(encoding='utf-8').strip()
    return 'development'


def absolute(text):
    """The absolute path of a command-line value. ``~`` stays as written when its account is not known."""
    return Path(os.path.abspath(os.path.expanduser(text)))


def data_directory(chosen):
    """``--data-dir``, or the data folder the application itself would use (computed as in ``app``)."""
    default = os.environ.get('LIBRARY_WORKBENCH_DATA_DIR', str(default_data_directory(ROOT)))
    return Path(os.path.expanduser(chosen or default)).resolve()


def reason(error):
    """What the operating system said about a refused file operation, without the path."""
    return error.strerror or type(error).__name__


@contextmanager
def explained(problem):
    """Turn a refused file operation into a one-line reason that names no path."""
    try:
        yield
    except OSError as error:
        raise ValueError(problem + ': ' + reason(error)) from error


class Stopped(KeyboardInterrupt):
    """A stop request: Ctrl+C, SIGTERM or SIGHUP. Like its base it is no ``Exception``, so no reader swallows it."""


@contextmanager
def stop_requests(standalone=False):
    """Answer a stop request with ``Stopped`` instead of ending at once, so that the private copy is removed.

    Only the first request is answered: a repeated one would interrupt the removal that the first
    began. Once the report is being written (the yielded function was called), a request no longer
    stops the run: its result stands. After an answered request, or a request that came too late,
    the process is ending, so the requests stay ignored until it has ended. So do they after any
    run when this module runs as the command, whose process ends with the run. A request that the
    job was started to ignore (``nohup``) stays ignored. Requests reach the main thread only, so
    nothing is changed when the command runs in another thread.
    """
    answered, late, settled = [], [], []

    def stop(number, frame):
        if settled:
            late.append(number)
        elif not answered:
            answered.append(number)
            raise Stopped

    previous = {}
    if threading.current_thread() is threading.main_thread():
        for name in ('SIGINT', 'SIGTERM', 'SIGHUP'):
            number = getattr(signal, name, None)
            # None stands for a handler that was not set from Python and could not be put back.
            if number is not None and signal.getsignal(number) not in (signal.SIG_IGN, None):
                previous[number] = signal.signal(number, stop)
    try:
        yield lambda: settled.append(True)
    finally:
        # Python takes a moment to end after a large library; a request then must not change the status.
        ending = answered or late or standalone
        for number, handler in previous.items():
            # Ignored at the level of the system: the interpreter drops handlers of Python's own as it ends.
            signal.signal(number, signal.SIG_IGN if ending else handler)


def file_mode(path):
    """The type of what is at ``path``, or None when nothing is there.

    Any other answer of the system is raised. ``Path.exists`` and ``Path.is_dir`` raise or hide
    a refusal depending on the Python version, so they cannot tell "absent" from "may not look".
    """
    try:
        return os.stat(path).st_mode
    except (FileNotFoundError, NotADirectoryError, ValueError):
        return None


def locate(source):
    """The absolute source path, its kind and what must stay unwritten: the XML file or the library folder."""
    path = absolute(source)
    found = file_mode(path)
    if found is None:
        raise ValueError('The source was not found. Give a rekordbox library folder or a collection XML export.')
    if S_ISREG(found) and path.suffix.lower() == '.xml':
        return path, XML, path
    if S_ISDIR(found):
        return path, FOLDER, path
    if path.name.casefold() in DATABASES:
        return path, FOLDER, path.parent
    raise ValueError('Give a rekordbox library folder, its master.db or a collection XML export.')


def inside(path, container):
    """Whether ``path`` is ``container`` or lies in it, also through a link or another spelling of a name."""
    path = path.resolve()
    return any(file_mode(place) is not None and os.path.samefile(place, container) for place in (path, *path.parents))


def same_source(recorded, current, kind):
    """Whether two source paths name one source, also through a link or another spelling of a name.

    A library is its folder, whether the folder or the database in it was given.
    """

    def named(path):
        path = Path(path)
        return os.path.normcase(path.parent if kind == FOLDER and path.name.casefold() in DATABASES else path)

    recorded, current = named(recorded), named(current)
    try:
        return recorded == current or os.path.samefile(recorded, current)
    except (OSError, ValueError):
        return False


def read_baseline(path, kind, current):
    """An earlier report for the source at ``current``, refused before any work starts if it cannot be compared.

    Only a report written with ``--include-paths`` says where its source was. Any other report
    of the same kind of source is accepted.
    """
    try:
        value = json.loads(Path(os.path.expanduser(path)).read_text(encoding='utf-8'))
    except FileNotFoundError:
        raise ValueError('The baseline report was not found. Run once without --baseline to create it.') from None
    except OSError as error:
        raise ValueError('The baseline report could not be read: ' + reason(error)) from None
    except ValueError:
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
    if isinstance(source.get('path'), str) and not same_source(source['path'], current, kind):
        raise ValueError(
            'The baseline was written for another source. '
            'Give the baseline of this source, or create a new one without --baseline.'
        )
    return value


def regressions(checks, tracks, baseline):
    """What is worse than in the baseline. A count that either report lacks is not compared.

    Worse is a check with a higher count, and a source without any track where the baseline had
    tracks: every count of an empty library is 0, so no check would report that loss.
    """

    def counted(value):
        return isinstance(value, int) and not isinstance(value, bool)

    before = {
        row['id']: row.get('count')
        for row in baseline['checks']
        if isinstance(row, dict) and isinstance(row.get('id'), str)
    }
    worse = [
        {'check': check['id'], 'title': check['title'], 'baseline': before[check['id']], 'current': check['count']}
        for check in checks
        if counted(check['count']) and counted(before.get(check['id'])) and check['count'] > before[check['id']]
    ]
    had = baseline['source'].get('tracks')
    if counted(tracks) and tracks == 0 and counted(had) and had > 0:
        worse.insert(0, {'check': 'tracks', 'title': 'Tracks', 'baseline': had, 'current': 0})
    return worse


def unimportable(name):
    """Why a module could not be imported, with what to do: a module of this checkout, or a package."""
    if name and (name.partition('.')[0] in OWN_MODULES or (ROOT / (name.partition('.')[0] + '.py')).is_file()):
        return (
            'the module ' + name + ' of this checkout could not be imported. '
            'The checkout is incomplete: update it or download it again.'
        )
    return (
        'the module ' + name if name else 'a module'
    ) + ' could not be imported. Install the packages in requirements.txt for this Python.'


def unreadable(capture):
    """Why a capture without a database result and without track metadata cannot be checked."""
    if capture.get('read_status') == 'inventory_only':
        return (
            'Legacy .edb and device export databases are not decoded. '
            'Export the collection as XML in rekordbox and check that file.'
        )
    # The analyzer states the database reader's refusal before any warning about the folder inventory.
    warnings = [row['text'] for row in capture.get('messages', []) if row.get('level') == 'warning']
    if capture.get('read_status') == 'unsupported':
        # The reader's own words can quote a stored value, such as a title it could not decode or the name of a
        # table. Only a module name, or a whole message that is one of SQLite's constant texts, is repeated.
        error = capture.get('read_error', 'error')
        if any('Could not decode to UTF-8' in text for text in warnings):
            return 'The private database copy could not be read: a stored text value is not valid UTF-8.'
        if error in ('ImportError', 'ModuleNotFoundError') and capture.get('read_error_module'):
            return 'The private database copy could not be read: ' + unimportable(capture['read_error_module'])
        if error in DATABASE_ERRORS:
            for message in READER_MESSAGES:
                if READER + ': ' + message in warnings:
                    return READER + ': ' + message + '.'
        return READER + ' (' + error + ').'
    return warnings[0] if warnings else 'The source could not be read as a rekordbox library.'


def quiet_database_library():
    """SQLCipher writes lines of its own to standard error when it refuses a database; one line gives the reason."""
    try:
        from sqlcipher3 import dbapi2
    except ImportError:
        return  # The database reader then gives the reason itself.
    with closing(dbapi2.connect(':memory:')) as db:
        # The level applies to the whole process, not to this connection only.
        db.execute('PRAGMA cipher_log_level = NONE').fetchall()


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
        quiet_database_library()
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
        # A stop request ends the run through this removal. Should the one request that is answered
        # arrive during the removal itself, the workspace removes the folder when the process ends.
        try:
            workspace.cleanup()
        except OSError:
            complain(
                'The private working copy could not be removed from the data folder. '
                'The next run, or the next start of the application, removes it.'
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
    database = capture.get('database') or {}
    storage = {
        'storage': database.get('storage_statistics'),
        'cloud_sync': database.get('cloud_sync'),
        'cloud_twins': database.get('cloud_twins'),
        'owning_devices': database.get('owning_devices'),
        'rekordbox_unreadable': database.get('rekordbox_unreadable'),
    }
    return checks, tracks, findings(snapshot, rows, checks) if include_paths else None, storage


def ffmpeg_found():
    """Whether an FFmpeg the player can use is installed; it is looked for, never run on library files."""
    import ffmpeg_decoder

    return ffmpeg_decoder.locate() is not None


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
            moved = ' rose from ' if row['current'] > row['baseline'] else ' fell from '
            lines.append('Baseline: ' + row['title'] + moved + str(row['baseline']) + ' to ' + str(row['current']))
        result.append(number(len(worse), 'count is', 'counts are') + ' worse than in the baseline')
    stats = report.get('database_statistics')
    if stats and stats.get('free_pages') is not None:
        lines.append(
            'Database free pages: '
            + str(stats['free_pages'])
            + ' of '
            + str(stats['page_count'])
            + ' (information only)'
        )
        lines.append(
            'Planner statistics: '
            + ('present' if stats['planner_statistics_present'] else 'absent')
            + '; '
            + str(len(stats['low_cardinality_indexes']))
            + ' index(es) lead with a column of 20 or fewer values (information only)'
        )
    sync = report.get('cloud_sync')
    if sync:
        waiting = sync.get('pending_rows')
        lines.append(
            'Cloud Library Sync: last sync '
            + (sync.get('last_sync_time') or 'unknown')
            + '; '
            + ('changes not compared' if waiting is None else number(waiting, 'change', 'changes') + ' not uploaded')
            + ' (information only)'
        )
    owners = report.get('owning_devices') or []
    if len(owners) > 1:
        lines.append(
            'Owners: '
            + str(len(owners))
            + ' devices; '
            + ', '.join(
                (row.get('name') or row.get('device_id') or 'unknown') + ' ' + str(row['tracks']) for row in owners
            )
            + ' (information only)'
        )
    twins = report.get('cloud_twins')
    if twins:
        lines.append('Cloud twins: ' + number(twins['pairs'], 'pair', 'pairs') + ' (information only)')
    unread = report.get('rekordbox_unreadable')
    if unread:
        lines.append('Not read by rekordbox: ' + number(unread['count'], 'entry', 'entries') + ' (information only)')
    lines.append('FFmpeg for the player: ' + ('found' if report['player']['ffmpeg'] else 'not found'))
    lines.append('Result: ' + '; '.join(result) + '.')
    return '\n'.join(lines)


def run(options, settled=lambda: None):
    """Check the source and write the report. ``settled`` is called when the report is about to be written."""
    # Every path is looked at before anything is created. A folder that the account may not
    # enter refuses these looks, and that is a reason to give, not an error of the command.
    with explained('The source could not be read'):
        source, kind, protected = locate(options.source)
    report_path = absolute(options.report)
    data = data_directory(options.data_dir)
    with explained('The report location could not be used'):
        if S_ISDIR(file_mode(report_path) or 0):
            raise ValueError('Give a file name for the report, not a folder.')
        # The report replaces the entry in its folder, also a link that leads out of the library folder.
        report_inside = inside(report_path, protected) or inside(report_path.parent, protected)
    with explained('The data folder could not be used'):
        data_inside = kind == FOLDER and inside(data, protected)
    if kind == XML and report_inside:
        raise ValueError('The report would replace the collection XML. Choose another file name.')
    if report_inside or data_inside:
        raise ValueError(
            'Write the report and keep the data folder outside the library folder. Nothing is written into the source.'
        )
    bundle = frozen_macos_bundle()
    if bundle is not None:
        with explained('The output locations could not be used'):
            if inside(report_path, bundle) or inside(report_path.parent, bundle) or inside(data, bundle):
                raise ValueError(
                    'Write the report and keep the data folder outside the signed macOS application bundle.'
                )
    baseline = read_baseline(options.baseline, kind, source) if options.baseline else None
    checks, tracks, details, statistics = examine(source, data, options.include_paths)
    issues = sum(check['status'] == 'issue' for check in checks)
    worse = regressions(checks, tracks, baseline) if baseline else []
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
        # Whether the player bar of this computer can decode formats the browser cannot, with an installed FFmpeg.
        'player': {'ffmpeg': ffmpeg_found()},
        # Information only, never an issue or a baseline regression: how full the file is and what the query planner knows.
        'database_statistics': statistics['storage'],
        # Information only: Cloud Library Sync counters from agentRegistry, read by an allow-list (#269).
        'cloud_sync': statistics['cloud_sync'],
        # Information only: cloud entries uploaded from a file that a local entry still uses (#263).
        'cloud_twins': statistics['cloud_twins'],
        # Information only: entries rekordbox never read, with FileType 0 and no length (#283).
        'rekordbox_unreadable': statistics['rekordbox_unreadable'],
        # Information only: entries per owning device (djmdContent.DeviceID). Another device's local paths can look
        # missing here, and rekordbox's own XML export covers only this database's entries (#254).
        'owning_devices': statistics['owning_devices'],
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
    text = summary(report)
    # From here on the result is that of the report: a stop request no longer ends the run with status 2,
    # which would say that no report was written.
    settled()
    with explained('The report could not be written'):
        save_json(report_path, report)
    try:
        print(text, flush=True)
    except OSError as error:
        # The report is written, so its status stands: a full disk or a closed pipe takes the output only.
        discard(sys.stdout)
        complain('The summary could not be printed: ' + reason(error) + '. The report was written.')
    return status


def complain(text):
    """Write one line on standard error, if it can be written: a full disk there must not change the exit status."""
    if sys.stderr is None:
        return  # Standard error is closed. print(file=None) would write the line on standard output.
    to_standard_error(lambda: print('health_check: ' + text, file=sys.stderr))


def to_standard_error(write):
    """Call ``write``, which writes to standard error, and flush it. What cannot be written goes to the null device."""
    try:
        write()
        if sys.stderr is not None:
            sys.stderr.flush()
    except OSError:
        discard(sys.stderr)


def discard(stream):
    """Send what ``stream`` still holds to the null device, so that Python does not fail on it again and exit with 120."""
    if stream is None:
        return  # A closed standard stream: Python sets it to None and writes nothing to it at the end.
    try:
        null = os.open(os.devnull, os.O_WRONLY)
        try:
            os.dup2(null, stream.fileno())
        finally:
            os.close(null)
    except (OSError, ValueError):
        pass  # Not a file of the system, such as a captured stream: nothing is written at the end.


def arguments(prog='health_check.py'):
    parser = argparse.ArgumentParser(
        prog=prog,
        description='Check a rekordbox library read-only and write a JSON report of statuses and counts.',
        epilog='Exit status: 0 no issue and no count worse than the baseline; 1 a check reports an issue '
        'or a count is worse than in the baseline; 2 the check could not run.',
    )
    parser.add_argument('source', help='rekordbox library folder (or its master.db) or a collection XML export')
    parser.add_argument('--report', required=True, metavar='FILE', help='where to write the JSON report')
    parser.add_argument(
        '--baseline',
        metavar='FILE',
        help='an earlier report of this source; a count above its count, or a library without any track left, '
        'gives status 1',
    )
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


def main(argv=None, *, standalone=False, prog='health_check.py'):
    # Every line of a run that ends with status 2 goes through complain() or to_standard_error(): standard
    # error on a full disk would otherwise end the process with status 1 or 120.
    try:
        options = arguments(prog).parse_args(argv)
    except SystemExit:
        to_standard_error(lambda: None)  # The usage that argparse could not write.
        raise
    if isinstance(UNAVAILABLE, ImportError):
        complain('The command could not start: ' + unimportable(UNAVAILABLE.name))
        return 2
    if UNAVAILABLE is not None:
        to_standard_error(lambda: traceback.print_exception(UNAVAILABLE))
        return 2
    try:
        with stop_requests(standalone) as settled:
            return run(options, settled)
    except ValueError as error:
        complain(str(error))
    except OSError as error:
        # The system refused a file operation outside the explained steps: a reason, not a defect.
        complain('The check could not run: ' + reason(error))
    except KeyboardInterrupt:
        complain('The check was stopped before it finished.')
    except ImportError as error:
        # A module that only the run imports, such as the reader of a collection XML.
        complain('The check could not run: ' + unimportable(error.name))
    except Exception:
        # Python ends with status 1 after a traceback, which here means that a check found something.
        to_standard_error(traceback.print_exc)
    return 2


if __name__ == '__main__':
    sys.exit(main(standalone=True))

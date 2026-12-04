"""Resolve captured collections without opening a user's original database."""
import json
import re

from research_capture import capture_workspace
from workbench_store import Store


def capture_label(report):
    """Name an uploaded copy by its file name ahead of its format; other captures keep the format."""
    form = report.get('format', 'Saved source capture')
    return report['name'] + ' · ' + form if report.get('name') else form


def capture_files(owner, source):
    """The metadata and report files of an ordinary saved capture, or None."""
    folder = owner.DATA / 'analyzers' / source[8:]
    if folder.is_symlink():
        raise ValueError('Choose an ordinary saved capture')
    path = folder / 'comparison.json'
    if not path.is_file():
        path = folder / 'metadata.json'
    report_path = folder / 'report.json'
    if path.is_file() and report_path.is_file() and not path.is_symlink() and not report_path.is_symlink():
        return path, report_path
    return None


def heading(owner, source):
    """Scope and label of saved evidence, without decoding its tracks.

    Status requests run on most view changes; ``resolve`` costs time in
    proportion to the library. A snapshot's row carries the same scope and
    label as its payload, and a capture's come from its small report.
    """
    if isinstance(source, str) and source.startswith('snapshot:'):
        with Store(owner.DATA / 'workbench-sidecar.sqlite3').connection() as db:
            row = db.execute('SELECT scope_key,label FROM snapshots WHERE id=?', (source[9:],)).fetchone()
        if not row:
            raise ValueError('Choose a saved Library lab snapshot')
        return {'scope_key': row['scope_key'], 'label': row['label']}
    if isinstance(source, str) and re.fullmatch(r'capture:[a-f0-9]{32}', source):
        files = capture_files(owner, source)
        if files:
            report = json.loads(files[1].read_text(encoding='utf-8'))
            return {'scope_key': source, 'label': capture_label(report)}
    raise ValueError('Choose a loaded workspace or saved collection snapshot')


def resolve(owner, source):
    if source == 'workspace':
        session = owner.current()
        result = capture_workspace(session['catalog'], 'session:' + session['id'])
        result.update(label=session['name'], captured=None)
        return result
    if isinstance(source, str) and source.startswith('snapshot:'):
        return Store(owner.DATA / 'workbench-sidecar.sqlite3').snapshot(source[9:])
    if isinstance(source, str) and re.fullmatch(r'capture:[a-f0-9]{32}', source):
        files = capture_files(owner, source)
        if files:
            path, report_path = files
            result = json.loads(path.read_text(encoding='utf-8'))
            report = json.loads(report_path.read_text(encoding='utf-8'))
            result.update(scope_key=source, source_capture=source[8:], captured=report.get('created'),
                          label=capture_label(report))
            return result
    raise ValueError('Choose a loaded workspace or saved collection snapshot')


def history_source(owner, values):
    source = values.get('source')
    if not source:
        identity = values.get('snapshot', '')
        source = identity if str(identity).startswith('capture:') else 'snapshot:' + str(identity)
    return resolve(owner, source)


def source_report(owner, snapshot):
    identity = str(snapshot.get('source_capture') or '')
    if re.fullmatch('[a-f0-9]{32}', identity):
        path = owner.DATA / 'analyzers' / identity / 'report.json'
        if path.is_file() and not path.is_symlink():
            return json.loads(path.read_text(encoding='utf-8'))
    return {}

"""Resolve captured collections without opening a user's original database."""
import json
import re
import stat

from research_capture import capture_workspace
import shared_library
import stored_json
from workbench_store import Store


def capture_label(report):
    """Name an uploaded copy by its file name ahead of its format; other captures keep the format."""
    form = report.get('format', 'Saved source capture')
    return report['name'] + ' · ' + form if report.get('name') else form


def capture_files(owner, source):
    """The metadata and report files of an ordinary saved capture, or None."""
    folder = owner.DATA / 'analyzers' / source[8:]
    if folder.is_symlink() or folder.is_junction():
        raise ValueError('Choose an ordinary saved capture')
    path = stored_json.find(folder, 'comparison.json', 'metadata.json')
    report_path = folder / 'report.json'
    if path is not None and report_path.is_file() and not path.is_symlink() and not report_path.is_symlink():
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
            return {'scope_key': source, 'label': capture_label(report), 'tracks': report_track_count(report)}
    raise ValueError('Choose a loaded workspace or saved collection snapshot')


def report_track_count(report):
    """The track count a capture's report states, from its XML or database counters; None when it states none."""
    for section in ('xml', 'database'):
        count = ((report.get(section) or {}).get('counters') or {}).get('tracks')
        if isinstance(count, int) and not isinstance(count, bool):
            return count
    return None


def captured_document(owner, source, decode):
    """The document of an ordinary saved capture and the fields its report adds, or None.

    ``decode`` is None for a plain private document, or the decoder of a shared one.
    """
    files = capture_files(owner, source)
    if not files:
        return None
    path, report_path = files
    document = stored_json.load(path, decode)
    report = json.loads(report_path.read_text(encoding='utf-8'))
    return document, dict(scope_key=source, source_capture=source[8:], captured=report.get('created'),
                          label=capture_label(report))


def resolve(owner, source):
    if source == 'workspace':
        session = owner.current()
        result = capture_workspace(session['catalog'], 'session:' + session['id'])
        result.update(label=session['name'], captured=None)
        return result
    if isinstance(source, str) and source.startswith('snapshot:'):
        return Store(owner.DATA / 'workbench-sidecar.sqlite3').snapshot(source[9:])
    if isinstance(source, str) and re.fullmatch(r'capture:[a-f0-9]{32}', source):
        found = captured_document(owner, source, None)
        if found:
            result, added = found
            result.update(added)
            return result
    raise ValueError('Choose a loaded workspace or saved collection snapshot')


def capture_stamp(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode):
        return None
    return path.name, info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def stamp(owner, source):
    """Identify the saved evidence behind a source cheaply; None when it cannot be identified.

    A snapshot is identified by its content digest and a capture by the size,
    time and identity of its two files. The loaded workspace has no such mark.
    """
    try:
        if isinstance(source, str) and source.startswith('snapshot:'):
            with Store(owner.DATA / 'workbench-sidecar.sqlite3').connection() as db:
                row = db.execute('SELECT digest FROM snapshots WHERE id=?', (source[9:],)).fetchone()
            return ('snapshot', row['digest']) if row and row['digest'] else None
        if isinstance(source, str) and re.fullmatch(r'capture:[a-f0-9]{32}', source):
            files = capture_files(owner, source)
            marks = tuple(capture_stamp(path) for path in files) if files else ()
            return ('capture',) + marks if marks and all(marks) else None
    except (OSError, ValueError):
        # Let the normal source reader report unavailable or changing evidence.
        pass
    return None


def frozen(owner, source):
    """Decode saved evidence as ``resolve`` does, into containers that refuse changes."""
    if isinstance(source, str) and source.startswith('snapshot:'):
        return Store(owner.DATA / 'workbench-sidecar.sqlite3').snapshot(source[9:], shared_library.loads)
    if isinstance(source, str) and re.fullmatch(r'capture:[a-f0-9]{32}', source):
        found = captured_document(owner, source, shared_library.loads)
        if found:
            document, added = found
            return shared_library.FrozenDict({**document, **added})
    raise ValueError('Choose a loaded workspace or saved collection snapshot')


def shared(owner, source, *, derive=None):
    """The library behind a source for a reader that changes nothing.

    ``resolve`` decodes the whole library for every caller, which costs time
    in proportion to its size. This returns one decoded copy to every reader
    for as long as the saved evidence is unchanged. Its dicts and lists raise
    TypeError on any change, so use it only to read; ``resolve`` still gives
    a private copy to change. Working edits are not part of it: they change
    without the evidence changing, and a reader applies them to its own rows.
    The loaded workspace has no cheap mark and is captured privately each time.
    A named derived index is held only with its marked saved library, and a
    request for an index rejects a source changed during hydration.
    """
    if source == 'workspace':
        library = resolve(owner, source)
        return derive[1](library) if derive is not None else library
    mark = stamp(owner, source)
    if mark is None:
        # Missing/archived libraries fail before a payload load. Older
        # snapshots without digests are valid, but not kept in the cache.
        if derive is not None:
            heading(owner, source)
        library = frozen(owner, source)
        return derive[1](library) if derive is not None else library
    result = shared_library.LIBRARIES.fetch((str(owner.DATA), source), mark, lambda: frozen(owner, source),
                                            lambda: stamp(owner, source), derive=derive)
    if derive is not None and stamp(owner, source) != mark:
        raise ValueError('The saved collection changed. Reload it before playing tracks.')
    return result


def history_source(owner, values, read=None):
    """The library a history or playback request names; ``read`` is ``shared`` for a reader that changes nothing."""
    source = values.get('source')
    if not source:
        identity = values.get('snapshot', '')
        source = identity if str(identity).startswith('capture:') else 'snapshot:' + str(identity)
    return (read or resolve)(owner, source)


def source_report(owner, snapshot):
    identity = str(snapshot.get('source_capture') or '')
    if re.fullmatch('[a-f0-9]{32}', identity):
        path = owner.DATA / 'analyzers' / identity / 'report.json'
        if path.is_file() and not path.is_symlink():
            return json.loads(path.read_text(encoding='utf-8'))
    return {}

"""The data folder: the format of what it holds, and the files it owns wherever it is.

The data folder may be moved or copied as a whole, for example to restore a
backup on another disk. Files that the application writes into it are found
by their place inside the folder, not by the absolute path recorded when they
were written. Paths are still saved in full, so an earlier release that is
started on the same folder after a rollback finds them as before.

The folder records the format of its working state. A release refuses a folder
that a newer release has written in a format it does not know, instead of
reading part of it or discarding what it does not understand.
"""

from contextlib import closing
from copy import deepcopy
import json
from pathlib import Path, PurePath
import re
import sqlite3

# The format of the working state in a data folder. Raise it when a release
# changes a stored form that an earlier release cannot read.
FORMAT = 1
SIDECAR = 'workbench-sidecar.sqlite3'
CATALOG = 'catalog.sqlite3'
_INVENTORY = re.compile(r'inventory-[0-9a-f]{32}\.json')


class NewerDataFolder(SystemExit):
    """The data folder was written by a newer release. Start-up stops with this message."""

    def __init__(self, data, found, release):
        writer = 'Library Workbench ' + release if release else 'a newer Library Workbench'
        super().__init__(
            'The data folder '
            + str(data)
            + ' was written by '
            + writer
            + ' (workspace format '
            + str(found)
            + '). This release reads workspace format '
            + str(FORMAT)
            + ' only. Update Library Workbench to open it, or start with another data folder.'
        )


def recorded_format(path):
    """The format recorded in a sidecar database, 0 when none is, and the release that recorded it."""
    if not Path(path).is_file():
        return 0, None
    with closing(sqlite3.connect(path, timeout=30)) as db:
        found = db.execute('PRAGMA user_version').fetchone()[0]
        release = None
        if db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='settings'").fetchone():
            rows = dict(
                db.execute(
                    "SELECT name,value FROM settings WHERE name IN ('workspace_format','workspace_format_release')"
                )
            )
            try:
                setting = json.loads(rows.get('workspace_format', '0'))
                release = json.loads(rows['workspace_format_release']) if 'workspace_format_release' in rows else None
            except ValueError:
                setting = 0
            if not isinstance(setting, int) or isinstance(setting, bool):
                setting = 0
            # The release is named only when it recorded the format that was found.
            if not isinstance(release, str) or setting < found:
                release = None
            found = max(found, setting)
    return found, release


def prepare(data, release):
    """Check and record the format of ``data`` at start-up, and follow a moved folder.

    Raises ``NewerDataFolder`` for a folder that a newer release wrote. Records
    the format when it is missing; a second start changes nothing.
    """
    from workbench_store import Store

    data = Path(data)
    sidecar = data / SIDECAR
    found, writer = recorded_format(sidecar)
    if found > FORMAT:
        raise NewerDataFolder(data, found, writer)
    store = Store(sidecar)
    if found < FORMAT:
        with store.connection() as db:
            db.execute('PRAGMA user_version=' + str(FORMAT))
        store.set_setting('workspace_format', FORMAT)
        store.set_setting('workspace_format_release', release)
    previous = store.setting('data_folder')
    if previous != str(data):
        follow_audio_folders(store, data, [previous] if isinstance(previous, str) else None)
        store.set_setting('data_folder', str(data))


def _inside(value, root):
    """``value`` relative to ``root``, or None when it lies elsewhere.

    The two may be recorded on either side of a symbolic link, for example
    ``/var`` and ``/private/var`` on macOS, so the places they lead to are
    compared when the recorded forms differ.
    """
    try:
        return PurePath(value).relative_to(root)
    except (TypeError, ValueError):
        pass
    try:
        return Path(value).resolve().relative_to(Path(root).resolve())
    except (TypeError, ValueError, OSError, RuntimeError):
        return None


def _same_folder(first, second):
    """Whether two recorded folders are the same place, also through a symbolic link."""
    if PurePath(first) == PurePath(second):
        return True
    try:
        return Path(first).resolve() == Path(second).resolve()
    except (OSError, RuntimeError):
        return False


def _earlier_folder(data, sid, recorded):
    """The data folder in which a workspace catalog recorded as ``recorded`` was written, when it was another."""
    if not isinstance(recorded, str) or not recorded:
        return None
    path = PurePath(recorded)
    if not path.is_absolute() or path.name != CATALOG or path.parent.name != sid:
        return None
    root = path.parent.parent
    return None if _same_folder(root, data) else root


def earlier_folders(data):
    """Earlier locations of ``data``, as recorded by its saved workspaces."""
    found = []
    for state in Path(data).glob('*/state.json'):
        try:
            recorded = json.loads(state.read_text(encoding='utf-8'))['metadata'].get('source')
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue
        root = _earlier_folder(data, state.parent.name, recorded)
        if root is not None and root not in found:
            found.append(root)
    return found


def follow_audio_folders(store, data, earlier=None):
    """Point saved audio folder mappings inside an earlier location of ``data`` at the same folder in ``data``.

    ``earlier`` lists the earlier locations; None works them out from saved
    workspaces, for a folder that an earlier release used.
    """
    with store.connection() as db:
        rows = db.execute("SELECT name,value FROM settings WHERE name LIKE 'audio_paths:%'").fetchall()
    saved = {}
    for row in rows:
        try:
            mappings = json.loads(row['value'])
        except (TypeError, ValueError):
            continue
        if isinstance(mappings, list):
            saved[row['name']] = mappings

    def missing(mapping):
        return (
            isinstance(mapping, dict)
            and isinstance(mapping.get('local_root'), str)
            and not Path(mapping['local_root']).is_dir()
        )

    if not any(missing(mapping) for mappings in saved.values() for mapping in mappings):
        return
    roots = [PurePath(root) for root in (earlier_folders(data) if earlier is None else earlier)]
    for name, mappings in saved.items():
        changed = False
        for mapping in mappings:
            if not missing(mapping):
                continue
            for root in roots:
                part = _inside(mapping['local_root'], root)
                if part is None:
                    continue
                folder = Path(data) / part
                if folder.is_dir() and not folder.is_symlink():
                    stat = folder.stat()
                    mapping.update(local_root=str(folder), device=stat.st_dev, inode=stat.st_ino)
                    changed = True
                break
        if changed:
            store.set_setting(name, mappings)


def workspace_metadata(data, sid, metadata):
    """A copy of saved workspace metadata whose files owned by the application are found in ``data``.

    The catalog is the one in the workspace folder. Original files that were
    chosen from the ``inputs`` folder of an earlier location of ``data`` are
    looked up in the same place here; when their digest is recorded, their
    bytes are checked on loading instead of their modification time.
    """
    metadata = deepcopy(metadata)
    if not isinstance(metadata, dict):
        return metadata
    data = Path(data)
    recorded = metadata.get('source')
    here = data / sid / CATALOG
    if here.is_file():
        metadata['source'] = str(here)
    elif isinstance(recorded, str) and recorded and not PurePath(recorded).is_absolute():
        metadata['source'] = str(data / recorded)
    earlier = _earlier_folder(data, sid, recorded)
    if earlier is None:
        return metadata
    stamps = metadata.get('input_fingerprints') if isinstance(metadata.get('input_fingerprints'), dict) else {}
    for kind in ('zip', 'xml'):
        value = metadata.get(kind + '_path')
        part = _inside(value, earlier) if isinstance(value, str) else None
        if part is None or not (data / part).is_file():
            continue
        moved = data / part
        metadata[kind + '_path'] = str(moved)
        stamp = stamps.get(kind)
        if isinstance(stamp, dict) and _inside(stamp.get('path'), earlier) is not None:
            stamp['path'] = str(moved.resolve())
            if stamp.get('sha256'):
                # A copy made without its file times (plain cp -r, exFAT) gives every file a new one. The
                # content check when the workspace loads compares the bytes with the recorded digest instead.
                stamp.pop('mtime_ns', None)
    return metadata


def inventory_file(data, sid, recorded):
    """The saved media inventory of workspace ``sid`` recorded as ``recorded``, or None when it is gone."""
    if not isinstance(recorded, str) or not recorded:
        return None
    path = PurePath(recorded)
    here = Path(data) / sid / path.name
    if _INVENTORY.fullmatch(path.name) and here.is_file():
        return here
    found = Path(recorded) if path.is_absolute() else Path(data) / recorded
    return found if found.is_file() else None

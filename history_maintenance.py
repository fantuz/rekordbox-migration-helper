"""Library history's one-year rolling window and the forced clean-up when the data disk runs low."""

from datetime import timedelta
import logging
import os
from pathlib import Path
import shutil
import sqlite3
import time

import history_store

logger = logging.getLogger('history_maintenance')
_warned = set()

RETENTION = (
    ('history_events', 'coalesce(end_at,start_at)'),
    ('history_captures', 'captured_at'),
    ('history_backups', 'close_time'),
    ('history_sessions', 'started_at'),
    ('history_maintenance', 'at'),
)
# Workbench data the person made or keeps; listed when space stays low, never deleted.
USER_FOLDERS = ('analyzers', 'exports', 'quick-exports', 'storage', 'inputs', 'discovery', 'archived-investigations')


def prune(store, now, days=365):
    """Delete history rows older than ``days``; returns the number of rows deleted."""
    history_store.ensure_tables(store)
    cutoff = (now - timedelta(days=days)).isoformat()
    deleted = 0
    with store.connection() as db:
        for table, column in RETENTION:
            deleted += db.execute(
                'DELETE FROM ' + table + ' WHERE ' + column + ' IS NOT NULL AND ' + column + '<?', (cutoff,)
            ).rowcount
    return deleted


def _size(path):
    if path.is_symlink():
        return 0
    if path.is_file():
        try:
            return path.stat().st_size
        except OSError:
            return 0
    total = 0
    for root, folders, files in os.walk(path, followlinks=False):
        folders[:] = [name for name in folders if not (Path(root) / name).is_symlink()]
        for name in files:
            try:
                total += (Path(root) / name).lstat().st_size
            except OSError:
                pass
    return total


def _remove(path):
    size = _size(path)
    try:
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
        else:
            path.unlink()
    except OSError:
        return 0
    return size


def _history_root(owner):
    return Path(owner.DATA) / 'history'


def _temporary(owner, store):
    """Step 1: leftovers of interrupted writes and abandoned temporary runs, and expired cache rows."""
    freed = removed = 0
    root = _history_root(owner)
    if root.is_dir() and not root.is_symlink():
        for path in root.rglob('*'):
            if path.is_symlink():
                continue
            if path.name.endswith('.partial') or (path.is_dir() and path.name == 'history-scratch'):
                freed += _remove(path)
                removed += 1
    temporary = getattr(owner, 'TEMPORARY', None)
    if temporary is not None:
        try:
            removed += len(temporary.recover_stale())
        except OSError:
            pass
    try:
        with store.connection() as db:
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='result_cache'").fetchone():
                removed += db.execute('DELETE FROM result_cache WHERE created<?', (time.time() - 7 * 86400,)).rowcount
    except sqlite3.Error:
        pass
    return freed, removed


def _automatic_captures(owner, store):
    """Step 2: automatic captures other than the latest of each library."""
    freed = removed = 0
    root = _history_root(owner)
    if not root.is_dir() or root.is_symlink():
        return freed, removed
    for library in root.iterdir():
        if library.is_symlink() or not library.is_dir():
            continue
        captures = [
            path
            for path in library.iterdir()
            if path.is_dir() and not path.is_symlink() and path.name.startswith('auto-')
        ]
        captures.sort(key=lambda path: path.stat().st_mtime)
        for path in captures[:-1]:
            freed += _remove(path)
            removed += 1
    return freed, removed


def _sidecar_bytes(store):
    path = Path(store.path) if hasattr(store, 'path') else None
    return _size(path) if path is not None and path.exists() else 0


def _journal_round(owner, store, measure):
    """Step 3, one round: delete the oldest half of the journal events, then compact the sidecar if it is safe."""
    history_store.ensure_tables(store)
    with store.connection() as db:
        count = db.execute('SELECT count(*) FROM history_events').fetchone()[0]
        if not count:
            return 0, 0, False
        limit = max(1, (count + 1) // 2)
        removed = db.execute(
            'DELETE FROM history_events WHERE rowid IN (SELECT rowid FROM history_events ORDER BY coalesce(start_at,end_at),rowid LIMIT ?)',
            (limit,),
        ).rowcount
    before = _sidecar_bytes(store)
    usage = measure()
    # VACUUM needs about as much free space as the database itself; skip it rather than fill the disk.
    if usage is not None and usage.free > before * 2:
        try:
            with sqlite3.connect(store.path) as db:
                db.execute('VACUUM')
        except sqlite3.Error:
            pass
    return max(before - _sidecar_bytes(store), 0), removed, removed < count


def largest_user_items(owner, store, limit=5):
    items = []
    data = Path(owner.DATA)
    for folder in USER_FOLDERS:
        root = data / folder
        if not root.is_dir() or root.is_symlink():
            continue
        for path in root.iterdir():
            items.append({'kind': folder, 'name': path.name, 'bytes': _size(path), 'path': str(path)})
    try:
        with store.connection() as db:
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='snapshots'").fetchone():
                for identity, label, size in db.execute('SELECT id,label,length(payload) FROM snapshots'):
                    items.append({'kind': 'snapshot', 'name': label or identity, 'bytes': size or 0, 'path': None})
    except sqlite3.Error:
        pass
    items.sort(key=lambda item: item['bytes'], reverse=True)
    return items[:limit]


def ensure_space(owner, store, threshold=0.20, disk_usage=shutil.disk_usage):
    """Free Library history data in a fixed order while free space on the data disk is below ``threshold``.

    Never deletes snapshots, manual captures, reports, exports or other user items.
    """
    data = Path(owner.DATA)

    def measure():
        try:
            return disk_usage(data)
        except OSError:
            return None

    def ratio(usage):
        return usage.free / usage.total if usage and usage.total else None

    result = {'state': 'ok', 'free_ratio': None, 'freed_bytes': 0, 'steps': [], 'largest_user_items': []}
    usage = measure()
    if ratio(usage) is None:
        result['state'] = 'unknown'
        if str(data) not in _warned:
            _warned.add(str(data))
            logger.warning(
                'Free space on the Workbench data disk could not be read; Library history clean-up is skipped.'
            )
        return result
    result['free_ratio'] = ratio(usage)
    if result['free_ratio'] >= threshold:
        return result
    for name, step in (('temporary', _temporary), ('automatic_captures', _automatic_captures)):
        freed, removed = step(owner, store)
        result['steps'].append({'step': name, 'removed': removed, 'freed_bytes': freed})
        result['freed_bytes'] += freed
        usage = measure()
        result['free_ratio'] = ratio(usage)
        if result['free_ratio'] is not None and result['free_ratio'] >= threshold:
            break
    else:
        journal = {'step': 'journal_events', 'removed': 0, 'freed_bytes': 0}
        result['steps'].append(journal)
        more = True
        while more and (result['free_ratio'] is None or result['free_ratio'] < threshold):
            freed, removed, more = _journal_round(owner, store, measure)
            journal['removed'] += removed
            journal['freed_bytes'] += freed
            result['freed_bytes'] += freed
            result['free_ratio'] = ratio(measure())
            if not removed:
                break
    cleaned = any(step['removed'] for step in result['steps'])
    if result['free_ratio'] is not None and result['free_ratio'] >= threshold:
        result['state'] = 'cleaned'
    else:
        result['state'] = 'low'
        result['largest_user_items'] = largest_user_items(owner, store)
    if cleaned:
        history_store.log_maintenance(
            store,
            'disk',
            result['freed_bytes'],
            {'state': result['state'], 'free_ratio': result['free_ratio'], 'steps': result['steps']},
        )
    return result

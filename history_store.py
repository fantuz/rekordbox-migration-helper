"""Library history tables in Workbench's own database (design 2026-12-13).

Nothing here reads or writes a rekordbox file. The tables hold facts derived
from private copies: closing-backup counters, recorded session starts,
captures, journal events, forced clean-ups and one capture lock per library.
"""

from hashlib import sha256
from pathlib import PureWindowsPath, PurePosixPath
import json

from workbench_store import now

SCHEMA = '''
CREATE TABLE IF NOT EXISTS history_backups(
    library_key TEXT NOT NULL, name TEXT NOT NULL, size INTEGER NOT NULL, mtime REAL NOT NULL,
    close_time TEXT, local_update_count INTEGER, last_update_count INTEGER,
    active_entries INTEGER, latest_change TEXT,
    PRIMARY KEY(library_key, name, size, mtime));
CREATE TABLE IF NOT EXISTS history_sessions(
    library_key TEXT NOT NULL, started_at TEXT NOT NULL, source TEXT NOT NULL,
    PRIMARY KEY(library_key, started_at));
CREATE TABLE IF NOT EXISTS history_captures(
    library_key TEXT NOT NULL, capture_id TEXT NOT NULL, captured_at TEXT NOT NULL,
    trigger TEXT NOT NULL, folder TEXT, automatic INTEGER NOT NULL DEFAULT 0, path TEXT,
    PRIMARY KEY(library_key, capture_id));
CREATE TABLE IF NOT EXISTS history_events(
    library_key TEXT NOT NULL, capture_id TEXT NOT NULL, start_at TEXT, end_at TEXT,
    kind TEXT NOT NULL, entry_id TEXT, field TEXT, before TEXT, after TEXT);
CREATE INDEX IF NOT EXISTS history_events_time ON history_events(library_key, start_at);
CREATE TABLE IF NOT EXISTS history_maintenance(
    at TEXT NOT NULL, reason TEXT NOT NULL, freed_bytes INTEGER NOT NULL DEFAULT 0, detail TEXT);
CREATE TABLE IF NOT EXISTS history_locks(
    library_key TEXT PRIMARY KEY, owner TEXT NOT NULL, acquired_at TEXT NOT NULL);
'''

BACKUP_FIELDS = (
    'name',
    'size',
    'mtime',
    'close_time',
    'local_update_count',
    'last_update_count',
    'active_entries',
    'latest_change',
)
CAPTURE_FIELDS = ('capture_id', 'captured_at', 'trigger', 'folder', 'automatic', 'path')
EVENT_FIELDS = ('capture_id', 'start_at', 'end_at', 'kind', 'entry_id', 'field', 'before', 'after')


def ensure_tables(store):
    with store.connection() as db:
        db.executescript(SCHEMA)


def _folder_key(folder):
    text = str(folder).strip()
    windows = len(text) > 1 and (text[1] == ':' or text.startswith('\\\\'))
    path = PureWindowsPath(text) if windows or '\\' in text else PurePosixPath(text)
    return path.as_posix().rstrip('/').casefold()


def library_key(dbid, folder):
    """A stable name for one library: its database ID and the folder it was copied from."""
    text = (str(dbid) if dbid else '') + '|' + _folder_key(folder)
    return sha256(text.encode('utf-8')).hexdigest()[:16]


def _rows(db, sql, parameters, fields):
    return [dict(zip(fields, row)) for row in db.execute(sql, parameters)]


def backups(store, key):
    ensure_tables(store)
    with store.connection() as db:
        return _rows(
            db,
            'SELECT ' + ','.join(BACKUP_FIELDS) + ' FROM history_backups WHERE library_key=? ORDER BY mtime,name',
            (key,),
            BACKUP_FIELDS,
        )


def save_backup(store, key, facts):
    ensure_tables(store)
    with store.connection() as db:
        db.execute(
            'INSERT OR REPLACE INTO history_backups(library_key,'
            + ','.join(BACKUP_FIELDS)
            + ') VALUES (?'
            + ',?' * len(BACKUP_FIELDS)
            + ')',
            (key, *(facts.get(field) for field in BACKUP_FIELDS)),
        )


def sessions(store, key):
    ensure_tables(store)
    with store.connection() as db:
        return _rows(
            db,
            'SELECT started_at,source FROM history_sessions WHERE library_key=? ORDER BY started_at',
            (key,),
            ('started_at', 'source'),
        )


def save_session(store, key, started_at, source):
    ensure_tables(store)
    with store.connection() as db:
        db.execute(
            'INSERT OR IGNORE INTO history_sessions(library_key,started_at,source) VALUES (?,?,?)',
            (key, started_at, source),
        )


def captures(store, key):
    ensure_tables(store)
    with store.connection() as db:
        return _rows(
            db,
            'SELECT ' + ','.join(CAPTURE_FIELDS) + ' FROM history_captures WHERE library_key=? ORDER BY captured_at',
            (key,),
            CAPTURE_FIELDS,
        )


def save_capture(store, key, row):
    ensure_tables(store)
    with store.connection() as db:
        db.execute(
            'INSERT OR REPLACE INTO history_captures(library_key,'
            + ','.join(CAPTURE_FIELDS)
            + ') VALUES (?'
            + ',?' * len(CAPTURE_FIELDS)
            + ')',
            (key, *(row.get(field) for field in CAPTURE_FIELDS)),
        )


def _stored(value):
    return None if value is None else json.dumps(value, ensure_ascii=False, separators=(',', ':'))


def save_events(store, key, capture_id, events):
    ensure_tables(store)
    with store.connection() as db:
        db.executemany(
            'INSERT INTO history_events(library_key,'
            + ','.join(EVENT_FIELDS)
            + ') VALUES (?'
            + ',?' * len(EVENT_FIELDS)
            + ')',
            [
                (
                    key,
                    capture_id,
                    event.get('start_at'),
                    event.get('end_at'),
                    event['kind'],
                    event.get('entry_id'),
                    event.get('field'),
                    _stored(event.get('before')),
                    _stored(event.get('after')),
                )
                for event in events
            ],
        )


def events(store, key, since=None, until=None, limit=500, offset=0):
    ensure_tables(store)
    where, parameters = ['library_key=?'], [key]
    if since:
        where.append('coalesce(end_at,start_at)>=?')
        parameters.append(since)
    if until:
        where.append('coalesce(start_at,end_at)<=?')
        parameters.append(until)
    with store.connection() as db:
        rows = _rows(
            db,
            'SELECT '
            + ','.join(EVENT_FIELDS)
            + ' FROM history_events WHERE '
            + ' AND '.join(where)
            + ' ORDER BY coalesce(start_at,end_at),rowid LIMIT ? OFFSET ?',
            (*parameters, limit, offset),
            EVENT_FIELDS,
        )
    for row in rows:
        for field in ('before', 'after'):
            row[field] = None if row[field] is None else json.loads(row[field])
    return rows


def log_maintenance(store, reason, freed_bytes, detail):
    ensure_tables(store)
    with store.connection() as db:
        db.execute(
            'INSERT INTO history_maintenance(at,reason,freed_bytes,detail) VALUES (?,?,?,?)',
            (now(), reason, int(freed_bytes), _stored(detail)),
        )


def maintenance(store, limit=10):
    ensure_tables(store)
    with store.connection() as db:
        rows = _rows(
            db,
            'SELECT at,reason,freed_bytes,detail FROM history_maintenance ORDER BY at DESC,rowid DESC LIMIT ?',
            (limit,),
            ('at', 'reason', 'freed_bytes', 'detail'),
        )
    for row in rows:
        row['detail'] = None if row['detail'] is None else json.loads(row['detail'])
    return rows


def acquire(store, key, owner):
    """Take the one capture lock of a library; False while another owner holds it."""
    ensure_tables(store)
    with store.connection() as db:
        db.execute(
            'INSERT OR IGNORE INTO history_locks(library_key,owner,acquired_at) VALUES (?,?,?)',
            (key, owner, now()),
        )
        holder = db.execute('SELECT owner FROM history_locks WHERE library_key=?', (key,)).fetchone()
    return holder is not None and holder[0] == owner


def release(store, key, owner):
    ensure_tables(store)
    with store.connection() as db:
        db.execute('DELETE FROM history_locks WHERE library_key=? AND owner=?', (key, owner))


def entry_events(store, key, entry_id, limit=200):
    """Journal events of one entry, oldest first."""
    ensure_tables(store)
    with store.connection() as db:
        rows = _rows(
            db,
            'SELECT '
            + ','.join(EVENT_FIELDS)
            + ' FROM history_events WHERE library_key=? AND entry_id=? ORDER BY coalesce(start_at,end_at),rowid LIMIT ?',
            (key, str(entry_id), limit),
            EVENT_FIELDS,
        )
    for row in rows:
        for field in ('before', 'after'):
            row[field] = None if row[field] is None else json.loads(row[field])
    return rows

"""Library history read from a private copy of master.db (design 2026-12-13, approach A).

rekordbox keeps removed entries and deleted playlists with their times and sync
numbers. ``rb_local_usn`` is this database's own write counter; ``updated_at``
is the time of the change on the computer that made it and is kept when the
change arrives through Cloud Library Sync. Closing backups
(``master.backup.YYYYMMDD.db``) record the write counter at each close, which
splits writes into sessions. A session's start is known only from Workbench's
watcher or, for the current session, from the start-up file rekordbox writes.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sync_state import REGISTRY_ROWS

# Writes up to this much earlier than the session start or than the latest write
# made here are still treated as made here (clock and transaction granularity).
TOLERANCE = timedelta(seconds=120)


def parse_time(value):
    """A UTC datetime from rekordbox's ``YYYY-MM-DD HH:MM:SS.mmm +00:00`` or ISO text; None if unreadable."""
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip().replace(' +', '+').replace(' -', '-')
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return (parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)


def _columns(db, table):
    return {row[1] for row in db.execute('PRAGMA table_info("' + table.replace('"', '""') + '")')}


def _tables(db):
    return [row[0] for row in db.execute("SELECT name FROM sqlite_schema WHERE type='table' ORDER BY name")]


def read_dbid(db):
    """``djmdProperty.DBID``, the database's identity; a cloned computer shares it."""
    if 'DBID' not in _columns(db, 'djmdProperty'):
        return None
    row = db.execute('SELECT DBID FROM djmdProperty WHERE DBID IS NOT NULL LIMIT 1').fetchone()
    return str(row[0]) if row and row[0] is not None else None


def counters(db):
    """The sync counters, selected by name only; the credential row is never read."""
    names = (*REGISTRY_ROWS,)
    result = {'local_update_count': None, 'last_update_count': None, 'last_sync_time': None}
    columns = _columns(db, 'agentRegistry')
    if not {'registry_id', 'int_1'} <= columns:
        return result
    date = 'date_1' if 'date_1' in columns else 'NULL'
    rows = db.execute(
        'SELECT registry_id,int_1,'
        + date
        + ' FROM agentRegistry WHERE registry_id IN ('
        + ','.join('?' for _ in names)
        + ')',
        names,
    ).fetchall()
    values = {row[0]: row[1:] for row in rows}
    for name, key in (('localUpdateCount', 'local_update_count'), ('lastUpdateCount', 'last_update_count')):
        number = values.get(name, (None, None))[0]
        result[key] = number if isinstance(number, int) and not isinstance(number, bool) else None
    synced = parse_time(values.get('lastSyncTime', (None, None))[1])
    result['last_sync_time'] = synced.isoformat() if synced else None
    return result


@dataclass(frozen=True)
class Session:
    k_from: int
    k_to: int | None
    closed_at: datetime | None
    ended_at: datetime | None
    started_at: datetime | None


def sessions(backups, starts, captured_at):
    """Sessions between closing backups, each with its recorded start when one exists.

    ``backups`` are facts with ``local_update_count`` and ``close_time``;
    ``starts`` are ``{'started_at', 'source'}`` records (watcher or start-up file).
    """
    closes = sorted(
        (
            (facts['local_update_count'], parse_time(facts.get('close_time')))
            for facts in backups
            if isinstance(facts.get('local_update_count'), int) and parse_time(facts.get('close_time'))
        ),
        key=lambda item: item[0],
    )
    known = sorted(time for time in (parse_time(start.get('started_at')) for start in starts) if time)
    captured_at = parse_time(captured_at)
    result = []
    for index, (k_from, closed_at) in enumerate(closes):
        k_to, ended_at = closes[index + 1] if index + 1 < len(closes) else (None, captured_at)
        started_at = next((time for time in known if time > closed_at and (ended_at is None or time <= ended_at)), None)
        result.append(Session(k_from, k_to, closed_at, ended_at, started_at))
    return result


def session_of(n, all_sessions):
    for session in all_sessions:
        if n > session.k_from and (session.k_to is None or n <= session.k_to):
            return session
    return None


def label(n, updated_at, all_sessions, running_here_max):
    """``(label, reason)`` for one write; see the design's rules in order."""
    session = session_of(n, all_sessions) if isinstance(n, int) else None
    updated_at = parse_time(updated_at)
    if session is None or updated_at is None:
        return 'unknown', 'before_backups'
    if session.closed_at and updated_at < session.closed_at:
        return 'elsewhere', None
    if session.started_at is None:
        return 'unknown', 'start_not_recorded'
    if updated_at < session.started_at - TOLERANCE:
        return 'elsewhere', None
    if running_here_max is not None and updated_at < running_here_max - TOLERANCE:
        return 'elsewhere', None
    return 'here', None


def write_tables(db):
    """Tables whose rows carry both this database's write counter and a change time."""
    return [table for table in _tables(db) if {'rb_local_usn', 'updated_at'} <= _columns(db, table)]


def label_writes(db, all_sessions, tables=None):
    """Every write in this database's write order, with its label.

    Yields ``(table, identity, rb_local_usn, updated_at, label, reason)``. The
    latest write made here is tracked per session, so a write received while
    rekordbox was open here (older than that) is recognised.
    """
    tables = write_tables(db) if tables is None else tables
    if not tables:
        return
    parts = []
    for table in tables:
        quoted = '"' + table.replace('"', '""') + '"'
        identity = 'ID' if 'ID' in _columns(db, table) else 'rowid'
        parts.append(
            'SELECT ? AS t,' + identity + ',rb_local_usn,updated_at FROM ' + quoted + ' WHERE rb_local_usn IS NOT NULL'
        )
    query = ' UNION ALL '.join(parts) + ' ORDER BY rb_local_usn'
    current, running = None, None
    for table, identity, n, updated_at in db.execute(query, tables):
        session = session_of(n, all_sessions)
        if session is not current:
            current, running = session, None
        result = label(n, updated_at, all_sessions, running)
        if result[0] == 'here':
            moment = parse_time(updated_at)
            running = moment if running is None or moment > running else running
        yield table, str(identity), n, updated_at, *result

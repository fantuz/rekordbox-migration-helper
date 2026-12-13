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
from pathlib import Path
import shutil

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


# ---- Capture side: closing backups, start-up evidence and history.json ----

BACKUP_PATTERN = 'master.backup'
# Files rekordbox writes when it starts (measured 13 December: both at 16:35:24). automixPlaylist6.xml
# was rewritten again just before the close, so the earliest one newer than the last close is the start.
STARTUP_FILES = ('networkAnalyze6.db', 'automixPlaylist6.xml')


def _utc(timestamp):
    return datetime.fromtimestamp(timestamp, timezone.utc)


def _read_backup(path):
    """Counters, active entries and latest change of one privately copied backup."""
    from contextlib import closing

    from research_capture import open_capture

    with closing(open_capture(path)) as db:
        facts = counters(db)
        active = latest = None
        columns = _columns(db, 'djmdContent')
        if 'ID' in columns:
            where = ' WHERE coalesce(rb_local_deleted,0)=0' if 'rb_local_deleted' in columns else ''
            active = db.execute('SELECT count(*) FROM djmdContent' + where).fetchone()[0]
            if 'updated_at' in columns:
                latest = parse_time(db.execute('SELECT max(updated_at) FROM djmdContent').fetchone()[0])
    return {
        'local_update_count': facts['local_update_count'],
        'last_update_count': facts['last_update_count'],
        'active_entries': active,
        'latest_change': latest.isoformat() if latest else None,
    }


def backup_files(root):
    names = []
    for path in sorted(root.iterdir(), key=lambda item: item.name.casefold()):
        name = path.name.casefold()
        if name.startswith(BACKUP_PATTERN) and name.endswith('.db') and path.is_file() and not path.is_symlink():
            names.append(path)
    return names


UNREADABLE = 'Closing backup {name} could not be read and was skipped.'
ONLINE_ONLY = 'Closing backup {name} is online-only and was skipped.'


def _message(key, name):
    """A message for the interface: its catalogue key, parameters and English text."""
    return {'key': key, 'params': {'name': name}, 'text': key.replace('{name}', name)}


def backup_facts(root, scratch, store, key):
    """Facts of every closing backup in ``root``; each file is copied and read once.

    Returns ``(facts, messages)``. A backup that can't be copied or read is
    skipped with a message; the capture continues.
    """
    import history_store
    import media

    known = {(row['name'], row['size'], row['mtime']): row for row in history_store.backups(store, key)}
    facts, messages = [], []
    for path in backup_files(root):
        try:
            status = path.stat()
        except OSError:
            messages.append(_message(UNREADABLE, path.name))
            continue
        if media.cloud_placeholder(status):
            # Copying an online-only file would download it; it is skipped instead.
            messages.append(_message(ONLINE_ONLY, path.name))
            continue
        identity = (path.name, status.st_size, status.st_mtime)
        if identity in known:
            facts.append(known[identity])
            continue
        copy = scratch / path.name
        try:
            scratch.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, copy)
            values = _read_backup(copy)
            if values['local_update_count'] is None:
                raise RuntimeError('no sync counters')
        except Exception:
            messages.append(_message(UNREADABLE, path.name))
            continue
        finally:
            for leftover in scratch.glob(path.name + '*'):
                leftover.unlink(missing_ok=True)
        row = {
            'name': path.name,
            'size': status.st_size,
            'mtime': status.st_mtime,
            'close_time': _utc(status.st_mtime).isoformat(),
            **values,
        }
        history_store.save_backup(store, key, row)
        facts.append(row)
    return facts, messages


def startup_evidence(root, last_close):
    """The start of the current session: the earliest start-up file written after the last close."""
    last_close = parse_time(last_close)
    moments = []
    for name in STARTUP_FILES:
        try:
            moment = _utc((Path(root) / name).stat().st_mtime)
        except OSError:
            continue
        if last_close is None or moment > last_close:
            moments.append(moment)
    return min(moments, default=None)


def _iso(value):
    value = parse_time(value)
    return value.isoformat() if value else None


def _service(value):
    from sync_state import service_label

    return service_label(value)


def _removed(db, labels):
    columns = _columns(db, 'djmdContent')
    if 'rb_local_deleted' not in columns:
        return []
    wanted = (
        'ID',
        'Title',
        'ArtistID',
        'ServiceID',
        'FolderPath',
        'OrgFolderPath',
        'FileSize',
        'Length',
        'Rating',
        'created_at',
        'updated_at',
        'usn',
        'rb_local_usn',
        'DeviceID',
        'FileNameL',
    )
    fields = ','.join('c."' + name + '"' if name in columns else 'NULL' for name in wanted)
    artist = 'a.Name' if 'Name' in _columns(db, 'djmdArtist') and 'ArtistID' in columns else 'NULL'
    join = ' LEFT JOIN djmdArtist a ON a.ID=c.ArtistID' if artist != 'NULL' else ''
    rows = []
    for row in db.execute(
        'SELECT ' + fields + ',' + artist + ' FROM djmdContent c' + join + ' WHERE c.rb_local_deleted=1'
    ):
        values = dict(zip(wanted, row[:-1]))
        identity = str(values['ID'])
        state, reason = labels.get(('djmdContent', identity), ('unknown', 'before_backups'))
        rows.append(
            {
                'id': identity,
                'title': values['Title'] or '',
                'artist': row[-1] or '',
                'service': _service(values['ServiceID']),
                'folder_path': values['FolderPath'],
                'org_path': values['OrgFolderPath'],
                'file_name': values['FileNameL'],
                'size': values['FileSize'],
                'length': values['Length'],
                'rating': values['Rating'],
                'created_at': _iso(values['created_at']),
                'updated_at': _iso(values['updated_at']),
                'usn': values['usn'],
                'local_usn': values['rb_local_usn'],
                'device': values['DeviceID'],
                'label': state,
                'reason': reason,
            }
        )
    return rows


def _playlists(db, labels):
    columns = _columns(db, 'djmdPlaylist')
    if not {'ID', 'Name'} <= columns:
        return []

    def pick(table, available, wanted):
        return ','.join('"' + name + '"' if name in available else 'NULL' for name in wanted)

    rows_by_playlist = {}
    song_columns = _columns(db, 'djmdSongPlaylist')
    if {'PlaylistID', 'ContentID'} <= song_columns:
        wanted = ('PlaylistID', 'ContentID', 'TrackNo', 'rb_local_deleted', 'created_at', 'updated_at')
        for row in db.execute(
            'SELECT ' + pick('djmdSongPlaylist', song_columns, wanted) + ' FROM djmdSongPlaylist ORDER BY TrackNo'
        ):
            values = dict(zip(wanted, row))
            rows_by_playlist.setdefault(str(values['PlaylistID']), []).append(
                {
                    'content_id': str(values['ContentID']),
                    'track_no': values['TrackNo'],
                    'deleted': bool(values['rb_local_deleted']),
                    'created_at': _iso(values['created_at']),
                    'updated_at': _iso(values['updated_at']),
                }
            )
    wanted = ('ID', 'Name', 'Attribute', 'ParentID', 'rb_local_deleted', 'created_at', 'updated_at')
    result = []
    for row in db.execute('SELECT ' + pick('djmdPlaylist', columns, wanted) + ' FROM djmdPlaylist'):
        values = dict(zip(wanted, row))
        identity = str(values['ID'])
        state, reason = labels.get(('djmdPlaylist', identity), ('unknown', 'before_backups'))
        result.append(
            {
                'id': identity,
                'name': values['Name'],
                'attribute': values['Attribute'],
                'parent': values['ParentID'],
                'deleted': bool(values['rb_local_deleted']),
                'created_at': _iso(values['created_at']),
                'updated_at': _iso(values['updated_at']),
                'label': state,
                'reason': reason,
                'rows': rows_by_playlist.get(identity, []),
            }
        )
    return result


def size_series(db, captured_at):
    """Active entries per day, local and cloud, from creation and removal times."""
    columns = _columns(db, 'djmdContent')
    if not {'ID', 'created_at'} <= columns:
        return {'days': [], 'local': [], 'cloud': []}
    service = 'ServiceID' if 'ServiceID' in columns else 'NULL'
    deleted = 'rb_local_deleted' if 'rb_local_deleted' in columns else '0'
    changes = {}
    first = None
    for created, updated, removed, value in db.execute(
        'SELECT created_at,updated_at,' + deleted + ',' + service + ' FROM djmdContent'
    ):
        kind = 'cloud' if _service(value) == 'dropbox' else 'local'
        start = parse_time(created)
        if start is None:
            continue
        day = start.date()
        first = day if first is None or day < first else first
        changes.setdefault(day, {'local': 0, 'cloud': 0})[kind] += 1
        end = parse_time(updated) if removed else None
        if end is not None:
            changes.setdefault(end.date(), {'local': 0, 'cloud': 0})[kind] -= 1
    last = parse_time(captured_at).date()
    days, local, cloud = [], [], []
    if first is None:
        return {'days': days, 'local': local, 'cloud': cloud}
    totals = {'local': 0, 'cloud': 0}
    day = first
    while day <= last:
        for kind in totals:
            totals[kind] += changes.get(day, {}).get(kind, 0)
        days.append(day.isoformat())
        local.append(totals['local'])
        cloud.append(totals['cloud'])
        day += timedelta(days=1)
    return {'days': days, 'local': local, 'cloud': cloud}


def active_updated(db):
    """``{entry id: updated_at}`` of active entries, so the journal can time a change exactly."""
    columns = _columns(db, 'djmdContent')
    if not {'ID', 'updated_at'} <= columns:
        return {}
    where = ' WHERE coalesce(rb_local_deleted,0)=0' if 'rb_local_deleted' in columns else ''
    result = {}
    for identity, updated in db.execute('SELECT ID,updated_at FROM djmdContent' + where):
        moment = parse_time(updated)
        if moment is not None:
            result[str(identity)] = moment.isoformat()
    return result


def extract(db, root, scratch, store, captured_at):
    """The history.json document of one capture (see the design, approach A)."""
    import history_store

    root = Path(root)
    captured_at = parse_time(captured_at)
    dbid = read_dbid(db)
    key = history_store.library_key(dbid, str(root))
    facts, messages = backup_facts(root, Path(scratch), store, key)
    starts = [dict(row) for row in history_store.sessions(store, key)]
    closes = sorted(parse_time(row.get('close_time')) for row in facts if parse_time(row.get('close_time')))
    last_close = closes[-1] if closes else None
    startup = startup_evidence(root, last_close)
    if startup is not None and startup <= captured_at:
        starts.append({'started_at': startup.isoformat(), 'source': 'startup_file'})
    all_sessions = sessions(facts, starts, captured_at)
    sources = {parse_time(row['started_at']): row['source'] for row in starts if parse_time(row['started_at'])}
    labels = {}
    for table, identity, _n, _updated, state, reason in label_writes(db, all_sessions):
        if table in ('djmdContent', 'djmdPlaylist'):
            labels[(table, identity)] = (state, reason)
    return {
        'library': {'dbid': dbid, 'folder': str(root), 'key': key},
        'captured_at': captured_at.isoformat(),
        'counters': counters(db),
        'backups': facts,
        'sessions': [
            {
                'k_from': session.k_from,
                'k_to': session.k_to,
                'closed_at': session.closed_at.isoformat() if session.closed_at else None,
                'ended_at': session.ended_at.isoformat() if session.ended_at else None,
                'started_at': session.started_at.isoformat() if session.started_at else None,
                'start_source': sources.get(session.started_at) if session.started_at else None,
            }
            for session in all_sessions
        ],
        'removed': _removed(db, labels),
        'playlists': _playlists(db, labels),
        'size_series': size_series(db, captured_at),
        'active_updated': active_updated(db),
        'messages': messages,
    }

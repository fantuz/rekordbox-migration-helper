"""Delete one saved Library lab report that a person chose, and give its disk space back when the disk has room.

Nothing here runs on its own: a deletion needs a preview of that report and a confirmation of it.
"""

import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import sqlite3
import sys
import tempfile
from contextlib import closing
from pathlib import Path

from journey_templates import TEMPLATES
from workbench_store import Store

# Database pages a saved report takes, against the bytes of its text. Measured on invented reports of 20,000
# to 391,000 findings: 1.40 for source insights, 1.47 for STEMS evidence and 1.49 for folder checks.
PAGE_FACTOR = 1.45

# Compaction writes a temporary copy of the live database and a journal of the same size. It starts only
# when the disk has this much room for each, over the live size.
COMPACT_MARGIN = 1.1
COMPACT_SPARE = 64 * 1024**2

# SQLite steps between two checks for a stop request while it compacts.
COMPACT_CHECK_STEPS = 20_000

# Seconds a deletion waits for a report that is still being saved.
DELETE_TIMEOUT = 120

# Milliseconds the final checkpoint waits for a download that is still reading.
CHECKPOINT_WAIT_MS = 2_000

BLOCKED = 'Saved work uses this report. Archive them together in Saved investigations instead.'
STALE = 'This report changed or was deleted. Open it and choose Delete report again.'

_SECRET = secrets.token_bytes(32)
_TOKEN = re.compile(r'[0-9a-f]{64}')
_SIZE = (
    'SELECT count(*), coalesce(sum(length(CAST(payload AS BLOB))+length(CAST(search_text AS BLOB))'
    '+length(CAST(track_id AS BLOB))+length(CAST(section AS BLOB))+length(CAST(severity AS BLOB))),0) '
    'FROM report_rows WHERE report_id=?'
)


def database_bytes(path):
    """Bytes of the database file and its write-ahead journal on disk."""
    total = 0
    for part in (Path(path), Path(str(path) + '-wal')):
        try:
            total += part.stat().st_size
        except FileNotFoundError:
            pass
    return total


def _token(identity, created, rows):
    message = f'{identity}\n{created}\n{rows}'.encode()
    return hmac.new(_SECRET, message, hashlib.sha256).hexdigest()


def _report(db, identity):
    row = db.execute('SELECT kind,created FROM reports WHERE id=?', (identity,)).fetchone()
    if row is None:
        raise ValueError('Report not found')
    rows = db.execute('SELECT count(*) FROM report_rows WHERE report_id=?', (identity,)).fetchone()[0]
    return row['kind'], row['created'], rows


# English names the journey pages give the two journeys that are not guided templates. The page translates them.
JOURNEY_TITLES = {'migration': 'Migrate a library', 'integrity': 'Check library health'}


def journey_title(kind):
    return TEMPLATES[kind]['title'] if kind in TEMPLATES else JOURNEY_TITLES.get(kind, kind)


def users(db, identity):
    """Saved work that refers to this report: journeys by kind and English name, cleaned snapshots by label."""
    found = []
    row = db.execute("SELECT value FROM settings WHERE name='journey_plans'").fetchone()
    plans = json.loads(row[0]) if row else {}
    for plan in plans.values() if isinstance(plans, dict) else ():
        if isinstance(plan, dict) and any(
            isinstance(plan.get(field), dict) and plan[field].get('id') == identity
            for field in ('report', 'comparison')
        ):
            kind = str(plan.get('kind', ''))
            found.append({'journey': kind, 'title': journey_title(kind)})
    query = (
        "SELECT label FROM snapshots WHERE scope_key LIKE 'cleanup:%' "
        "AND json_extract(stored_text(payload),'$.cleanup_lineage.report_id')=? ORDER BY created"
    )
    found += [{'snapshot': row[0]} for row in db.execute(query, (identity,))]
    return found


def deletion_preview(path, identity):
    """What deleting this report removes, and the token that confirms exactly this report."""
    with Store(path).connection() as db:
        kind, created, rows = _report(db, identity)
        text = db.execute(_SIZE, (identity,)).fetchone()[1]
        used_by = users(db, identity)
        count, free, page = _pages(db)
    estimate = round(text * PAGE_FACTOR)
    needed, room = room_needed(path, max(0, (count - free) * page - estimate))
    return {
        'id': identity,
        'kind': kind,
        'created': created,
        'rows': rows,
        # An estimate: SQLite does not report the pages of one report without an optional extension.
        'bytes': estimate,
        # What the file takes now, and the free disk space that shrinking it afterwards needs.
        'file_bytes': database_bytes(path),
        'needed_bytes': needed,
        'room': room,
        'used_by': used_by,
        'blocked': BLOCKED if used_by else '',
        'token': _token(identity, created, rows),
    }


def confirm(path, identity, body):
    """Refuse a deletion that does not name the previewed report and carry an explicit confirmation."""
    token = body.get('token')
    if body.get('confirmed') is not True or not isinstance(token, str) or not _TOKEN.fullmatch(token):
        raise ValueError('Confirm the deletion of this report')
    with Store(path).connection() as db:
        kind, created, rows = _report(db, identity)
        if users(db, identity):
            raise ValueError(BLOCKED)
    if not hmac.compare_digest(token, _token(identity, created, rows)):
        raise ValueError(STALE)
    return kind


def temporary_folder(platform=sys.platform, environ=os.environ):
    """The folder SQLite writes its temporary copy to on this system.

    Python's tempfile looks in another order: on Linux without TMPDIR it gives /tmp, where SQLite uses /var/tmp.
    """
    if platform == 'win32':
        # winGetTempname asks GetTempPathW, which reads TMP, then TEMP, then USERPROFILE.
        for name in ('TMP', 'TEMP', 'USERPROFILE'):
            if environ.get(name):
                return environ[name]
        return tempfile.gettempdir()
    # unixTempFileDir: the first of these that is a directory SQLite may write to, else the working folder.
    for folder in (environ.get('SQLITE_TMPDIR'), environ.get('TMPDIR'), '/var/tmp', '/usr/tmp', '/tmp'):
        if folder and os.path.isdir(folder) and os.access(folder, os.W_OK | os.X_OK):
            return folder
    return os.getcwd()


def room_needed(path, live):
    """Free bytes compaction needs, and whether the disk has them."""
    need = int(live * COMPACT_MARGIN) + COMPACT_SPARE
    folder = Path(path).parent
    temporary = temporary_folder()
    try:
        same = os.stat(folder).st_dev == os.stat(temporary).st_dev
    except OSError:
        return need * 2, False
    if same:
        return need * 2, shutil.disk_usage(folder).free >= need * 2
    return need * 2, shutil.disk_usage(folder).free >= need and shutil.disk_usage(temporary).free >= need


def _pages(db):
    size = db.execute('PRAGMA page_size').fetchone()[0]
    return db.execute('PRAGMA page_count').fetchone()[0], db.execute('PRAGMA freelist_count').fetchone()[0], size


def delete_report(path, identity, token, progress, stop, busy):
    """Delete the previewed report in one transaction, then compact the file when that is safe.

    A report still being saved is waited for: its rows appear in one transaction, so it is never cut in half.
    A download in progress keeps reading the report as it was when it began. Compaction runs only when the
    disk has room, no lookup is writing to the database and no stop was asked for; a stop during compaction
    keeps the deletion and the file as it was.
    """
    path = Path(path)
    progress(5, 'Deleting the chosen report')
    file_before = database_bytes(path)
    with Store(path).connection(timeout=DELETE_TIMEOUT) as db:
        db.execute('BEGIN IMMEDIATE')
        kind, created, rows = _report(db, identity)
        if (
            not isinstance(token, str)
            or not _TOKEN.fullmatch(token)
            or not hmac.compare_digest(token, _token(identity, created, rows))
        ):
            raise ValueError(STALE)
        if users(db, identity):
            raise ValueError(BLOCKED)
        _, free_before, page = _pages(db)
        for table in ('report_rows', 'report_facets'):
            db.execute('DELETE FROM ' + table + ' WHERE report_id=?', (identity,))
        db.execute('DELETE FROM reports WHERE id=?', (identity,))
        if db.execute("SELECT 1 FROM sqlite_schema WHERE name='collection_cleanup_previews'").fetchone():
            # An unconfirmed cleanup preview of this report cannot be confirmed any more.
            db.execute('DELETE FROM collection_cleanup_previews WHERE report=? AND result_id IS NULL', (identity,))
        count, free_after, _ = _pages(db)
    result = {
        'deleted': True,
        'id': identity,
        'kind': kind,
        'created': created,
        'rows': rows,
        'freed_bytes': (free_after - free_before) * page,
        'file_bytes_before': file_before,
        'compacted': False,
        'needed_bytes': 0,
    }
    live = (count - free_after) * page

    def finish(reason):
        result.update(reason=reason, file_bytes_after=database_bytes(path))
        return result

    if busy():
        return finish('busy')
    if stop.is_set():
        return finish('stopped')
    result['needed_bytes'], enough = room_needed(path, live)
    if not enough:
        return finish('no_room')
    try:
        progress(50, 'Giving the free space back to the disk')
    except InterruptedError:
        return finish('stopped')
    with closing(sqlite3.connect(path, timeout=DELETE_TIMEOUT, isolation_level=None)) as db:
        db.set_progress_handler(lambda: 1 if stop.is_set() else 0, COMPACT_CHECK_STEPS)
        try:
            db.execute('VACUUM')
        except sqlite3.OperationalError as error:
            # An interrupted compaction is rolled back; the file keeps its size and the deletion stays.
            return finish('stopped' if 'interrupt' in str(error) else 'failed')
        finally:
            db.set_progress_handler(None, 0)
        # A download that began earlier keeps its pages until it ends; the checkpoint does not wait for it.
        db.execute(f'PRAGMA busy_timeout={CHECKPOINT_WAIT_MS}')
        busy_readers = db.execute('PRAGMA wal_checkpoint(TRUNCATE)').fetchone()[0]
    result['compacted'] = True
    # A download that began before the deletion still reads the old pages; the file shrinks when it ends.
    return finish('reading' if busy_readers else 'compacted')

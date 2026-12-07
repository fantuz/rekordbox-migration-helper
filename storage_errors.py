"""Name a full or read-only data disk, and keep saved work readable while the disk is full."""

import errno
import logging
import os
from pathlib import Path
import shutil
import sqlite3

# Below this much free space the data disk counts as full. The desktop launcher asks for the same amount.
LOW_FREE_BYTES = 32 * 1024**2
FULL = 'The disk holding the Library Workbench data folder ({path}) is full: {free} free. Free space and retry.'
READ_ONLY = 'The Library Workbench data folder ({path}) is read-only or not writable. Check its permissions and retry.'
FULL_CODES = {errno.ENOSPC} | ({errno.EDQUOT} if hasattr(errno, 'EDQUOT') else set())
READ_ONLY_CODES = {errno.EROFS, errno.EACCES, errno.EPERM}
logger = logging.getLogger(__name__)
_reported = set()


class Message(str):
    """English text of a storage problem that also carries its catalogue key and parameters."""

    key = ''
    params = {}


def free_bytes(data_dir):
    try:
        return shutil.disk_usage(data_dir).free
    except (OSError, ValueError):
        return None


def storage(data_dir):
    free = free_bytes(data_dir)
    return {'data_dir': str(data_dir), 'free_bytes': free, 'low': free is not None and free < LOW_FREE_BYTES}


def size_text(value):
    if value is None:
        return 'unknown'
    for unit in ('bytes', 'KB', 'MB', 'GB', 'TB'):
        if value < 1024 or unit == 'TB':
            return f'{value:,} {unit}' if unit == 'bytes' else f'{value:,.1f} {unit}'
        value /= 1024


def chain(error):
    seen = set()
    while error is not None and id(error) not in seen and len(seen) < 16:
        seen.add(id(error))
        yield error
        error = error.__cause__ or error.__context__


def inside(filename, data_dir):
    try:
        Path(os.fsdecode(filename)).resolve().relative_to(Path(data_dir).resolve())
        return True
    except (OSError, TypeError, ValueError, RuntimeError):
        return False


def classify(error, data_dir):
    """Return 'full', 'read_only' or None for an exception and the exceptions it was raised from."""
    low = None
    for item in chain(error):
        if isinstance(item, OSError):
            if item.errno in FULL_CODES:
                return 'full'
            if item.errno in READ_ONLY_CODES:
                # A music file or a chosen folder elsewhere that cannot be written is not a data folder problem.
                if item.filename is not None and inside(item.filename, data_dir):
                    return 'read_only'
                if item.filename is None and item.errno == errno.EROFS:
                    return 'read_only'
        elif isinstance(item, sqlite3.Error):
            text = str(item).lower()
            if 'database or disk is full' in text:
                return 'full'
            if 'disk i/o error' in text or 'readonly database' in text:
                # A working database opened read-only on a full disk refuses writes as read-only.
                if low is None:
                    low = storage(data_dir)['low']
                if low:
                    return 'full'
                if 'readonly database' in text:
                    return 'read_only'
    return None


def describe(error, data_dir):
    """English message for a full or read-only data disk, or None for any other failure."""
    kind = classify(error, data_dir)
    if kind is None:
        return None
    params = {'path': str(data_dir)}
    if kind == 'full':
        params['free'] = size_text(free_bytes(data_dir))
    template = FULL if kind == 'full' else READ_ONLY
    message = Message(template.format(**params))
    message.key, message.params = template, params
    return message


def fields(message, prefix):
    """The catalogue key and parameters of ``message`` under ``prefix``, so the page can translate it."""
    if not isinstance(message, Message):
        return {}
    return {prefix + '_key': message.key, prefix + '_params': dict(message.params)}


def report_once(key, message, *args):
    """Log a storage problem the first time this process meets it."""
    if key not in _reported:
        _reported.add(key)
        logger.warning(message, *args)


def connect(path, *, timeout=30, prepare=None):
    """Open a SQLite file. When it cannot be opened for writing, open a read-only view if that view is complete.

    A WAL database whose last connection closed has no -wal or -shm file. Opening it again must create
    them, which fails on a full or read-only disk. When the -wal file is absent or empty, every saved
    change is in the main file, so an immutable read-only connection reads exactly what was saved.
    """
    path = Path(path)
    db = sqlite3.connect(path, timeout=timeout)
    try:
        if prepare is None:
            db.execute('PRAGMA schema_version').fetchone()
        else:
            prepare(db)
        return db
    except sqlite3.OperationalError as error:
        db.close()
        fallback = read_only(path, error)
        if fallback is None:
            raise
        return fallback
    except BaseException:
        db.close()
        raise


def read_only(path, error):
    text = str(error).lower()
    if 'locked' in text or 'busy' in text:
        return None
    try:
        if not path.is_file():
            return None
        log = path.with_name(path.name + '-wal')
        if log.exists() and log.stat().st_size:
            return None
        db = sqlite3.connect(path.resolve().as_uri() + '?mode=ro&immutable=1', uri=True)
    except (OSError, ValueError, sqlite3.Error):
        return None
    try:
        db.execute('PRAGMA schema_version').fetchone()
    except sqlite3.Error:
        db.close()
        return None
    report_once(
        'read-only:' + str(path), 'Reading %s read-only because it could not be opened for writing: %s', path, error
    )
    return db

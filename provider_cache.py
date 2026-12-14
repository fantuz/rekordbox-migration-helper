"""Clear the MusicBrainz response cache when the app stops (#281).

The cache keeps provider answers for up to 30 days. At shutdown its rows are
deleted with ``secure_delete`` on, so SQLite overwrites the freed pages in
place. A ``VACUUM`` would rewrite the whole working database instead, which on
a multi-gigabyte database took minutes and needed as much free disk space.
"""

from contextlib import closing
from pathlib import Path
import sqlite3


def clear(path, timeout=30):
    """Remove cached provider answers from the working database at ``path``; do nothing when there are none."""
    path = Path(path)
    if not path.is_file():
        return
    with closing(sqlite3.connect(path, timeout=timeout)) as db:
        if not db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='mb_cache'").fetchone():
            return
        if not db.execute('SELECT 1 FROM mb_cache LIMIT 1').fetchone():
            return
        db.execute('PRAGMA secure_delete=ON')
        db.execute('DELETE FROM mb_cache')
        db.commit()
        # Moves the overwritten pages into the main file and empties the write-ahead log.
        db.execute('PRAGMA wal_checkpoint(TRUNCATE)')

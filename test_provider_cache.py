"""Clearing the MusicBrainz response cache at shutdown (#281)."""

from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest

import provider_cache


def statements(path, action):
    """Run ``action`` and return the SQL statements it sent to the database at ``path``."""
    seen = []
    original = sqlite3.connect

    def traced(*args, **kwargs):
        db = original(*args, **kwargs)
        db.set_trace_callback(seen.append)
        return db

    provider_cache.sqlite3.connect = traced
    try:
        action()
    finally:
        provider_cache.sqlite3.connect = original
    return seen


class ProviderCacheTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / 'workbench-sidecar.sqlite3'
        with closing(sqlite3.connect(self.path)) as db:
            db.execute('PRAGMA journal_mode=WAL')
            db.execute('CREATE TABLE mb_cache(key TEXT PRIMARY KEY,created REAL,expires REAL,payload TEXT)')
            db.execute('CREATE TABLE snapshots(id TEXT PRIMARY KEY,payload TEXT)')
            db.execute("INSERT INTO snapshots VALUES ('s','" + 'kept library ' * 2000 + "')")
            db.commit()

    def fill(self):
        with closing(sqlite3.connect(self.path)) as db:
            db.executemany(
                'INSERT INTO mb_cache VALUES (?,?,?,?)',
                [('k%d' % n, 0, 1, 'private-provider-answer-%d ' % n * 40) for n in range(200)],
            )
            db.commit()

    def test_cached_answers_are_removed_and_overwritten_without_a_vacuum(self):
        self.fill()
        sent = statements(self.path, lambda: provider_cache.clear(self.path))
        self.assertFalse([s for s in sent if s.strip().upper().startswith('VACUUM')], sent)
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM mb_cache').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT count(*) FROM snapshots').fetchone()[0], 1)
        # secure_delete overwrites the freed pages, and the checkpoint moves them into the main file.
        data = self.path.read_bytes() + (
            Path(str(self.path) + '-wal').read_bytes() if Path(str(self.path) + '-wal').exists() else b''
        )
        self.assertNotIn(b'private-provider-answer', data)

    def test_an_empty_cache_leaves_the_database_untouched(self):
        before = self.path.stat().st_mtime_ns
        sent = statements(self.path, lambda: provider_cache.clear(self.path))
        self.assertFalse([s for s in sent if s.strip().upper().startswith(('DELETE', 'VACUUM'))], sent)
        self.assertEqual(self.path.stat().st_mtime_ns, before)

    def test_a_missing_database_or_table_is_not_an_error(self):
        provider_cache.clear(self.path.with_name('absent.sqlite3'))
        with closing(sqlite3.connect(self.path)) as db:
            db.execute('DROP TABLE mb_cache')
        provider_cache.clear(self.path)


if __name__ == '__main__':
    unittest.main()

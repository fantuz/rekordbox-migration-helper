"""Sidecar tables for Library history (design 2026-12-13)."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import history_store
from workbench_store import Store


class HistoryStoreTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = Store(Path(temp.name) / 'workbench-sidecar.sqlite3')

    def tables(self):
        with self.store.connection() as db:
            return {row[0] for row in db.execute("SELECT name FROM sqlite_schema WHERE type='table'")}

    def test_tables_are_created_once_and_idempotent(self):
        history_store.ensure_tables(self.store)
        history_store.ensure_tables(self.store)
        self.assertLessEqual(
            {
                'history_backups',
                'history_sessions',
                'history_captures',
                'history_events',
                'history_maintenance',
                'history_locks',
            },
            self.tables(),
        )

    def test_library_key_is_stable_and_case_insensitive_on_windows_paths(self):
        first = history_store.library_key('4099261264', 'C:\\Users\\X\\rekordbox')
        second = history_store.library_key('4099261264', 'c:/users/x/rekordbox/')
        self.assertEqual(first, second)
        self.assertEqual(len(first), 16)
        self.assertNotEqual(first, history_store.library_key('3908844019', 'C:\\Users\\X\\rekordbox'))
        self.assertEqual(history_store.library_key(None, '/x'), history_store.library_key('', '/x'))

    def test_backup_facts_round_trip_and_unique_by_name_size_mtime(self):
        facts = {
            'name': 'master.backup.20261213.db',
            'size': 10,
            'mtime': 1797161984.8,
            'close_time': '2026-12-13T11:39:44+00:00',
            'local_update_count': 1115734,
            'last_update_count': 755237,
            'active_entries': 26326,
            'latest_change': '2026-12-13T11:19:26+00:00',
        }
        history_store.save_backup(self.store, 'key', facts)
        history_store.save_backup(self.store, 'key', facts)
        self.assertEqual(history_store.backups(self.store, 'key'), [facts])
        history_store.save_backup(self.store, 'key', {**facts, 'size': 11})
        self.assertEqual(len(history_store.backups(self.store, 'key')), 2)
        self.assertEqual(history_store.backups(self.store, 'other'), [])

    def test_lock_allows_one_owner_until_released(self):
        self.assertTrue(history_store.acquire(self.store, 'key', 'manual'))
        self.assertFalse(history_store.acquire(self.store, 'key', 'watcher'))
        self.assertTrue(history_store.acquire(self.store, 'other', 'watcher'))
        history_store.release(self.store, 'key', 'manual')
        self.assertTrue(history_store.acquire(self.store, 'key', 'watcher'))


if __name__ == '__main__':
    unittest.main()

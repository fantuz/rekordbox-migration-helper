"""One-year retention and the forced clean-up below 20% free space (design 2026-12-13)."""

from collections import namedtuple
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

import history_maintenance
import history_store
from workbench_store import Store

Usage = namedtuple('Usage', 'total used free')
NOW = datetime(2026, 12, 13, 18, 0, tzinfo=timezone.utc)


def iso(days_ago):
    return (NOW - timedelta(days=days_ago)).isoformat()


class FakeDisk:
    """Free ratios returned one per measurement; the last one repeats."""

    def __init__(self, *ratios):
        self.ratios = list(ratios)
        self.calls = 0

    def __call__(self, path):
        ratio = self.ratios[min(self.calls, len(self.ratios) - 1)]
        self.calls += 1
        return Usage(1000, int(1000 * (1 - ratio)), int(1000 * ratio))


class MaintenanceTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.data = Path(self.temporary.name) / 'data'
        self.data.mkdir()
        self.owner = SimpleNamespace(DATA=self.data)
        self.store = Store(self.data / 'workbench-sidecar.sqlite3')
        history_store.ensure_tables(self.store)

    def tearDown(self):
        self.temporary.cleanup()

    def write(self, relative, size):
        path = self.data / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b'x' * size)
        return path

    def events(self, count, days_ago):
        history_store.save_events(
            self.store,
            'k',
            'c',
            [
                {
                    'kind': 'changed',
                    'entry_id': str(n),
                    'field': 'rating',
                    'start_at': iso(days_ago),
                    'end_at': iso(days_ago),
                }
                for n in range(count)
            ],
        )

    def test_prune_removes_rows_older_than_365_days_only(self):
        self.events(2, 400)
        self.events(3, 10)
        history_store.save_capture(
            self.store, 'k', {'capture_id': 'old', 'captured_at': iso(366), 'trigger': 'manual', 'automatic': 0}
        )
        history_store.save_capture(
            self.store, 'k', {'capture_id': 'new', 'captured_at': iso(1), 'trigger': 'manual', 'automatic': 0}
        )
        history_store.save_backup(
            self.store, 'k', {'name': 'master.backup.20251201.db', 'size': 1, 'mtime': 1.0, 'close_time': iso(377)}
        )
        history_store.save_backup(
            self.store, 'k', {'name': 'master.backup.20261212.db', 'size': 1, 'mtime': 2.0, 'close_time': iso(1)}
        )
        history_store.save_session(self.store, 'k', iso(500), 'watcher')
        history_store.save_session(self.store, 'k', iso(2), 'watcher')
        with self.store.connection() as db:
            db.execute(
                "INSERT INTO history_maintenance(at,reason,freed_bytes,detail) VALUES (?,?,0,NULL)", (iso(370), 'disk')
            )
            db.execute(
                "INSERT INTO history_maintenance(at,reason,freed_bytes,detail) VALUES (?,?,0,NULL)", (iso(3), 'disk')
            )
        self.assertEqual(history_maintenance.prune(self.store, NOW), 2 + 1 + 1 + 1 + 1)
        self.assertEqual(len(history_store.events(self.store, 'k')), 3)
        self.assertEqual([row['capture_id'] for row in history_store.captures(self.store, 'k')], ['new'])
        self.assertEqual([row['name'] for row in history_store.backups(self.store, 'k')], ['master.backup.20261212.db'])
        self.assertEqual(len(history_store.sessions(self.store, 'k')), 1)
        self.assertEqual(len(history_store.maintenance(self.store)), 1)

    def test_cleanup_order_stops_when_threshold_reached(self):
        leftover = self.write('history/k/journal-state.json.gz.partial', 50)
        old_auto = self.write('history/k/auto-old/history.json', 300)
        newest_auto = self.write('history/k/auto-new/history.json', 300)
        os.utime(old_auto.parent, (1, 1))
        self.events(4, 5)
        # 15% free at the start and after step 1; 25% after step 2.
        result = history_maintenance.ensure_space(self.owner, self.store, disk_usage=FakeDisk(0.15, 0.15, 0.25))
        self.assertEqual(result['state'], 'cleaned')
        self.assertEqual([step['step'] for step in result['steps']], ['temporary', 'automatic_captures'])
        self.assertFalse(leftover.exists())
        self.assertFalse(old_auto.parent.exists())
        self.assertTrue(newest_auto.exists())
        self.assertEqual(len(history_store.events(self.store, 'k')), 4)
        self.assertGreaterEqual(result['freed_bytes'], 350)
        self.assertEqual(history_store.maintenance(self.store)[0]['reason'], 'disk')

    def test_user_items_are_never_deleted_and_low_state_names_them(self):
        user_files = [
            self.write('analyzers/' + name + '/report.json', size) for name, size in (('a' * 32, 900), ('b' * 32, 50))
        ]
        user_files.append(self.write('exports/library.xml', 700))
        user_files.append(self.write('quick-exports/one.csv', 10))
        for n in range(4):
            user_files.append(self.write('storage/item' + str(n) + '.bin', 100 + n))
        self.store.save_snapshot({'tracks': [{'id': '1', 'title': 'x' * 200}]}, 'Saved')
        snapshots = self.store.snapshots()
        self.events(8, 5)
        result = history_maintenance.ensure_space(self.owner, self.store, disk_usage=FakeDisk(0.05))
        self.assertEqual(result['state'], 'low')
        self.assertTrue(all(path.exists() for path in user_files))
        self.assertEqual(self.store.snapshots(), snapshots)
        self.assertEqual(history_store.events(self.store, 'k'), [])
        items = result['largest_user_items']
        self.assertLessEqual(len(items), 5)
        self.assertEqual([item['bytes'] for item in items], sorted((item['bytes'] for item in items), reverse=True))
        self.assertEqual(items[0]['name'], 'a' * 32)

    def test_ok_when_enough_free_space(self):
        self.events(2, 5)
        result = history_maintenance.ensure_space(self.owner, self.store, disk_usage=FakeDisk(0.5))
        self.assertEqual((result['state'], result['steps'], result['freed_bytes']), ('ok', [], 0))
        self.assertEqual(history_store.maintenance(self.store), [])

    def test_unreadable_disk_usage_deletes_nothing(self):
        leftover = self.write('history/k/journal-state.json.gz.partial', 50)
        self.events(2, 5)

        def unreadable(path):
            raise PermissionError('network drive')

        history_maintenance._warned.clear()
        with self.assertLogs('history_maintenance', level='WARNING') as logged:
            first = history_maintenance.ensure_space(self.owner, self.store, disk_usage=unreadable)
            second = history_maintenance.ensure_space(self.owner, self.store, disk_usage=unreadable)
        self.assertEqual((first['state'], second['state']), ('unknown', 'unknown'))
        self.assertIsNone(first['free_ratio'])
        self.assertEqual(len(logged.records), 1)
        self.assertTrue(leftover.exists())
        self.assertEqual(len(history_store.events(self.store, 'k')), 2)
        self.assertEqual(history_store.maintenance(self.store), [])


if __name__ == '__main__':
    unittest.main()

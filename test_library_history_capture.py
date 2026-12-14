"""Each source-folder capture writes history.json and caches closing-backup facts (design 2026-12-13)."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import unittest

import history_fixture
import history_store
import library_history
from analyzer import analyze_folder
from workbench_store import Store


class CaptureHistoryTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / 'rekordbox'
        self.expected = history_fixture.thirteenth_december(self.source)
        self.store_path = self.root / 'data' / 'workbench-sidecar.sqlite3'
        self.store = Store(self.store_path)

    def capture(self, name='first'):
        output = self.root / 'data' / 'analyzers' / name
        report = analyze_folder(
            str(self.source),
            output,
            lambda *_: None,
            snapshot_root=self.root / 'temporary' / name,
            history_store_path=self.store_path,
        )
        return report, output

    def test_capture_writes_history_json_with_labels_and_backup_facts(self):
        report, output = self.capture()
        self.assertTrue(report['history_available'], report['messages'])
        history = json.loads((output / 'history.json').read_text(encoding='utf-8'))
        self.assertEqual(history['library']['dbid'], history_fixture.DBID)
        labels = {row['id']: (row['label'], row['reason']) for row in history['removed']}
        for identity, label in self.expected['labels'].items():
            self.assertEqual(labels[identity], label, identity)
        key = history['library']['key']
        facts = history_store.backups(self.store, key)
        self.assertEqual([row['name'] for row in facts], [b['name'] for b in self.expected['backups']])
        self.assertEqual([row['local_update_count'] for row in facts], [1107600, 1115734])
        self.assertEqual(facts[1]['close_time'], '2026-12-13T11:39:44+00:00')
        current = history['sessions'][-1]
        self.assertEqual(current['started_at'], self.expected['startup'])
        self.assertEqual(current['start_source'], 'startup_file')
        self.assertFalse((output.parent.parent.parent / 'temporary' / 'first' / 'history-scratch').exists())

    def test_backups_are_read_once(self):
        self.capture('first')
        with patch.object(library_history, '_read_backup', wraps=library_history._read_backup) as reader:
            self.capture('second')
        reader.assert_not_called()

    def test_unreadable_backup_is_skipped_with_message(self):
        broken = self.source / 'master.backup.20261212.db'
        broken.write_bytes(bytes(range(100)))
        report, output = self.capture()
        history = json.loads((output / 'history.json').read_text(encoding='utf-8'))
        (message,) = history['messages']
        self.assertEqual(message['key'], 'Closing backup {name} could not be read and was skipped.')
        self.assertEqual(message['params'], {'name': 'master.backup.20261212.db'})
        names = [row['name'] for row in history_store.backups(self.store, history['library']['key'])]
        self.assertEqual(names, ['master.backup.20261213.db'])
        self.assertTrue(report['history_available'])

    def test_history_json_lists_change_times_of_active_entries(self):
        _report, output = self.capture()
        updated = json.loads((output / 'history.json').read_text(encoding='utf-8'))['active_updated']
        self.assertEqual(sorted(updated), ['keep_raw', 'local'])
        self.assertTrue(all(value.endswith('+00:00') for value in updated.values()))

    def test_online_only_backup_is_skipped_without_copying(self):
        import media

        real = media.cloud_placeholder
        marked = (self.source / 'master.backup.20261212.db').stat().st_mtime
        online = lambda status: status.st_mtime == marked or real(status)  # noqa: E731
        with (
            patch('media.cloud_placeholder', online),
            patch('library_history.shutil.copyfile', wraps=__import__('shutil').copyfile) as copied,
        ):
            _report, output = self.capture()
        history = json.loads((output / 'history.json').read_text(encoding='utf-8'))
        self.assertEqual(
            [m['key'] for m in history['messages']], ['Closing backup {name} is online-only and was skipped.']
        )
        self.assertNotIn('master.backup.20261212.db', [Path(call.args[0]).name for call in copied.call_args_list])

    def test_size_series_counts_local_and_cloud_per_day(self):
        _report, output = self.capture()
        series = json.loads((output / 'history.json').read_text(encoding='utf-8'))['size_series']
        self.assertEqual(len(series['days']), len(series['local']))
        self.assertEqual(len(series['days']), len(series['cloud']))
        # The series ends on the capture's own day (UTC), whichever day the test runs.
        captured = json.loads((output / 'history.json').read_text(encoding='utf-8'))['captured_at']
        self.assertEqual(series['days'][-1], captured[:10])
        # Active at the end: 'local' and 'keep_raw' (both local); every cloud entry was removed.
        self.assertEqual((series['local'][-1], series['cloud'][-1]), (2, 0))
        # On the first day every fixture entry was active: 7 local and 6 cloud entries.
        self.assertEqual((series['local'][0], series['cloud'][0]), (7, 6))


if __name__ == '__main__':
    unittest.main()

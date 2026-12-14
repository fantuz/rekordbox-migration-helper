"""#282: the capture behind a snapshot is read without parsing the whole snapshot."""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import result_cache
from test_stored_json import library
from workbench_store import Store


class SnapshotCaptureTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = Store(Path(folder.name) / 'workbench-sidecar.sqlite3')
        self.saved = self.store.save_snapshot(library(30), 'Synthetic')
        result_cache._captures.clear()

    def test_the_capture_is_read_without_the_sql_full_document_reader(self):
        with patch('workbench_store.readable', side_effect=AssertionError('the whole payload was decoded')):
            self.assertEqual(
                result_cache.snapshot_capture(self.store, self.saved['id']), (self.saved['digest'], 'a' * 32)
            )

    def test_an_uncertain_quick_reading_falls_back_to_a_full_parse(self):
        with patch('stored_json.top_level_string', return_value=(False, None)):
            self.assertEqual(
                result_cache.snapshot_capture(self.store, self.saved['id']), (self.saved['digest'], 'a' * 32)
            )

    def test_an_unknown_snapshot_is_none(self):
        self.assertIsNone(result_cache.snapshot_capture(self.store, 'f' * 32))


if __name__ == '__main__':
    unittest.main()

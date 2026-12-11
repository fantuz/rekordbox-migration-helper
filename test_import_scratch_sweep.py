"""Start-up removes unfinished scratch catalogs from earlier runs without touching published workspaces (#192)."""
import logging
import tempfile
import unittest
from pathlib import Path

from import_artifacts import sweep_stale_attempts


class SweepStaleAttemptsTests(unittest.TestCase):
    def test_removes_only_catalog_only_attempts(self):
        with tempfile.TemporaryDirectory() as temp:
            data = Path(temp)
            workspace = data / ('a' * 32)
            stale = workspace / '.catalog-abc123'
            stale.mkdir(parents=True)
            (stale / 'catalog.sqlite3').write_bytes(b'x' * 100)
            (stale / 'catalog.sqlite3-wal').write_bytes(b'y')
            foreign = workspace / '.catalog-other'
            foreign.mkdir()
            (foreign / 'notes.txt').write_text('keep', encoding='utf-8')
            (workspace / 'state.json').write_text('{}', encoding='utf-8')
            unrelated = data / 'inputs' / '.catalog-x'
            unrelated.mkdir(parents=True)
            removed = sweep_stale_attempts(data, logging.getLogger('test'))
            self.assertEqual(removed, 1)
            self.assertFalse(stale.exists())
            self.assertTrue(foreign.exists())
            self.assertTrue((workspace / 'state.json').is_file())
            self.assertTrue(unrelated.exists())

    def test_missing_data_folder_is_not_an_error(self):
        self.assertEqual(sweep_stale_attempts(Path('/nonexistent-workbench-folder'), logging.getLogger('test')), 0)


if __name__ == '__main__':
    unittest.main()

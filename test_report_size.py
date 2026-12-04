"""The Recordbox source budget. Invented data only."""

from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

import stems_cache
from stems_cache import RECORDBOX_SOURCE_LIMIT, recordbox_source_matches


class RecordboxSourceBudgetTests(unittest.TestCase):
    def matches(self, count):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            tracks = [
                {'id': str(i), 'current_path': str(root / f'd{i % 50}' / f'Invented {i}.wav')} for i in range(count)
            ]
            rows = [{'recordbox_key': 'a' * 24, 'validation': 'recognized', 'format': 'recordbox_stems_v1'}]
            # The budget counts selected source files; reading their metadata is not what this test measures.
            with patch.object(stems_cache, 'selected_source', return_value=('unavailable', None, None)) as read:
                summary = recordbox_source_matches(
                    {'tracks': tracks}, rows, [root], lambda *_: None, time.monotonic() + 60
                )
            return summary, read.call_count

    def test_the_source_check_reads_up_to_fifty_thousand_selected_files(self):
        self.assertEqual(RECORDBOX_SOURCE_LIMIT, 50_000)
        summary, read = self.matches(50_000)
        self.assertEqual((read, summary['source_paths_unavailable']), (50_000, 50_000))
        self.assertTrue(summary['source_check_complete'])
        summary, read = self.matches(50_001)
        self.assertEqual((read, summary['source_paths_unavailable']), (50_000, 50_000))
        self.assertFalse(summary['source_check_complete'])
        # A budget stop is not a deadline stop.
        self.assertFalse(summary['deadline_reached'])


if __name__ == '__main__':
    unittest.main()

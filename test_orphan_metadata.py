from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
import wave

from orphan_metadata import capture_orphans


class OrphanMetadataTests(TestCase):
    def test_capture_limit_reports_exact_unread_count_without_reading_tail(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            audio = root / 'Artist - Song.wav'
            with wave.open(str(audio), 'wb') as stream:
                stream.setparams((1, 2, 8000, 800, 'NONE', 'not compressed'))
                stream.writeframes(b'\x00' * 1600)
            unseen = root / 'not-present.wav'
            inventory = {'roots': [directory], 'orphans': [{'path': str(audio)}, {'path': str(unseen)}]}
            snapshot = capture_orphans(inventory, lambda *_: None, limit=1)
            self.assertEqual(snapshot['files_total'], 2)
            self.assertEqual(snapshot['files_not_read'], 1)
            self.assertEqual([track['title'] for track in snapshot['tracks']], ['Song'])
            self.assertEqual(len(snapshot['warnings']), 1)
            self.assertIn('1 inventory files were not read', snapshot['warnings'][0])
            self.assertNotIn(str(unseen), str(snapshot))

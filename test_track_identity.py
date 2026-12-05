"""A download file name is a hint only when it starts with a catalogue number; other names are not parsed."""

from itertools import product
from pathlib import PureWindowsPath
import unittest
from unittest.mock import patch

import track_identity
from track_identity import beatport_filename_hint


def parsed_hint(track):
    """The hint read from the parsed file name of every reference, with no shortcut."""
    value = track.get('filename') or track.get('current_path') or track.get('original_path')
    if not isinstance(value, str) or not value:
        return None
    path = PureWindowsPath(value)
    if path.suffix.casefold() not in track_identity._AUDIO_EXTENSIONS:
        return None
    match = track_identity._BEATPORT_FILENAME.fullmatch(path.stem)
    return match[1] if match else None


FOLDERS = ('', 'D:/Music/', 'D:\\Music\\', '/Volumes/USB/', '//server/share/', 'D:/12345678_In_Folder/', 'D:')
NAMES = (
    '12345678_Track_A_Original_Mix.wav',
    '12345678_Track_B_Remix(2).WAV',
    '123456_A_B.mp3',
    '12345_A_B.mp3',
    '12345678901_A_B.mp3',
    '02345678_A_B.mp3',
    '12345678_A.mp3',
    '12345678__A_B.mp3',
    '12345678_ A_B.mp3',
    'x12345678_A_B.mp3',
    '12345678_A_B.txt',
    '12345678_A_B',
    '12345678_A_B.mp3/',
    '12345678_A_B.mp3\\',
    'Synthetic 7.flac',
    'Artist - 12345678_Track_A.flac',
    '.mp3',
    '',
)


class FilenameHintTests(unittest.TestCase):
    def test_a_hint_is_read_as_from_the_parsed_file_name(self):
        hints = 0
        for folder, name in product(FOLDERS, NAMES):
            for track in (
                {'current_path': folder + name},
                {'filename': name, 'current_path': 'D:/Music/Other.mp3'},
                {'original_path': folder + name},
                {'current_path': '', 'original_path': folder + name},
            ):
                self.assertEqual(beatport_filename_hint(track), parsed_hint(track), track)
                hints += beatport_filename_hint(track) is not None
        self.assertGreater(hints, 50)
        for track in ({}, {'current_path': None}, {'current_path': 5}, {'filename': ['12345678_A_B.mp3']}):
            self.assertIsNone(beatport_filename_hint(track))
        self.assertEqual(beatport_filename_hint({'current_path': 'D:/Music/12345678_Track_A_Mix.wav'}), '12345678')

    def test_a_name_without_a_catalogue_number_is_not_parsed(self):
        # Every track of a library is asked; few carry a download name.
        with patch.object(track_identity, 'PureWindowsPath', wraps=PureWindowsPath) as parsed:
            for number in range(50):
                self.assertIsNone(beatport_filename_hint({'current_path': 'D:/Music/Artist/%d.flac' % number}))
            self.assertEqual(parsed.call_count, 0)
            self.assertEqual(beatport_filename_hint({'current_path': 'D:/Music/1234567_A_B.flac'}), '1234567')
            self.assertEqual(parsed.call_count, 1)


if __name__ == '__main__':
    unittest.main()

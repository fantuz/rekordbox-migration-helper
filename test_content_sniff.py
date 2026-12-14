"""#280: the player names what a file holds when the browser cannot decode it."""

import unittest

from preview_formats import content_check


ID3 = b'ID3\x04\x00\x00\x00\x00\x00\x10'
MP3_FRAME = b'\xff\xfb\x90\x64' + b'\0' * 12
ADTS = b'\xff\xf1\x50\x80' + b'\0' * 12
WAV = b'RIFF\x24\x00\x00\x00WAVEfmt '
FLAC = b'fLaC\x00\x00\x00\x22' + b'\0' * 8
MP4 = b'\x00\x00\x00\x20ftypM4A ' + b'\0' * 4
OGG = b'OggS\x00\x02' + b'\0' * 10
AIFF = b'FORM\x00\x00\x00\x2eAIFFCOMM'
ASF = bytes.fromhex('3026b2758e66cf11a6d900aa0062ce6c')
AVI = b'RIFF\x24\x00\x00\x00AVI LIST'


class ContentCheckTests(unittest.TestCase):
    def test_files_that_match_their_names(self):
        for suffix, head in (
            ('.mp3', ID3),
            ('.mp3', MP3_FRAME),
            ('.wav', WAV),
            ('.flac', FLAC),
            ('.flac', ID3),
            ('.m4a', MP4),
            ('.ogg', OGG),
            ('.opus', OGG),
            ('.aiff', AIFF),
            ('.aif', AIFF),
            ('.wma', ASF),
            ('.aac', ADTS),
            ('.alac', MP4),
        ):
            with self.subTest(suffix=suffix, head=head[:4]):
                self.assertEqual(content_check(suffix, head, 1000), ('expected', None))

    def test_a_file_holding_another_format_is_named(self):
        for suffix, head, name in (
            ('.mp3', MP4, 'MP4/AAC'),
            ('.mp3', WAV, 'WAV'),
            ('.mp3', ADTS, 'AAC'),
            ('.wav', MP3_FRAME, 'MP3'),
            ('.flac', OGG, 'Ogg'),
            ('.mp3', AVI, 'AVI video'),
            ('.m4a', FLAC, 'FLAC'),
            ('.aiff', ASF, 'WMA'),
        ):
            with self.subTest(suffix=suffix, name=name):
                self.assertEqual(content_check(suffix, head, 1000), ('other', name))

    def test_empty_and_unrecognised_files(self):
        self.assertEqual(content_check('.mp3', b'', 0), ('empty', None))
        self.assertEqual(content_check('.mp3', b'<!DOCTYPE html><html>', 900), ('unknown', None))
        self.assertEqual(content_check('.wav', b'\0' * 16, 4096), ('unknown', None))


if __name__ == '__main__':
    unittest.main()

"""The ColorTableIndex palette (#231)."""

from unittest import TestCase

from cue_colours import CONFIRMED, PALETTE, PICKER, confirmed_rgb, palette_colour, palette_rgb

# Red, Green and Blue that rekordbox wrote to its own XML export for cues with these indices.
REKORDBOX_XML = {
    1: (48, 90, 255),
    5: (80, 180, 255),
    9: (0, 224, 255),
    14: (31, 163, 146),
    22: (40, 226, 20),
    36: (255, 140, 0),
    42: (230, 40, 40),
    49: (222, 68, 207),
    56: (180, 50, 255),
    60: (170, 114, 255),
    62: (100, 115, 255),
}


class PaletteTests(TestCase):
    def test_confirmed_entries_match_rekordbox_xml(self):
        self.assertEqual(set(REKORDBOX_XML), CONFIRMED)
        for index, rgb in REKORDBOX_XML.items():
            self.assertEqual(palette_rgb(index), rgb, index)
            self.assertEqual(confirmed_rgb(index), dict(zip(('Red', 'Green', 'Blue'), map(str, rgb))))

    def test_table_shape(self):
        self.assertEqual(len(PALETTE), 64)
        self.assertEqual(len(set(PICKER)), 16)
        self.assertTrue(all(1 <= index <= 64 for index in PICKER))

    def test_index_bounds_and_types(self):
        self.assertEqual(palette_colour(1), '#305aff')
        self.assertEqual(palette_colour(64), '#ffffff')
        for value in (0, 65, -1, None, '1', 1.0, True):
            self.assertIsNone(palette_colour(value), value)
            self.assertIsNone(confirmed_rgb(value), value)

    def test_unconfirmed_indices_are_display_only(self):
        for index in (18, 26, 30, 32, 38, 45):
            self.assertIsNotNone(palette_colour(index))
            self.assertIsNone(confirmed_rgb(index))


class CaptureLayoutTests(TestCase):
    def test_captured_native_cues_read_the_palette_index(self):
        from track_playback import cue_fields, cue_times

        cues = [
            {'in_ms': 1000, 'kind': 1, 'color_index': 22, 'color': 0xFF0000},
            {'in_ms': 2000, 'kind': 2, 'color_index': 0},
        ]
        self.assertEqual(
            cue_times(cue_fields(cues, 'native'), 'native'),
            [
                {'seconds': 1, 'kind': 'hot', 'letter': 'A', 'color': '#28e214'},
                {'seconds': 2, 'kind': 'hot', 'letter': 'B'},
            ],
        )

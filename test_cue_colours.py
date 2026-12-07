"""The ColorTableIndex palette (#231)."""

from unittest import TestCase

from cue_colours import PALETTE, PICKER, XML_CONFIRMED, confirmed_rgb, palette_colour, palette_rgb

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

# Solid swatch pixels of rekordbox 7's 16-colour cue picker, row by row (index: RGB).
REKORDBOX_PICKER = {
    49: (222, 68, 207),
    56: (180, 50, 255),
    60: (170, 114, 255),
    62: (100, 115, 255),
    1: (48, 90, 255),
    5: (80, 180, 255),
    9: (0, 224, 255),
    14: (31, 163, 146),
    18: (16, 177, 118),
    22: (40, 226, 20),
    26: (165, 225, 22),
    30: (180, 190, 4),
    32: (195, 175, 4),
    38: (224, 100, 27),
    42: (230, 40, 40),
    45: (255, 18, 123),
}


class PaletteTests(TestCase):
    def test_confirmed_entries_match_rekordbox_xml(self):
        self.assertEqual(set(REKORDBOX_XML), XML_CONFIRMED)
        for index, rgb in REKORDBOX_XML.items():
            self.assertEqual(palette_rgb(index), rgb, index)
            self.assertEqual(confirmed_rgb(index), dict(zip(('Red', 'Green', 'Blue'), map(str, rgb))))

    def test_picker_swatches_match_and_agree_with_xml(self):
        self.assertEqual(tuple(REKORDBOX_PICKER), PICKER)
        for index, rgb in REKORDBOX_PICKER.items():
            self.assertEqual(palette_rgb(index), rgb, index)
            if index in REKORDBOX_XML:
                self.assertEqual(REKORDBOX_XML[index], rgb, index)
                self.assertIsNotNone(confirmed_rgb(index), index)
            else:
                self.assertIsNone(confirmed_rgb(index), index)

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
        # Entries outside the picker and rekordbox's XML, such as 2, 48 and 63.
        for index in (2, 48, 63):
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

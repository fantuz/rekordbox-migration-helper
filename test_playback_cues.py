"""Cue details for the built-in player, from every library layout, with invented data only."""

from unittest import TestCase

from track_playback import (
    MAX_PLAYBACK_CUES,
    compact_playback_track,
    cue_colour,
    cue_fields,
    cue_name,
    cue_times,
    track_cue_fields,
    workspace_cue_fields,
    xml_playback_cue_times,
)


def playback(track):
    return cue_times(*track_cue_fields(track))


class CueNameTests(TestCase):
    def test_names_are_trimmed_single_line_and_free_of_control_and_direction_characters(self):
        self.assertEqual(cue_name('  ‮Drop\x00 \n\t here⁦‏  '), 'Drop here')
        self.assertEqual(cue_name('Break down\x7f'), 'Break down')
        self.assertEqual(cue_name('日本語 · العربية 🎧'), '日本語 · العربية 🎧')
        self.assertEqual(cue_name('<b>Intro</b> & "outro"'), '<b>Intro</b> & "outro"')

    def test_long_names_are_capped_and_marked(self):
        name = cue_name('x' * 41)
        self.assertEqual(len(name), 40)
        self.assertTrue(name.endswith('…'))
        self.assertEqual(cue_name('y' * 40), 'y' * 40)

    def test_missing_and_unsupported_names_are_empty(self):
        for value in (None, 7, ['Drop'], {'name': 'Drop'}, '', ' ​⁦ '):
            self.assertEqual(cue_name(value), '')


class CueColourTests(TestCase):
    def test_only_six_digit_rgb_is_accepted_and_written_in_lower_case(self):
        self.assertEqual(cue_colour('#28E214'), '#28e214')
        self.assertEqual(cue_colour('#ffffff'), '#ffffff')
        for value in ('28e214', '#28e2', '#28e21400', 'red', 'url(x)', '#28e21g', ' #28e214', None, 0x28E214, True):
            self.assertIsNone(cue_colour(value))

    def test_xml_red_green_blue_components_must_all_be_bytes(self):
        self.assertEqual(cue_colour({'Red': '40', 'Green': '226', 'Blue': '20'}), '#28e214')
        self.assertEqual(cue_colour({'Red': '0', 'Green': '0', 'Blue': '0'}), '#000000')
        for value in (
            {'Red': '256', 'Green': '0', 'Blue': '0'},
            {'Red': '-1', 'Green': '0', 'Blue': '0'},
            {'Red': '1e2', 'Green': '0', 'Blue': '0'},
            {'Red': '10', 'Green': '20'},
            {'Red': '', 'Green': '0', 'Blue': '0'},
            {'Red': '0010', 'Green': '0', 'Blue': '0'},
        ):
            self.assertIsNone(cue_colour(value), value)


class CueDetailTests(TestCase):
    def test_loaded_native_workspace_cues_have_letters_loops_and_names(self):
        cues = [
            {'Kind': 1, 'InMsec': 9000, 'OutMsec': -1, 'Comment': ' Drop‮ ', 'Color': 3, 'ColorTableIndex': 1},
            {'Kind': 5, 'InMsec': 12000, 'OutMsec': 16000, 'Comment': ''},
            {'Kind': 9, 'InMsec': 20000},
            {'Kind': 17, 'InMsec': 21000},
            {'Kind': 0, 'InMsec': 3000, 'OutMsec': 5000, 'Comment': 'Intro loop'},
            {'Kind': 0, 'InMsec': 4000, 'OutMsec': 4000},
            {'Kind': 4, 'InMsec': 6000, 'OutMsec': 2000},
        ]
        self.assertEqual(
            cue_times(cue_fields(cues, 'workspace'), 'native'),
            [
                {'seconds': 3, 'kind': 'memory', 'end': 5, 'name': 'Intro loop'},
                {'seconds': 4, 'kind': 'memory'},
                {'seconds': 6, 'kind': 'cue'},
                {'seconds': 9, 'kind': 'hot', 'letter': 'A', 'name': 'Drop', 'color': '#305aff'},
                {'seconds': 12, 'kind': 'hot', 'letter': 'D', 'end': 16},
                {'seconds': 20, 'kind': 'hot', 'letter': 'H'},
                {'seconds': 21, 'kind': 'hot', 'letter': 'P'},
            ],
        )

    def test_native_hot_cue_palette_only_uses_explicit_confirmed_indices(self):
        indices = [1, 5, 9, 14, 22, 36, 42, 49, 56, 60, 62, 0, None, 48, 64, True, '49']
        expected = [
            '#305aff',
            '#50b4ff',
            '#00e0ff',
            '#1fa392',
            '#28e214',
            '#ff8c00',
            '#e62828',
            '#de44cf',
            '#b432ff',
            '#aa72ff',
            '#6473ff',
        ] + [None] * 6
        entries = [
            {'kind': 1, 'in_ms': n * 1000, 'color': 49, 'color_table_index': index} for n, index in enumerate(indices)
        ]
        self.assertEqual([cue.get('color') for cue in playback({'cues': entries})], expected)
        self.assertNotIn('color', playback({'cues': [{'kind': 0, 'in_ms': 1400, 'color_table_index': 49}]})[0])

    def test_workspace_exact_xml_precedes_confirmed_native_palette(self):
        entry = {'Kind': 1, 'InMsec': 12500, 'OutMsec': -1, 'ColorTableIndex': 49}
        mark = {'Type': '0', 'Start': '12.5', 'Num': '0', 'Red': '1', 'Green': '2', 'Blue': '3'}

        def color(marks):
            return cue_times(workspace_cue_fields([entry], marks), 'native')[0]['color']

        self.assertEqual(color([mark]), '#010203')
        self.assertEqual(color([{**mark, 'Start': '12.501'}]), '#de44cf')
        self.assertEqual(color([{**mark, 'Red': '300'}]), '#de44cf')
        self.assertEqual(color([mark, mark]), '#de44cf')
        self.assertEqual(entry['ColorTableIndex'], 49)

    def test_saved_native_snapshot_cues_use_the_captured_fields(self):
        track = {
            'cues': [
                {'kind': 2, 'in_ms': 1500, 'out_ms': 2500, 'label': 'Vocal', 'color': 3, 'uuid': 'invented'},
                {'kind': 0, 'in_ms': 500, 'out_ms': None, 'label': 'Cue(auto)'},
            ]
        }
        self.assertEqual(
            playback(track),
            [
                {'seconds': 0.5, 'kind': 'memory', 'name': 'Cue(auto)'},
                {'seconds': 1.5, 'kind': 'hot', 'letter': 'B', 'end': 2.5, 'name': 'Vocal'},
            ],
        )
        self.assertEqual(playback(compact_playback_track(track)), playback(track))

    def test_xml_position_marks_keep_slot_letter_colour_loop_and_name(self):
        marks = [
            {'Name': 'Build', 'Type': '0', 'Start': '12.5', 'Num': '0', 'Red': '40', 'Green': '226', 'Blue': '20'},
            {'Name': 'Memory loop', 'Type': '4', 'Start': '3.25', 'End': '5', 'Num': '-1'},
            {'Name': 'Bad colour', 'Type': '0', 'Start': '20', 'Num': '7', 'Red': '300', 'Green': '0', 'Blue': '0'},
            {'Name': 'Backwards loop', 'Type': '4', 'Start': '30', 'End': '29', 'Num': '2'},
            {'Name': 'Invalid time', 'Type': '0', 'Start': 'NaN', 'Num': '1'},
            {'Name': 'Unknown slot', 'Type': '0', 'Start': '40', 'Num': '16'},
        ]
        self.assertEqual(
            xml_playback_cue_times(marks),
            [
                {'seconds': 3.25, 'kind': 'memory', 'end': 5, 'name': 'Memory loop'},
                {'seconds': 12.5, 'kind': 'hot', 'letter': 'A', 'color': '#28e214', 'name': 'Build'},
                {'seconds': 20, 'kind': 'hot', 'letter': 'H', 'name': 'Bad colour'},
                {'seconds': 30, 'kind': 'hot', 'letter': 'C', 'name': 'Backwards loop'},
                {'seconds': 40, 'kind': 'cue', 'name': 'Unknown slot'},
            ],
        )

    def test_saved_playback_cues_are_validated_again_when_read(self):
        track = {
            'playback_cues': [
                {'seconds': 9, 'kind': 'hot', 'letter': 'B', 'color': '#FF8800', 'name': '  Lift⁧ ', 'end': 11},
                {'seconds': 3, 'kind': 'memory', 'letter': 'A', 'color': 'red', 'end': 2},
                {'seconds': 5, 'kind': 'hot', 'letter': 'Z', 'color': '#12345', 'name': 'n' * 60},
                {'seconds': 6, 'kind': 'cue', 'end': '7.5', 'name': ['not text']},
                {'seconds': 7, 'kind': 'unknown', 'letter': 'C'},
                {'seconds': -1, 'kind': 'hot', 'letter': 'A'},
            ]
        }
        self.assertEqual(
            playback(track),
            [
                {'seconds': 3, 'kind': 'memory'},
                {'seconds': 5, 'kind': 'hot', 'name': 'n' * 39 + '…'},
                {'seconds': 6, 'kind': 'cue', 'end': 7.5},
                {'seconds': 7, 'kind': 'cue'},
                {'seconds': 9, 'kind': 'hot', 'letter': 'B', 'end': 11, 'color': '#ff8800', 'name': 'Lift'},
            ],
        )

    def test_snapshots_saved_before_cue_details_still_load(self):
        track = {'playback_cues': [{'seconds': 9, 'kind': 'hot'}, {'seconds': 3, 'kind': 'memory'}]}
        self.assertEqual(playback(track), [{'seconds': 3, 'kind': 'memory'}, {'seconds': 9, 'kind': 'hot'}])
        self.assertEqual(playback(compact_playback_track(track)), playback(track))
        self.assertEqual(playback({'playback_cues': 'not a list'}), [])
        self.assertEqual(playback({}), [])

    def test_saved_round_trip_keeps_every_detail(self):
        marks = [
            {'Name': 'Build', 'Start': '12.5', 'Num': '0', 'Red': '40', 'Green': '226', 'Blue': '20'},
            {'Name': 'Memory loop', 'Start': '3.25', 'End': '5', 'Num': '-1'},
        ]
        stored = xml_playback_cue_times(marks)
        self.assertEqual(playback({'playback_cues': stored}), stored)

    def test_cues_are_capped_and_duplicates_are_drawn_once(self):
        many = [{'Kind': 0, 'InMsec': 1000 * index} for index in range(MAX_PLAYBACK_CUES * 3)]
        self.assertEqual(len(cue_times(cue_fields(many, 'workspace'), 'native')), MAX_PLAYBACK_CUES)
        twice = [{'Kind': 3, 'InMsec': 750, 'Comment': 'First'}, {'Kind': 3, 'InMsec': 750, 'Comment': 'Second'}]
        self.assertEqual(
            cue_times(cue_fields(twice, 'workspace'), 'native'),
            [{'seconds': 0.75, 'kind': 'hot', 'letter': 'C', 'name': 'First'}],
        )
        self.assertEqual(cue_fields('not a list', 'native'), ())

    def test_workspace_cue_colours_require_exact_unique_paired_xml_marks(self):
        cues = [
            {'Kind': 1, 'InMsec': 12500, 'OutMsec': -1, 'Comment': 'Native label', 'Color': 0xABCDEF},
            {'Kind': 0, 'InMsec': 19200, 'OutMsec': 20000, 'ColorTableIndex': 1},
            {'Kind': 2, 'InMsec': 12500, 'OutMsec': -1},
        ]
        rgb = {'Red': '40', 'Green': '226', 'Blue': '20'}
        hot = {'Type': '0', 'Start': '12.50000', 'Num': '0', **rgb}
        loop = {'Type': '4', 'Start': '19.2', 'End': '20.000', 'Num': '-1', **rgb}

        def colors(marks, entries=cues):
            return [cue.get('color') for cue in cue_times(workspace_cue_fields(entries, marks), 'native')]

        self.assertEqual(colors([hot, loop]), ['#28e214', None, '#28e214'])
        colored = cue_times(workspace_cue_fields(cues, [hot, loop]), 'native')[0]
        self.assertEqual(colored['name'], 'Native label')
        self.assertEqual(colors([hot, {**loop, 'End': '20.001'}]), ['#28e214', None, None])
        self.assertEqual(colors([{**hot, 'Start': '12.5000000000000001'}, loop]), [None, None, '#28e214'])
        self.assertEqual(colors([hot, {**hot, 'Red': '0'}, loop]), [None, None, '#28e214'])
        self.assertEqual(colors([hot, loop], [*cues, dict(cues[0])]), [None, None, '#28e214'])
        self.assertEqual(colors([{**hot, 'Type': '4'}]), [None, None, None])
        self.assertEqual(colors([{**hot, 'Red': '300'}]), [None, None, None])
        self.assertEqual(colors([hot] * (MAX_PLAYBACK_CUES * 4 + 1)), [None, None, None])
        self.assertEqual(colors(None), [None, None, None])

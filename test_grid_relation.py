"""How two saved beat grids differ, from generated DAT records."""

import math
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
import unittest

from grid_relation import grid_beats, relate
from test_asset_formats import anlz_file, pqtz_section, section
from test_engine import catalog
from test_sampler_links import build_backup, run_import


def constant(first_ms, bpm100=13000, beats=64, first_beat=1):
    period = 6_000_000 / bpm100
    return [((first_beat - 1 + i) % 4 + 1, bpm100, round(first_ms + i * period)) for i in range(beats)]


def dynamic(first_ms, beats=96, first_beat=1, swing=0.0):
    """A Dynamic grid: each beat has its own tempo, here drifting by a few milliseconds."""
    entries, time = [], float(first_ms)
    for i in range(beats):
        interval = 461.5 + 4 * math.sin(i / 7 + swing)
        entries.append(((first_beat - 1 + i) % 4 + 1, round(6_000_000 / interval), round(time)))
        time += interval
    return entries


def shifted(entries, ms):
    return [(bar, bpm, time + ms) for bar, bpm, time in entries]


def beats(entries, shift=0):
    return grid_beats(anlz_file(pqtz_section(entries, shift=shift)))


class GridBeatsTests(unittest.TestCase):
    def test_effective_times_and_bar_numbers(self):
        times, bars = beats(constant(240, first_beat=3), shift=-7)
        self.assertEqual((times[0], bars[0], bars[1], len(times)), (233, 3, 4, 64))

    def test_a_matching_sub_millisecond_table_refines_each_beat(self):
        from test_native_grid import MIRROR, RECORDS, media

        dat = anlz_file(media(), pqtz_section(RECORDS, shift=5))
        ext = anlz_file(media(), MIRROR)
        times, _ = grid_beats(dat, ext, min_beats=4)
        self.assertEqual(list(times), [226.002, 716.125, 1196.54, 1686.999])
        self.assertEqual(list(grid_beats(dat, None, min_beats=4)[0]), [226, 716, 1196, 1686])
        stale = anlz_file(media(), pqtz_section([(b, t, ms + 1) for b, t, ms in RECORDS], shift=5))
        self.assertEqual(list(grid_beats(stale, ext, min_beats=4)[0]), [227, 717, 1197, 1687])

    def test_short_invalid_and_missing_grids_have_no_beats(self):
        for data in (
            anlz_file(pqtz_section(constant(240)[:7])),
            anlz_file(pqtz_section([(1, 13000, 240), (5, 13000, 702)] * 4)),
            anlz_file(),
        ):
            self.assertIsNone(grid_beats(data))

    def test_beats_before_the_audio_start_are_compared_too(self):
        # #278: rekordbox keeps beats that a negative header shift puts before zero.
        times, _ = beats(constant(240), shift=-300)
        self.assertEqual(times[0], -60)
        self.assertEqual(relate(beats(constant(240), shift=-300), beats(constant(240), shift=-299)), {'kind': 'close'})
        self.assertEqual(
            relate(beats(constant(240), shift=-300), beats(constant(470), shift=-300)),
            {'kind': 'offset', 'ms': 230, 'percent': 50},
        )


class RelationTests(unittest.TestCase):
    def relate(self, a, b):
        return relate(beats(a), beats(b))

    def test_same_beats_within_a_millisecond_even_when_lengths_differ(self):
        for grid in (constant(240), dynamic(240)):
            with self.subTest(dynamic=grid[0][1] != grid[1][1]):
                self.assertEqual(self.relate(grid, grid[:40]), {'kind': 'close'})
                self.assertEqual(self.relate(grid, shifted(grid, 1)), {'kind': 'close'})
                # A grid that starts one beat later, with the next bar number, is the same grid.
                self.assertEqual(self.relate(grid, grid[1:]), {'kind': 'close'})

    def test_same_times_with_bar_1_on_another_beat(self):
        self.assertEqual(self.relate(constant(240), constant(240, first_beat=3)), {'kind': 'bar_start', 'beats': 2})
        self.assertEqual(
            self.relate(constant(240), constant(240 + 6_000_000 / 13000)), {'kind': 'bar_start', 'beats': 3}
        )
        self.assertEqual(self.relate(dynamic(240), dynamic(240, first_beat=2)), {'kind': 'bar_start', 'beats': 1})

    def test_constant_offset_in_milliseconds_and_share_of_a_beat(self):
        # A half-beat offset like the 231 ms pair in issue #263. At 130 BPM a beat lasts 461.5 ms.
        self.assertEqual(self.relate(constant(240), constant(470)), {'kind': 'offset', 'ms': 230, 'percent': 50})
        self.assertEqual(self.relate(constant(240), constant(140)), {'kind': 'offset', 'ms': -100, 'percent': -22})
        self.assertEqual(self.relate(constant(240), constant(1240)), {'kind': 'offset', 'ms': 77, 'percent': 17})
        self.assertEqual(
            self.relate(dynamic(240), shifted(dynamic(240), 120)), {'kind': 'offset', 'ms': 120, 'percent': 26}
        )

    def test_half_or_double_tempo(self):
        self.assertEqual(self.relate(constant(240), constant(240, bpm100=6500)), {'kind': 'tempo_octave'})
        self.assertEqual(self.relate(constant(240, bpm100=6500), constant(240)), {'kind': 'tempo_octave'})

    def test_other_differences_are_not_described(self):
        irregular = constant(240)
        irregular[21] = (1,) + irregular[21][1:]
        uneven = shifted(constant(240), 100)
        uneven[30] = uneven[30][:2] + (uneven[30][2] + 9,)
        nudged = constant(240)
        nudged[30] = nudged[30][:2] + (nudged[30][2] + 2,)
        for other in (
            constant(240, bpm100=12800),
            dynamic(240, swing=2.0),
            irregular,
            uneven,
            nudged,
            constant(29000, beats=12),
        ):
            with self.subTest(first=other[0]):
                self.assertIsNone(self.relate(constant(240), other))
        self.assertIsNone(relate(None, beats(constant(240))))
        self.assertIsNone(relate(beats(constant(240)), None))


class DuplicateReviewTests(unittest.TestCase):
    KINDS = ('grid_close', 'grid_bar_start_differs', 'grid_offset', 'grid_tempo_octave')

    def describe(self, relation, grids=('pqtz-timing-v1:a', 'pqtz-timing-v1:b')):
        c, pair = catalog([], [])
        for track, grid in zip(c.tracks.values(), grids):
            track.update(title='Track', artist='', preview_sha256=None, current_path=None, grid_sha256=grid)
        c.grid_relations = {'a~b': relation} if relation else {}
        return c.describe(pair)

    def test_each_relation_has_its_own_evidence(self):
        cases = (
            ('grid_bar_start_differs', {'kind': 'bar_start', 'beats': 1}),
            ('grid_offset', {'kind': 'offset', 'ms': 230, 'percent': 50}),
            ('grid_tempo_octave', {'kind': 'tempo_octave'}),
            ('grid_close', {'kind': 'close'}),
        )
        for flag, relation in cases:
            with self.subTest(flag=flag):
                row = self.describe(relation)
                self.assertTrue(row['evidence']['grid_differs'])
                self.assertEqual({k: row['evidence'][k] for k in self.KINDS}, {k: k == flag for k in self.KINDS})
                self.assertEqual(row['grid_relation'], relation)

    def test_agreeing_and_unknown_grids_have_no_relation(self):
        close = {'kind': 'close'}
        for relation, grids in (
            (None, ('pqtz-timing-v1:a', 'pqtz-timing-v1:a')),
            (close, ('a' * 64, 'b' * 64)),
            (None, ('pqtz-timing-v1:a', 'pqtz-timing-v1:b')),
        ):
            with self.subTest(grids=grids, relation=relation):
                row = self.describe(relation, grids)
                self.assertFalse(any(row['evidence'][k] for k in self.KINDS))
                self.assertIsNone(row['grid_relation'])

    def test_equal_millisecond_grids_with_different_fractions_are_close(self):
        row = self.describe({'kind': 'close'}, ('pqtz-timing-v1:a', 'pqtz-timing-v1:a'))
        self.assertEqual(
            (row['evidence']['grid_agrees'], row['evidence']['grid_differs'], row['evidence']['grid_close']),
            (False, True, True),
        )
        self.assertFalse(self.describe(None, ('pqtz-timing-v1:a', 'pqtz-timing-v1:a'))['evidence']['grid_differs'])

    def test_mp3_delay_has_its_own_evidence(self):
        row = self.describe({'kind': 'offset', 'ms': 51, 'percent': 11, 'mp3_delay': True})
        self.assertTrue(row['evidence']['grid_offset'] and row['evidence']['grid_mp3_delay'])
        self.assertFalse(self.describe({'kind': 'offset', 'ms': 51, 'percent': 11})['evidence']['grid_mp3_delay'])

    def test_import_compares_fractions_and_spots_mp3_delay(self):
        from test_native_grid import media

        grid = constant(240)
        body = struct.pack('>HHI', *grid[0]) + struct.pack('>HHI', *grid[-1])
        header = (
            struct.pack('>III', 0, 0x02000002, 0) + body + struct.pack('>II', len(grid), sum(map(sum, grid))) + bytes(8)
        )
        ext = anlz_file(media('D:/Music/b.wav'), section('PQT2', header, struct.pack('>H', 600) * len(grid)))
        with TemporaryDirectory() as tmp:
            song = {'title': 'Invented Song', 'artist': 'Fixture', 'size': 9000, 'length': 300}
            other = dict(song, title='Other Song', size=9100)
            tracks = [
                dict(song, id='a', grid=grid),
                dict(song, id='b', grid=grid, ext=ext),
                dict(other, id='c', grid=grid),
                dict(other, id='d', grid=shifted(grid, 51), path='D:/Music/d.mp3'),
                dict(song, title='Third', size=9200, id='e', grid=grid),
                dict(song, title='Third', size=9200, id='f', grid=shifted(grid, -51), path='D:/Music/f.mp3'),
                dict(song, title='Fourth', size=9300, id='g', grid=grid),
                dict(song, title='Fourth', size=9300, id='h', grid=grid, ext=ext),
            ]
            backup, xml = build_backup(tmp, tracks)
            result = run_import(self, backup, xml, Path(tmp) / 'saved')
        self.assertEqual(result.grid_relations['a~b'], {'kind': 'close'})
        self.assertTrue(result.descriptions['a~b']['evidence']['grid_close'])
        self.assertEqual(result.grid_relations['c~d'], {'kind': 'offset', 'ms': 51, 'percent': 11, 'mp3_delay': True})
        self.assertEqual(result.grid_relations['e~f'], {'kind': 'offset', 'ms': -51, 'percent': -11})
        # h's EXT belongs to b. Its fractions must not turn identical DAT grids into a disagreement.
        self.assertNotIn('g~h', result.grid_relations)
        self.assertTrue(result.descriptions['g~h']['evidence']['grid_agrees'])

    def test_import_records_how_paired_grids_differ(self):
        with TemporaryDirectory() as tmp:
            song = {'title': 'Invented Song', 'artist': 'Fixture', 'size': 9000, 'length': 300}
            tracks = [
                dict(song, id='a', grid=dynamic(240)),
                dict(song, id='b', grid=shifted(dynamic(240), 230)),
                dict(song, id='c', title='Another Song', grid=constant(240)),
            ]
            backup, xml = build_backup(tmp, tracks)
            result = run_import(self, backup, xml, Path(tmp) / 'saved')
        self.assertEqual(result.descriptions['a~b']['grid_relation'], {'kind': 'offset', 'ms': 230, 'percent': 50})
        self.assertTrue(result.descriptions['a~b']['evidence']['grid_offset'])
        self.assertEqual(list(result.grid_relations), ['a~b'])


if __name__ == '__main__':
    unittest.main()

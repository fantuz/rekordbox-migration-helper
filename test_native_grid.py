"""Generated desktop ANLZ records exercise whole-grid editing without personal music."""
import hashlib
import struct
import unittest

from asset_formats import anlz_sections, inspect_anlz
from grid_relation import grid_beats
from native_grid import grid_timing_digest, pair_mirror, plan_grid_nudge, xml_grid_beats
from test_asset_formats import anlz_file, pqtz_section, pssi_section, section
from test_native_embedding import embedding


def media(path='/Contents/test.wav'):
    encoded = (path + '\0').encode('utf-16-be')
    return section('PPTH', struct.pack('>I', len(encoded)), encoded)


RECORDS = [(3, 12403, 221), (4, 12403, 711), (1, 12399, 1191), (2, 12399, 1681)]
MIRROR = section(
    'PQT2', struct.pack('>III', 0, 0x02000002, 0) +
    struct.pack('>HHIHHI', *RECORDS[0], *RECORDS[-1]) +
    struct.pack('>II', 4, sum(sum(entry) for entry in RECORDS)) + bytes(8),
    struct.pack('>HHHH', 2, 125, 540, 999),
)
CLEARED = section('PQT2', struct.pack('>III', 0, 0x02000002, 0) + bytes(32))


def revision(table, number):
    table = bytearray(table)
    struct.pack_into('>I', table, 16, number)
    return bytes(table)


class GridNudgeTests(unittest.TestCase):
    def setUp(self):
        self.files = {
            'DAT': anlz_file(media(), pqtz_section(RECORDS, shift=5)),
            'EXT': anlz_file(media(), MIRROR, pssi_section()),
            '2EX': anlz_file(media()),
            '3EX': embedding(b'22'),
        }

    def plan(self, files=None, ms=1, **extra):
        return plan_grid_nudge(self.files if files is None else files, ms, track_id='22', **extra)

    def test_byte_exact_shift_and_repeat(self):
        changes, facts = self.plan()
        expected = [(bar, bpm, ms + 1) for bar, bpm, ms in RECORDS]
        self.assertEqual(changes, {'DAT': anlz_file(media(), pqtz_section(expected, shift=5)),
                                   'EXT': anlz_file(media(), CLEARED, pssi_section())})
        self.assertEqual(facts, dict(beats=4, first_ms=226, last_ms=1686, mirror='populated',
                                     cleared_entries=4, shift_ms=1, media_path='/Contents/test.wav',
                                     bar_origin_beat=None))
        second, facts = self.plan(self.files | changes, ms=-1)
        self.assertEqual(second, {'DAT': self.files['DAT']})
        self.assertEqual(facts['mirror'], 'cleared')

    def test_absent_table_and_signed_xml(self):
        changes, facts = self.plan({'DAT': self.files['DAT']})
        self.assertEqual(set(changes), {'DAT'})
        self.assertEqual(facts['mirror'], 'absent')
        self.assertEqual(list(xml_grid_beats(changes['DAT'])), [(b, t, ms + 6) for b, t, ms in RECORDS])
        self.assertEqual(list(xml_grid_beats(anlz_file())), [])
        self.assertEqual(list(xml_grid_beats(anlz_file(pqtz_section(entries=())))), [])

    def test_nudge_keeps_an_explicit_bar_origin(self):
        # rekordbox empties only the anchors, count and checksum and keeps the Set 1.1 beat.
        def origin(raw, beat):
            raw = bytearray(raw)
            struct.pack_into('>I', raw, 48, beat)
            return bytes(raw)
        files = self.files | {'EXT': anlz_file(media(), origin(MIRROR, 3), pssi_section())}
        changes, facts = self.plan(files)
        kept = anlz_file(media(), origin(CLEARED, 3), pssi_section())
        self.assertEqual(changes['EXT'], kept)
        self.assertEqual((facts['mirror'], facts['bar_origin_beat']), ('populated', 3))
        back, facts = self.plan(files | changes, ms=-1)
        self.assertEqual(back, {'DAT': self.files['DAT']})
        self.assertEqual((facts['mirror'], facts['bar_origin_beat']), ('cleared', 3))
        for table, beat in ((MIRROR, 5), (CLEARED, 5), (CLEARED, 2**31)):
            with self.subTest(beat=beat, cleared=table is CLEARED), self.assertRaises(ValueError):
                self.plan(self.files | {'EXT': anlz_file(media(), origin(table, beat))})

    def test_older_table_revision_is_cleared_like_the_desktop_one(self):
        # rekordbox 7.3.0 capture (#292): one whole-grid shift on a track with a populated 0x01000002
        # table moved every stored beat, kept the header offset, and emptied the table to its 56-byte
        # header with the same revision. Nothing else in the DAT or EXT changed.
        older, cleared = revision(MIRROR, 0x01000002), revision(CLEARED, 0x01000002)
        files = self.files | {'EXT': anlz_file(media(), older, pssi_section())}
        changes, facts = self.plan(files)
        expected = [(bar, bpm, ms + 1) for bar, bpm, ms in RECORDS]
        self.assertEqual(changes, {'DAT': anlz_file(media(), pqtz_section(expected, shift=5)),
                                   'EXT': anlz_file(media(), cleared, pssi_section())})
        self.assertEqual((facts['mirror'], facts['cleared_entries']), ('populated', 4))
        back, facts = self.plan(files | changes, ms=-1)
        self.assertEqual((back, facts['mirror']), ({'DAT': self.files['DAT']}, 'cleared'))
        for table in (revision(MIRROR, 0x03000002), cleared[:24] + b'\0\0\0\1' + cleared[28:]):
            with self.subTest(table=table[16:20].hex()), self.assertRaises(ValueError):
                self.plan(self.files | {'EXT': anlz_file(media(), table)})

    def test_checks_native_mirror_before_clearing(self):
        for at in (12, 16, 20, 24, 32, 40, 44, 48, 56):
            bad = bytearray(MIRROR)
            bad[at] ^= 0x80
            with self.subTest(at=at), self.assertRaises(ValueError):
                self.plan(self.files | {'EXT': anlz_file(media(), bytes(bad))})
        with self.assertRaises(ValueError):
            self.plan(self.files | {'EXT': anlz_file(media(), MIRROR, MIRROR)})

    def test_rejects_duplicate_timestamps_unknown_sections_and_media_mismatch(self):
        invalid = (pqtz_section([(1, 12800, 7), (2, 12800, 7)]),
                   pqtz_section([(9, 12000, 16)]), pqtz_section([(1, 0, 8)]),
                   pqtz_section(RECORDS) + pqtz_section(RECORDS),
                   section('PQT9'), pqtz_section(RECORDS, extra=bytes(4)))
        for tag in invalid:
            with self.subTest(tag=tag[:12]), self.assertRaises(ValueError):
                list(xml_grid_beats(anlz_file(tag)))
        for patch in ({'DAT': anlz_file(media(), pqtz_section(RECORDS), section('ABCD'))},
                      {'2EX': anlz_file(media(), pqtz_section(RECORDS))},
                      {'EXT': anlz_file(media('/Contents/other.wav'), MIRROR)},
                      {'4EX': b'new'}, {'3EX': b'unknown'}, {'3EX': embedding(b'12')}):
            with self.subTest(keys=list(patch)), self.assertRaises(ValueError):
                self.plan(self.files | patch)

    def test_timestamp_bounds_and_unassigned_embedding(self):
        for rows, shift, delta in (([(1, 12000, 0)], 5, -1),
                                   ([(1, 12000, 1)], -1, -1),
                                   ([(1, 12000, 0xffffffff)], 0, 1)):
            with self.assertRaises(ValueError):
                self.plan({'DAT': anlz_file(media(), pqtz_section(rows, shift=shift))}, ms=delta)
        for offset in (0, True, 0.5, '1', -2, 2, 2**33):
            with self.subTest(offset=offset), self.assertRaises(ValueError):
                self.plan(ms=offset)
        sentinel = embedding(b'0')
        files = self.files | {'3EX': sentinel}
        with self.assertRaises(ValueError):
            self.plan(files)
        with self.assertRaises(ValueError):
            self.plan(files, registered_embedding_sha256='0' * 64)
        self.assertIn('DAT', self.plan(files, registered_embedding_sha256=hashlib.sha256(sentinel).hexdigest())[0])

    def test_effective_upper_bound_before_and_after_nudge(self):
        # Raw values fit uint32 in every case. A header shift can put the last beat outside it.
        def dat(last_ms):
            return anlz_file(media(), pqtz_section([(1, 12000, 100), (2, 12000, last_ms)], shift=1))

        changed, _ = self.plan({'DAT': dat(0xfffffffd)})
        self.assertEqual(list(xml_grid_beats(changed['DAT']))[-1][-1], 0xffffffff)
        for last, delta in ((0xfffffffe, 1), (0xffffffff, -1)):
            with self.subTest(last=last), self.assertRaisesRegex(ValueError, 'native timestamp range'):
                self.plan({'DAT': dat(last)}, ms=delta)


class PairMirrorTests(unittest.TestCase):
    def test_foreign_or_unproven_media_cannot_supply_fractions_or_bar_origin(self):
        raw = pqtz_section(RECORDS, shift=5)
        dat = anlz_file(media(), raw)
        ext = anlz_file(media(), MIRROR)
        cleared = bytearray(CLEARED)
        struct.pack_into('>I', cleared, 48, 3)
        for paths in ((), (media('/Contents/else.wav'),), (media(), media()), (media(''),)):
            for first, second in ((anlz_file(*paths, raw), ext), (dat, anlz_file(*paths, MIRROR)),
                                  (dat, anlz_file(*paths, bytes(cleared)))):
                with self.subTest(paths=paths, dat_size=len(first), ext_size=len(second)):
                    self.assertEqual(pair_mirror(first, second),
                                     dict(state='mismatch', fractions=None, bar_origin_beat=None))
                    times, _ = grid_beats(first, second, min_beats=4)
                    self.assertEqual(list(times), [226, 716, 1196, 1686])

    def test_states_fractions_and_bar_start_of_a_dat_and_ext_pair(self):
        dat = anlz_file(media(), pqtz_section(RECORDS, shift=5))
        for table, expected in ((MIRROR, ('populated', [2, 125, 540, 999], None)),
                                (revision(MIRROR, 0x01000002), ('populated', [2, 125, 540, 999], None)),
                                (CLEARED, ('cleared', None, None))):
            with self.subTest(table=table[16:20].hex(), length=len(table)):
                result = pair_mirror(dat, anlz_file(media(), table))
                self.assertEqual((result['state'], result['fractions'], result['bar_origin_beat']), expected)
        origin = bytearray(CLEARED)
        struct.pack_into('>I', origin, 48, 3)
        self.assertEqual(pair_mirror(dat, anlz_file(media(), bytes(origin)))['bar_origin_beat'], 3)
        self.assertEqual(pair_mirror(dat, anlz_file(media()))['state'], 'absent')
        self.assertEqual(pair_mirror(dat, None)['state'], 'absent')

    def test_stale_unknown_and_unreadable_pairs(self):
        dat = anlz_file(media(), pqtz_section(RECORDS, shift=5))
        stale = anlz_file(media(), pqtz_section([(b, t, ms + 1) for b, t, ms in RECORDS]))
        self.assertEqual(pair_mirror(stale, anlz_file(media(), MIRROR))['state'], 'mismatch')
        self.assertEqual(pair_mirror(dat, anlz_file(media(), revision(MIRROR, 0x03000002)))['state'], 'unsupported')
        for broken in (b'PMAI', anlz_file(media(), MIRROR)[:-3]):
            with self.subTest(size=len(broken)):
                self.assertEqual(pair_mirror(dat, broken)['state'], 'unreadable')
                self.assertEqual(pair_mirror(broken, anlz_file(media(), MIRROR))['state'], 'unreadable')
        self.assertEqual(pair_mirror(anlz_file(media()), anlz_file(media(), MIRROR))['state'], 'mismatch')


class OneRecordTimesTests(unittest.TestCase):
    """#278: one fixture read raw, with the PQTZ header shift and with the EXT's fraction, each applied once.

    The first beat is stored at 100 ms with a 999 microsecond fraction. A +414 ms header edit
    makes it 514 ms (514.999 ms with the fraction); a -166 ms edit makes it -66 ms (-65.001 ms),
    a beat before the start of the audio that rekordbox keeps (fantuz/recordbox#221).
    """

    RAW = [(1, 12800, 100), (2, 12800, 569), (3, 12800, 1038), (4, 12800, 1506)]
    FRACTIONS = (999, 0, 500, 250)

    def files(self, shift):
        table = section(
            'PQT2', struct.pack('>III', 0, 0x02000002, 0)
            + struct.pack('>HHIHHI', *self.RAW[0], *self.RAW[-1])
            + struct.pack('>II', 4, sum(sum(entry) for entry in self.RAW)) + bytes(8),
            struct.pack('>HHHH', *self.FRACTIONS),
        )
        return anlz_file(media(), pqtz_section(self.RAW, shift=shift)), anlz_file(media(), table)

    def test_the_header_shift_and_the_fraction_are_each_applied_once(self):
        for shift, effective, precise in ((414, 514, 514.999), (-166, -66, -65.001), (0, 100, 100.999)):
            with self.subTest(shift=shift):
                dat, ext = self.files(shift)
                grid = inspect_anlz(dat, len(dat), {})['beat_grid_evidence'][0]
                self.assertEqual((grid['raw_first_ms'], grid['header_shift_ms'], grid['effective_first_ms']),
                                 (100, shift, effective))
                self.assertEqual([ms for _beat, _bpm, ms in xml_grid_beats(dat)],
                                 [ms + shift for _beat, _bpm, ms in self.RAW])
                self.assertEqual(pair_mirror(dat, ext)['state'], 'populated')
                times, bars = grid_beats(dat, ext, min_beats=4)
                self.assertAlmostEqual(float(times[0]), precise, places=6)
                self.assertEqual(list(bars), [1, 2, 3, 4])
                sections, _state, _detail = anlz_sections(dat, len(dat))
                self.assertIsNotNone(grid_timing_digest(dat, sections))

    def test_a_beat_before_the_audio_start_is_kept_but_never_nudged(self):
        for shift in (-166, -101):
            dat, ext = self.files(shift)
            with self.subTest(shift=shift), self.assertRaisesRegex(ValueError, 'native timestamp range'):
                plan_grid_nudge({'DAT': dat, 'EXT': ext}, 1, track_id='22')
        dat, ext = self.files(-100)
        changed, _ = plan_grid_nudge({'DAT': dat, 'EXT': ext}, 1, track_id='22')
        self.assertEqual(next(xml_grid_beats(changed['DAT']))[2], 1)

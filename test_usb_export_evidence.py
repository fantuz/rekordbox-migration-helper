from contextlib import contextmanager
from hashlib import sha256
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from test_asset_formats import anlz_bytes, extended_cue_file
from test_prolink_integrity import example
import usb_export_evidence as evidence


class CompatibilityTests(unittest.TestCase):
    def test_exact_format_models_and_inspection_states_are_independent(self):
        for fmt, inspected, classic_status, one_status in (
            ('both', True, 'inspected', 'present_unchecked'),
            ('both', False, 'inspection_failed', 'present_unchecked'),
            ('classic', False, 'inspection_failed', 'absent'),
            ('classic', True, 'inspected', 'absent'),
            ('one_library', False, 'absent', 'present_unchecked'),
            ('none', False, 'absent', 'absent'),
        ):
            with self.subTest(fmt=fmt, inspected=inspected):
                report = evidence.deck_compatibility(example(kind=fmt, classic=inspected))
                self.assertFalse(report['hardware_playback_verified'])
                self.assertEqual(report['source'], evidence.COMPATIBILITY_SOURCE)
                self.assertEqual((report['classic']['status'], report['one_library']['status']),
                                 (classic_status, one_status))
                self.assertIn('CDJ-3000', report['classic']['models'])
                self.assertIn('CDJ-3000X', report['one_library']['models'])
                self.assertIn('CDJ-1500X', report['one_library']['models'])
                self.assertFalse(set(report['classic']['models']) & set(report['one_library']['models']))
                self.assertNotIn('PRIME 4+', report['one_library']['models'])

    def test_windows_handle_path_must_match_the_exact_local_file(self):
        expect = r'D:\USB\PIONEER\USBANLZ\P001\ANLZ0000.DAT'
        self.assertTrue(evidence._windows_final_matches(expect, '\\\\?\\' + expect.lower()))
        for target in (r'\\?\UNC\server\Share\ANLZ0000.DAT',
                       r'\\?\C:\Outside\ANLZ0000.DAT',
                       r'\\?\D:\Other\ANLZ0000.DAT', expect):
            with self.subTest(target=target):
                self.assertFalse(evidence._windows_final_matches(expect, target))

    def test_one_library_read_is_independent_of_classic_and_file_warnings(self):
        for kind, inspected, code, expected in (
            ('both', False, 'one_library_detected', 'present_unchecked'),
            ('both', False, 'one_library_unreadable', 'inspection_failed'),
            ('classic', False, 'one_library_not_accessible', 'inspection_failed'),
            ('both', True, 'one_library_track_missing', 'inspected'),
            ('one_library', True, 'one_library_empty', 'inspected'),
        ):
            with self.subTest(kind=kind, code=code):
                report = example(kind=kind, classic=kind != 'one_library')
                report.update(one_library_inspected=inspected, one_library_tracks=0, one_library_playlists=0)
                report['findings'][0]['code'] = code
                compatibility = evidence.deck_compatibility(report)
                self.assertEqual(compatibility['one_library']['status'], expected)
                self.assertEqual(compatibility['classic']['status'], 'absent' if kind == 'one_library' else 'inspected')
                self.assertFalse(compatibility['hardware_playback_verified'])

    def test_audio_findings_remain_classic_and_do_not_claim_decoding(self):
        report = example()
        self.assertEqual(evidence.classic_audio(report)['status'], 'no_problems_reported')
        self.assertFalse(evidence.classic_audio(report)['audio_decoded'])
        report['counts']['omitted_findings'] = 3
        self.assertEqual(evidence.classic_audio(report)['status'], 'inconclusive')
        report['findings'] = [{'code': 'audio_missing', 'track_id': 3},
                              {'code': 'audio_unreadable', 'track_id': 3},
                              {'code': 'audio_empty', 'track_id': 42}]
        result = evidence.classic_audio(report)
        self.assertTrue(result['findings_truncated'])
        self.assertEqual((result['status'], result['reported_tracks_with_problems']), ('problems_found', 2))
        self.assertEqual(evidence.classic_audio(example(kind='one_library', classic=False))['status'], 'not_checked')
        report.update(tracks=0, findings=[])
        report['counts']['omitted_findings'] = 0
        self.assertEqual(evidence.classic_audio(report)['status'], 'no_tracks')


class CueEvidenceTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / 'USB café 日本'
        self.root.mkdir()

    def file(self, name, data):
        path = self.root / 'PIONEER' / 'USBANLZ' / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def check(self, requested=True):
        return evidence.cue_sidecars(self.root, requested=requested)

    def test_populated_empty_and_invalid_cue_sidecars_are_distinct_and_read_only(self):
        assets = self.root / 'PIONEER' / 'rekordbox'
        assets.mkdir(parents=True)
        classic, one = assets / 'export.pdb', assets / 'exportLibrary.db'
        classic.write_bytes(b'unmodified classic fixture')
        one.write_bytes(b'unmodified opaque OneLibrary fixture')
        comment = 'Café 日本\0'.encode('utf-16-be')
        cue = self.file('P001/日本/ANLZ0000.EXT', extended_cue_file(comment))
        empty = self.file('P002/ANLZ0000.DAT', anlz_bytes())
        bad = self.file('P003/ANLZ0000.DAT', b'PMAI malformed')
        ignored = self.file('P004/ANLZ0000.3EX', b'unrelated embedding data')
        files = classic, one, cue, empty, bad, ignored
        before = {p: sha256(p.read_bytes()).digest() for p in files}
        result = self.check()
        self.assertEqual(result, self.check())
        self.assertEqual(result['scope'], 'unlinked_usb_analysis_files')
        self.assertEqual(result['status'], 'entries_found')
        self.assertEqual(result['files_with_verified_entries'], 1)
        self.assertEqual(result['files_without_recognized_entries'], 1)
        self.assertEqual(result['files_invalid_or_unreadable'], 1)
        self.assertEqual(result['files_not_checked'], 0)
        self.assertEqual({p: sha256(p.read_bytes()).digest() for p in files}, before)
        self.assertEqual(self.check(False)['status'], 'not_checked')

    def test_beat_grid_tables_are_checked_against_their_dat(self):
        from test_asset_formats import anlz_file, pqtz_section
        from test_native_grid import CLEARED, MIRROR, RECORDS, media

        dat = anlz_file(media(), pqtz_section(RECORDS, shift=5))
        stale = anlz_file(media(), pqtz_section([(b, t, ms + 1) for b, t, ms in RECORDS]))
        for folder, (first, second) in {'P010': (dat, MIRROR), 'P011': (dat, CLEARED), 'P012': (stale, MIRROR),
                                        'P013': (dat, None)}.items():
            self.file(folder + '/ANLZ0000.DAT', first)
            if second:
                self.file(folder + '/ANLZ0000.EXT', anlz_file(media(), second))
        result = self.check()
        self.assertEqual((result['grid_tables_matching'], result['grid_tables_cleared'], result['grid_tables_mismatched']),
                         (1, 1, 1))
        self.assertEqual(self.check(False)['grid_tables_matching'], 0)

    def test_missing_direntry_file_identity_is_refreshed_before_read(self):
        cue = self.file('P001/ANLZ0000.EXT', extended_cue_file(b''))
        entries = evidence._entries

        @contextmanager
        def windows_style_enumeration(path, device):
            with entries(path, device) as items:
                yield (
                    SimpleNamespace(name=entry.name, stat=Mock(return_value=SimpleNamespace(
                        st_mode=cue.stat().st_mode, st_ino=0, st_dev=0,
                    ))) if entry.name == cue.name else entry
                    for entry in items
                )

        with patch.object(evidence, '_entries', windows_style_enumeration):
            # Windows scandir does not expose file identity. The fresh lstat
            # still provides the device and inode used by the read guard.
            result = self.check()
            self.assertEqual(result['status'], 'entries_found')
            self.assertEqual(result['files_with_verified_entries'], 1)

    def test_read_limits_do_not_turn_an_unknown_into_no_cues(self):
        self.assertEqual(self.check()['status'], 'no_sidecars_found')
        vanished = evidence.cue_sidecars(self.root / 'disconnected', requested=True)
        self.assertEqual(vanished['status'], 'unknown')
        self.file('P001/ANLZ0000.DAT', anlz_bytes())
        self.assertEqual(self.check()['status'], 'no_entries_found')
        for limit, value in (('MAX_READ', 1), ('MAX_ENTRIES', 0), ('MAX_DEPTH', 0), ('MAX_SECONDS', 0),
                             ('PROBE_LIMIT', 1)):
            with self.subTest(limit=limit), patch.object(evidence, limit, value):
                result = self.check()
                self.assertEqual(result['status'], 'unknown')
                self.assertTrue(result['scan_limited'])
        with patch.object(evidence, '_read_file', side_effect=OSError('volume removed')):
            result = self.check()
            self.assertEqual(result['status'], 'unknown')
            self.assertEqual(result['files_invalid_or_unreadable'], 1)

    def test_analysis_links_do_not_supply_evidence(self):
        external = self.root.parent / 'contents'
        external.mkdir()
        (external / 'ANLZ0000.DAT').write_bytes(extended_cue_file(b''))
        parent = self.root / 'PIONEER'
        parent.mkdir()
        try:
            (parent / 'USBANLZ').symlink_to(external, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest('No symlink permissions')
        result = self.check()
        self.assertEqual(result['status'], 'unknown')
        self.assertEqual(result['files_with_verified_entries'], 0)
        (parent / 'USBANLZ').unlink()
        (parent / 'USBANLZ').mkdir()
        (parent / 'USBANLZ' / 'subdir').symlink_to(external, target_is_directory=True)
        (parent / 'USBANLZ' / 'ANLZ0000.DAT').symlink_to(external / 'ANLZ0000.DAT')
        result = self.check()
        self.assertEqual(result['status'], 'unknown')
        self.assertEqual(result['files_with_verified_entries'], 0)
        self.assertEqual(result['files_not_checked'], 1)

    @unittest.skipUnless(hasattr(os, 'mkfifo'), 'POSIX named pipe')
    def test_a_fifo_is_not_opened(self):
        folder = self.root / 'PIONEER' / 'USBANLZ'
        folder.mkdir(parents=True)
        os.mkfifo(folder / 'ANLZ0000.DAT')
        with patch.object(evidence, '_read_file', side_effect=AssertionError('opened a pipe')):
            result = self.check()
        self.assertEqual(result['status'], 'unknown')
        self.assertEqual(result['files_invalid_or_unreadable'], 1)

"""Confidence tiers use only synthetic saved-record metadata."""
import unittest

from duplicate_confidence import CONFIDENCE_TIERS, confidence_tier
from duplicate_evidence import recorded_comparisons


def tier(*tracks):
    return confidence_tier(tracks, recorded_comparisons(tracks))


class DuplicateConfidenceTests(unittest.TestCase):
    def test_literal_absolute_current_path_is_strongest_without_saved_size(self):
        path = {'current_path': '/Volumes/My drive/Music/Track A.wav'}
        self.assertEqual(tier(path, path), 'same_path')
        self.assertEqual(CONFIDENCE_TIERS, (
            'same_path', 'normalized_path_size', 'metadata_duration', 'limited', 'conflicting',
        ))

    def test_non_file_values_and_alternate_paths_do_not_promote_current_path(self):
        for raw in (None, '', 'Track A.wav', 'Music/Track A.wav', '/', 'D:\\',
                    '/Volumes/Disc/', 'https://host/Music/Track A.wav', '/Music/../Track A.wav'):
            with self.subTest(raw=raw):
                track = {'current_path': raw, 'size': 300, 'original_path': '/Music/Track A.wav'}
                self.assertEqual(tier(track, track), 'limited')
        self.assertEqual(tier({'current_path': '/Music/Track A.wav', 'size': 300}), 'limited')

    def test_equivalent_windows_and_unc_references_require_complete_sizes(self):
        windows = {'current_path': r'D:\Music\Track A.wav', 'size': '300'}
        file_url = {'current_path': 'file:///d:/MUSIC/Track%20A.wav', 'size_bytes': 300}
        self.assertEqual(tier(windows, file_url), 'normalized_path_size')
        for missing in (None, False, 0, -5):
            with self.subTest(missing=missing):
                self.assertEqual(tier(windows, {**file_url, 'size': missing}), 'limited')

        unc = {'current_path': r'\\Server\Share\Track A.wav', 'size': 300}
        unc_url = {'current_path': 'file://server/share/track%20a.wav', 'size': 300}
        self.assertEqual(tier(unc, unc_url), 'normalized_path_size')

    def test_posix_case_and_relative_tails_cannot_assert_same_location(self):
        first = {'current_path': '/Volumes/Drive1/Artist/Track A.wav', 'size': 300}
        uppercase = {**first, 'current_path': '/Volumes/Drive1/ARTIST/Track A.wav'}
        different_root = {**first, 'current_path': '/Volumes/Drive2/Artist/Track A.wav'}
        self.assertEqual(tier(first, uppercase), 'limited')
        self.assertEqual(tier(first, different_root), 'limited')

    def test_metadata_needs_complete_positive_durations_and_both_labels(self):
        first = {'artist': '  Artist  B  ', 'title': 'Ｔrack  A', 'duration': '298'}
        second = {'artist': 'ARTIST B', 'title': 'track A', 'duration_seconds': 300}
        self.assertEqual(tier(first, second), 'metadata_duration')
        self.assertEqual(tier(first, second, {**second, 'duration': None}), 'limited')
        self.assertEqual(tier(first, {**second, 'duration': 0}), 'limited')
        self.assertEqual(tier(first, {**second, 'artist': '  '}), 'limited')
        self.assertEqual(tier(first, {**second, 'title': 'Track A (Another Mix)'}), 'limited')
        self.assertEqual(tier({**first, 'artist': 'UNKNOWN ARTIST'},
                              {**second, 'artist': 'unknown artist'}), 'limited')
        self.assertEqual(tier({**first, 'title': 'Unknown Title'},
                              {**second, 'title': 'unknown title'}), 'limited')

    def test_known_conflicts_override_agreement_even_with_unknown_members(self):
        first = {'current_path': '/Music/Track A.wav', 'size': 300, 'duration': 298,
                 'artist': 'Artist', 'title': 'Track A', 'isrc': 'GB-A1B-12-00001'}
        missing_evidence = {'current_path': first['current_path']}
        for disagreement in ({'size': 301}, {'duration': 300.001}, {'isrc': 'GBA1B1200002'}):
            with self.subTest(disagreement=disagreement):
                self.assertEqual(tier(first, {**first, **disagreement}, missing_evidence), 'conflicting')
        self.assertEqual(tier(first, {**first, 'isrc': 'gba1b1200001'}), 'same_path')


if __name__ == '__main__':
    unittest.main()

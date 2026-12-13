"""Same audio confirmed from saved overview waveforms within a tolerance (#268)."""

from collections import defaultdict
from pathlib import Path
import random
from tempfile import TemporaryDirectory
import unittest

from engine import Catalog
from test_asset_formats import anlz_file, pqtz_section
from test_sampler_links import analysis, build_backup, default_heights, run_import, waveform
from waveform_evidence import MAX_MEAN_DIFFERENCE, mean_difference, preview_heights, tolerant_match


def noisy(heights, amount=1, every=2, seed=3):
    """The same recording analysed again: small changes in some columns."""
    rng = random.Random(seed)
    return [max(0, min(31, h + rng.choice((-amount, amount)))) if n % every == 0 else h for n, h in enumerate(heights)]


def unrelated(seed=11):
    rng = random.Random(seed)
    return [rng.randint(0, 31) for _ in range(400)]


def track(identity, **values):
    return {
        'id': identity,
        'track_id': identity,
        'duration_seconds': 300,
        'native_bpm': 128.0,
        'file_type': 1,
        'sampler_slots': 0,
        **values,
    }


class PreviewHeightTests(unittest.TestCase):
    def test_heights_are_the_lower_five_bits_of_the_400_columns(self):
        raw = [0xE0 | h for h in default_heights()]
        self.assertEqual(preview_heights(analysis(raw)), bytes(default_heights()))

    def test_flat_missing_or_resized_previews_give_no_heights(self):
        self.assertIsNone(preview_heights(analysis([5] * 400)))
        self.assertIsNone(preview_heights(anlz_file(pqtz_section())))
        self.assertIsNone(preview_heights(anlz_file(waveform(default_heights()[:399]))))
        self.assertIsNone(preview_heights(b'not an analysis file'))


class MeanDifferenceTests(unittest.TestCase):
    def test_identical_previews_differ_by_nothing_and_a_raised_preview_by_its_step(self):
        heights = bytes(default_heights())
        self.assertEqual(mean_difference(heights, heights), 0.0)
        self.assertEqual(mean_difference(heights, bytes(h + 1 for h in heights)), 1.0)

    def test_a_short_lead_in_is_allowed_for_up_to_three_columns(self):
        heights = default_heights()
        later = heights[2:] + heights[-2:]
        self.assertLess(mean_difference(bytes(heights), bytes(later)), 0.1)
        far = heights[6:] + heights[-6:]
        self.assertGreater(mean_difference(bytes(heights), bytes(far)), 1.0)

    def test_previews_of_different_sizes_are_not_compared(self):
        self.assertIsNone(mean_difference(bytes(400), bytes(399)))
        self.assertIsNone(mean_difference(None, bytes(400)))


class TolerantMatchTests(unittest.TestCase):
    def setUp(self):
        self.a = bytes(default_heights())
        self.b = bytes(noisy(default_heights()))

    def test_a_reanalysed_copy_matches_within_the_tolerance(self):
        difference = tolerant_match(track('a'), track('b', duration_seconds=301, native_bpm=128.05), self.a, self.b)
        self.assertIsNotNone(difference)
        self.assertLessEqual(difference, MAX_MEAN_DIFFERENCE)

    def test_half_or_double_tempo_still_matches(self):
        self.assertIsNotNone(tolerant_match(track('a'), track('b', native_bpm=64.0), self.a, self.b))
        self.assertIsNotNone(tolerant_match(track('a', native_bpm=None), track('b'), self.a, self.b))

    def test_short_clips_lengths_tempo_captures_and_sampler_entries_never_match(self):
        for first, second in (
            (track('a', duration_seconds=4), track('b', duration_seconds=4)),
            (track('a'), track('b', duration_seconds=303)),
            (track('a', duration_seconds=None), track('b')),
            (track('a'), track('b', native_bpm=124.0)),
            (track('a', file_type=64), track('b')),
            (track('a'), track('b', sampler_slots=1)),
        ):
            with self.subTest(first=first, second=second):
                self.assertIsNone(tolerant_match(first, second, self.a, self.b))

    def test_unrelated_waveforms_do_not_match(self):
        self.assertIsNone(tolerant_match(track('a'), track('b'), self.a, bytes(unrelated())))


class WorkspaceWaveformTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def catalog(self, tracks):
        backup, xml = build_backup(self.root, tracks)
        return run_import(self, backup, xml, self.root / 'saved')

    def song(self, identity, **values):
        return {'id': identity, 'title': 'Invented Song', 'artist': 'Fixture', 'size': 9000, 'length': 300, **values}

    def test_a_retagged_copy_becomes_a_candidate_with_waveform_evidence(self):
        catalog = self.catalog(
            [self.song('a'), self.song('b', size=9100, length=301, heights=noisy(default_heights()))]
        )
        self.assertEqual(sorted(catalog.pairs), ['a~b'])
        evidence = catalog.descriptions['a~b']['evidence']
        self.assertEqual((evidence['waveform_close'], evidence['preview_agrees']), (True, False))

    def test_exact_matches_keep_their_evidence_and_are_not_doubled(self):
        catalog = self.catalog([self.song('a'), self.song('b')])
        self.assertEqual(sorted(catalog.pairs), ['a~b'])
        evidence = catalog.descriptions['a~b']['evidence']
        self.assertEqual((evidence['preview_agrees'], evidence['waveform_close']), (True, False))

    def test_unrelated_or_short_or_untitled_tracks_are_not_paired(self):
        catalog = self.catalog(
            [
                self.song('a'),
                self.song('b', size=9100, heights=unrelated()),
                self.song('c', title='Clip', length=4),
                self.song('d', title='Clip', size=9100, length=4, heights=noisy(default_heights())),
                self.song('e', artist=''),
                self.song('f', artist='', size=9100, heights=noisy(default_heights())),
            ]
        )
        self.assertEqual(catalog.pairs, {})

    def test_catalogs_saved_before_waveform_evidence_still_describe_pairs(self):
        c = Catalog.__new__(Catalog)
        c.policy = 'newest'
        c.source_cue_conflicts = defaultdict(list)
        c.cues = {'a': [], 'b': []}
        base = {
            'rating': 0,
            'october_xml': 1,
            'date_added': None,
            'last_played': None,
            'play_count': 0,
            'title': 'T',
            'artist': 'A',
            'current_path': None,
            'original_path': None,
            'xml_location': None,
            'preview_sha256': None,
            'grid_sha256': None,
        }
        c.tracks = {'a': dict(base), 'b': dict(base)}
        self.assertFalse(c.describe({'id': 'a~b', 'a': 'a', 'b': 'b'})['evidence']['waveform_close'])


if __name__ == '__main__':
    unittest.main()

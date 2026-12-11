"""The memory budget, the scan-resistant path cache and the byte-bounded library cache (#187, #188)."""
import os
import unittest
from unittest.mock import patch

import resource_policy as policy
import shared_library
from path_cache import PathCache

GIB = policy.GIB


class BudgetTests(unittest.TestCase):
    def setUp(self):
        policy.choose(None)
        self.addCleanup(policy.choose, None)

    def test_default_is_a_quarter_of_memory_between_one_and_two_gib(self):
        self.assertEqual(policy.default_budget(2 * GIB), 1 * GIB)
        self.assertEqual(policy.default_budget(6 * GIB), int(1.5 * GIB))
        self.assertEqual(policy.default_budget(64 * GIB), 2 * GIB)
        self.assertEqual(policy.default_budget(None) if policy.PHYSICAL is None else 2 * GIB, 2 * GIB)

    def test_ceiling_is_half_of_memory_and_at_most_sixteen_gib(self):
        self.assertEqual(policy.ceiling(8 * GIB), 4 * GIB)
        self.assertEqual(policy.ceiling(256 * GIB), 16 * GIB)

    def test_chosen_budget_is_limited_by_the_ceiling(self):
        with patch.object(policy, 'PHYSICAL', 8 * GIB):
            policy.choose(16)
            self.assertEqual(policy.budget(), 4 * GIB)
            policy.choose(1)
            self.assertEqual(policy.budget(), 1 * GIB)
        with patch.object(policy, 'PHYSICAL', 64 * GIB):
            policy.choose(16)
            self.assertEqual(policy.budget(), 16 * GIB)

    def test_invalid_choices_are_refused(self):
        for value in (0, 17, True, 1.5, '4'):
            with self.assertRaises(ValueError):
                policy.choose(value)

    def test_environment_setting_applies_until_a_choice_is_made(self):
        with patch.object(policy, 'PHYSICAL', 64 * GIB), patch.dict(os.environ, {policy.ENVIRONMENT: '6'}):
            self.assertEqual(policy.budget(), 6 * GIB)
            policy.choose(3)
            self.assertEqual(policy.budget(), 3 * GIB)
        policy.choose(None)
        with patch.object(policy, 'PHYSICAL', 64 * GIB), patch.dict(os.environ, {policy.ENVIRONMENT: 'lots'}):
            self.assertEqual(policy.budget(), 2 * GIB)

    def test_path_entries_follow_the_budget_and_never_drop_below_the_old_limit(self):
        with patch.object(policy, 'PHYSICAL', 64 * GIB):
            policy.choose(1)
            small = policy.path_entries()
            self.assertGreaterEqual(small, policy.MINIMUM_PATH_ENTRIES)
            policy.choose(16)
            self.assertGreater(policy.path_entries(), 8 * small)


class PathCacheTests(unittest.TestCase):
    def test_a_second_pass_over_a_larger_library_still_hits(self):
        # A least-recently-used cache of 100,000 entries has no hit in a second pass over 150,000 values.
        cache = PathCache(lambda value: value.upper(), 100_000)
        values = ['/music/%d.mp3' % index for index in range(150_000)]
        for value in values:
            cache(value)
        cache.hits = cache.misses = 0
        for value in values:
            self.assertEqual(cache(value), value.upper())
        info = cache.info()
        self.assertGreater(info['hit_rate'], .6)
        self.assertEqual(info['entries'], 100_000)

    def test_a_library_that_fits_is_served_entirely_from_the_cache(self):
        calls = []
        cache = PathCache(lambda value: calls.append(value) or value, 1000)
        for _ in range(3):
            for index in range(500):
                cache(str(index))
        self.assertEqual(len(calls), 500)
        self.assertEqual(cache.cache_info().currsize, 500)

    def test_clear_resets_counts(self):
        cache = PathCache(str, 10)
        cache('a')
        cache.cache_clear()
        self.assertEqual(cache.cache_info(), (0, 0, 10, 0))


class LibraryBudgetTests(unittest.TestCase):
    def library(self, count):
        return {'tracks': [{'id': str(i)} for i in range(count)]}

    def test_oldest_library_is_freed_when_the_budget_is_exceeded(self):
        gib = GIB
        cache = shared_library.Recent(5, budget=lambda: gib, size=lambda value: len(value['tracks']) * (gib // 4))
        for name in 'abc':
            cache.fetch(name, 1, lambda: self.library(1))
        self.assertEqual(cache.kept_bytes(), 3 * (gib // 4))
        cache.fetch('d', 1, lambda: self.library(2))
        loads = []
        cache.fetch('a', 1, lambda: loads.append('a') or self.library(1))
        self.assertEqual(loads, ['a'])
        self.assertLessEqual(cache.kept_bytes(), gib + gib // 4)

    def test_the_value_in_use_stays_even_when_it_alone_exceeds_the_budget(self):
        cache = shared_library.Recent(2, budget=lambda: 10, size=lambda value: 1000)
        self.assertEqual(cache.fetch('big', 1, lambda: 'value'), 'value')
        loads = []
        cache.fetch('big', 1, lambda: loads.append(1) or 'again')
        self.assertEqual(loads, [])

    def test_estimate_counts_tracks_and_marks(self):
        bare = shared_library.estimate_bytes(self.library(1000))
        marked = shared_library.estimate_bytes({'tracks': [{'cues': [1, 2, 3]} for _ in range(1000)]})
        self.assertEqual(bare, 1000 * policy.BYTES_PER_TRACK)
        self.assertEqual(marked, bare + 3000 * policy.BYTES_PER_MARK)

    def test_estimate_tolerates_counts_and_missing_values_in_place_of_lists(self):
        odd = {'tracks': [{'cues': 3, 'tempo_markers': None}, {'cues': '2'}, 'not a track', {}]}
        self.assertEqual(shared_library.estimate_bytes(odd), 4 * policy.BYTES_PER_TRACK)
        self.assertEqual(shared_library.estimate_bytes(None), 0)
        self.assertEqual(shared_library.estimate_bytes({'tracks': []}), 0)


class ResourceRouteTests(unittest.TestCase):
    def test_route_reports_and_saves_the_budget(self):
        import app as application
        from test_support import workspace_client
        client = workspace_client(application)
        self.addCleanup(policy.choose, None)
        info = client.get('/api/resources').json
        self.assertIn('budget_bytes', info)
        self.assertIn('parsed', info['path_cache'])
        headers = {'X-Workbench-Token': application.TOKEN}
        self.assertEqual(client.post('/api/resources', json={'memory_gib': 99}, headers=headers).status_code, 400)
        self.assertEqual(client.post('/api/resources', json={'memory_gib': 1}, headers=headers).json['budget_bytes'], GIB)
        self.assertEqual(client.post('/api/resources', json={'memory_gib': None}, headers=headers).status_code, 200)


if __name__ == '__main__':
    unittest.main()

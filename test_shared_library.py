"""A decoded library is shared read-only between requests; a private copy stays mutable."""

from copy import copy, deepcopy
import gc
import json
import pickle
from threading import Barrier, Event, Thread, current_thread
from time import sleep
import unittest
from unittest.mock import patch

import shared_library
from shared_library import FrozenDict, FrozenList, Recent


def document():
    return {
        'scope_key': 'scope',
        'capabilities': {'cue_positions': True},
        'tracks': [
            {
                'id': 'one',
                'title': 'First',
                'rating': 2,
                'playlists': ['Warm-up'],
                'cues': [{'in_ms': 10, 'label': 'Drop'}],
            },
            {'id': 'two', 'title': 'Second', 'rating': None, 'playlists': [], 'cues': []},
        ],
        'grid': [[1, 2], [3, [4, {'deep': []}]]],
    }


def frozen():
    return shared_library.loads(json.dumps(document()))


DICT_CHANGES = {
    'item assignment': lambda value: value.__setitem__('title', 'Changed'),
    'item removal': lambda value: value.__delitem__('title'),
    'update': lambda value: value.update(title='Changed'),
    'in-place union': lambda value: value.__ior__({'title': 'Changed'}),
    'setdefault': lambda value: value.setdefault('new', []),
    'pop': lambda value: value.pop('title'),
    'popitem': lambda value: value.popitem(),
    'clear': lambda value: value.clear(),
}
LIST_CHANGES = {
    'item assignment': lambda value: value.__setitem__(0, 'Changed'),
    'slice assignment': lambda value: value.__setitem__(slice(0, 1), []),
    'item removal': lambda value: value.__delitem__(0),
    'append': lambda value: value.append('new'),
    'extend': lambda value: value.extend(['new']),
    'in-place addition': lambda value: value.__iadd__(['new']),
    'in-place repetition': lambda value: value.__imul__(2),
    'insert': lambda value: value.insert(0, 'new'),
    'pop': lambda value: value.pop(),
    'remove': lambda value: value.remove('Warm-up'),
    'sort': lambda value: value.sort(),
    'reverse': lambda value: value.reverse(),
    'clear': lambda value: value.clear(),
}


def containers(value):
    """Every dict and list reachable from ``value``, including itself."""
    if isinstance(value, dict):
        yield value
        for item in value.values():
            yield from containers(item)
    elif isinstance(value, list):
        yield value
        for item in value:
            yield from containers(item)


class FrozenContainerTests(unittest.TestCase):
    def assert_frozen(self, value):
        for part in containers(value):
            self.assertIn(type(part), (FrozenDict, FrozenList), part)

    def test_every_change_to_a_frozen_dict_is_refused_with_a_clear_message(self):
        for name, change in DICT_CHANGES.items():
            with self.subTest(name):
                value = frozen()['tracks'][0]
                with self.assertRaises(TypeError) as refused:
                    change(value)
                self.assertIn('read-only', str(refused.exception))
                self.assertIn('private copy', str(refused.exception))
                self.assertEqual(value, document()['tracks'][0])

    def test_every_change_to_a_frozen_list_is_refused_with_a_clear_message(self):
        for name, change in LIST_CHANGES.items():
            with self.subTest(name):
                value = frozen()['tracks'][0]['playlists']
                with self.assertRaises(TypeError) as refused:
                    change(value)
                self.assertIn('read-only', str(refused.exception))
                self.assertEqual(value, ['Warm-up'])

    def test_a_document_is_decoded_straight_into_frozen_containers(self):
        text = json.dumps(document())
        decoded = shared_library.loads(text)
        self.assert_frozen(decoded)
        self.assertEqual(decoded, json.loads(text))
        self.assertEqual(sum(1 for _ in containers(decoded)), sum(1 for _ in containers(document())))
        nested = shared_library.loads('[[1, [2]], {"a": [3, {"b": [[4]]}]}]')
        self.assert_frozen(nested)
        self.assertEqual(nested, [[1, [2]], {'a': [3, {'b': [[4]]}]}])
        for scalar in ('"text"', '3', 'null', 'true'):
            self.assertEqual(shared_library.loads(scalar), json.loads(scalar))

    def test_decoding_pauses_the_cycle_collector_and_leaves_it_as_it_was(self):
        seen = []

        def watching(value):
            seen.append(gc.isenabled())
            return value

        self.addCleanup(gc.enable)
        with patch.object(shared_library, '_object', watching):
            shared_library.loads('{"a": {"b": 1}}')
            self.assertTrue(gc.isenabled())
            with self.assertRaises(ValueError):
                shared_library.loads('{"a": {"b": 1}, broken')
            self.assertTrue(gc.isenabled())
            gc.disable()
            shared_library.loads('{"a": 1}')
            self.assertFalse(gc.isenabled())
        self.assertEqual(seen, [False, False, False, False])

    def test_two_overlapping_decodes_leave_the_collector_as_it_was(self):
        # Reader Y reads the collector's state while reader X decodes, and X finishes before Y pauses it.
        x_inside, y_arrived, x_done = Event(), Event(), Event()

        class Collector:
            """The collector as the module sees it, holding Y between its question and its pause."""

            def isenabled(self):
                answer = gc.isenabled()
                if current_thread().name == 'Y':
                    y_arrived.set()
                    x_done.wait(5)
                return answer

            disable = staticmethod(gc.disable)
            enable = staticmethod(gc.enable)

        def held(value):
            if current_thread().name == 'X':
                x_inside.set()
                y_arrived.wait(5)
            else:
                y_arrived.set()
            return FrozenDict(value)

        def x():
            shared_library.loads('{"a": 1}')
            x_done.set()

        def y():
            x_inside.wait(5)
            shared_library.loads('{"b": 1}')

        self.addCleanup(gc.enable)
        self.assertTrue(gc.isenabled())
        with patch.object(shared_library, 'gc', Collector()), patch.object(shared_library, '_object', held):
            threads = [Thread(target=x, name='X'), Thread(target=y, name='Y')]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(10)
        self.assertTrue(gc.isenabled())

    def test_overlapping_pauses_restore_the_collector_when_the_last_one_ends(self):
        first_inside, second_inside, first_left, finish = Event(), Event(), Event(), Event()
        seen = {}

        def first():
            with shared_library.collector_paused():
                first_inside.set()
                second_inside.wait(5)
            seen['after the first left'] = gc.isenabled()
            first_left.set()

        def second():
            first_inside.wait(5)
            with shared_library.collector_paused():
                second_inside.set()
                first_left.wait(5)
                seen['while the second stays'] = gc.isenabled()
                finish.wait(5)

        self.addCleanup(gc.enable)
        threads = [Thread(target=first), Thread(target=second)]
        for thread in threads:
            thread.start()
        first_left.wait(5)
        finish.set()
        for thread in threads:
            thread.join(10)
        self.assertEqual(seen, {'after the first left': False, 'while the second stays': False})
        self.assertTrue(gc.isenabled())

    def test_a_pause_ends_when_its_work_fails_and_keeps_a_collector_that_was_off(self):
        self.addCleanup(gc.enable)
        with self.assertRaises(ValueError):
            with shared_library.collector_paused():
                self.assertFalse(gc.isenabled())
                with shared_library.collector_paused():
                    self.assertFalse(gc.isenabled())
                self.assertFalse(gc.isenabled())
                raise ValueError('Choose a reference filter or grouping')
        self.assertTrue(gc.isenabled())
        gc.disable()
        with shared_library.collector_paused():
            self.assertFalse(gc.isenabled())
        self.assertFalse(gc.isenabled())

    def test_a_pickled_frozen_container_is_restored_as_a_private_one(self):
        shared = frozen()
        private = pickle.loads(pickle.dumps(shared))
        self.assertEqual(private, document())
        self.assertTrue(all(type(part) in (dict, list) for part in containers(private)))
        private['tracks'][0]['playlists'].append('Private')
        self.assertEqual(shared, document())

    def test_reading_encoding_and_ordinary_copies_work_as_for_plain_containers(self):
        shared = frozen()
        tracks = shared['tracks']
        self.assertIsInstance(shared, dict)
        self.assertIsInstance(tracks, list)
        self.assertEqual(json.loads(json.dumps(shared)), document())
        self.assertEqual(
            [track['id'] for track in sorted(tracks, key=lambda track: track['title'], reverse=True)], ['two', 'one']
        )
        self.assertEqual(tracks[0].get('missing', 'default'), 'default')
        self.assertEqual(len(tracks), 2)
        self.assertIn('rating', tracks[0])
        for private in (dict(tracks[0]), {**tracks[0]}, tracks[0].copy(), copy(tracks[0]), tracks[0] | {}):
            self.assertIs(type(private), dict)
            private['title'] = 'Private'
        for private in (
            list(tracks),
            tracks[:],
            tracks.copy(),
            copy(tracks),
            tracks + [],
            tracks * 1,
            sorted(tracks, key=str),
        ):
            self.assertIs(type(private), list)
            private.append('private')
        self.assertEqual(shared, document())

    def test_a_deep_copy_is_private_and_mutable_throughout(self):
        shared = frozen()
        private = deepcopy(shared)
        self.assertEqual(private, document())
        self.assertTrue(all(type(part) in (dict, list) for part in containers(private)))
        private['tracks'][0]['cues'][0]['label'] = 'Changed'
        private['tracks'].append({})
        self.assertEqual(shared, document())


class RecentTests(unittest.TestCase):
    def setUp(self):
        self.cache = Recent(2)
        self.loads = []

    def load(self, name):
        def read():
            self.loads.append(name)
            return {'name': name, 'load': len(self.loads)}

        return read

    def test_a_value_is_loaded_once_while_its_mark_is_unchanged(self):
        first = self.cache.fetch('a', 1, self.load('a'))
        self.assertIs(self.cache.fetch('a', 1, self.load('a')), first)
        self.assertEqual(self.loads, ['a'])

    def test_a_derived_view_reuses_its_value_and_leaves_with_its_entry(self):
        builds = []

        def view(value):
            builds.append(value['load'])
            return {'row': value}

        derive = ('fixture-index', view)
        first = self.cache.fetch('a', 1, self.load('a'), derive=derive)
        self.assertIs(first['row'], self.cache.fetch('a', 1, self.load('a')))
        self.assertIs(first, self.cache.fetch('a', 1, self.load('a'), derive=derive))
        changed = self.cache.fetch('a', 2, self.load('a'), derive=derive)
        self.assertIsNot(first, changed)
        for name in ('b', 'c'):
            self.cache.fetch(name, 1, self.load(name))
        self.assertIsNot(changed, self.cache.fetch('a', 2, self.load('a'), derive=derive))
        self.assertEqual(builds, [1, 2, 5])

    def test_a_changed_mark_replaces_the_value(self):
        first = self.cache.fetch('a', 1, self.load('a'))
        second = self.cache.fetch('a', 2, self.load('a'))
        self.assertIsNot(second, first)
        self.assertIs(self.cache.fetch('a', 2, self.load('a')), second)
        # The earlier value is gone: asking for its mark loads again.
        self.cache.fetch('a', 1, self.load('a'))
        self.assertEqual(self.loads, ['a', 'a', 'a'])

    def test_only_the_most_recently_used_values_stay(self):
        for name in ('a', 'b'):
            self.cache.fetch(name, 1, self.load(name))
        self.cache.fetch('a', 1, self.load('a'))
        self.cache.fetch('c', 1, self.load('c'))
        self.assertEqual(self.loads, ['a', 'b', 'c'])
        self.cache.fetch('a', 1, self.load('a'))
        self.assertEqual(self.loads, ['a', 'b', 'c'])
        self.cache.fetch('b', 1, self.load('b'))
        self.assertEqual(self.loads, ['a', 'b', 'c', 'b'])

    def test_a_value_read_while_its_evidence_changed_is_returned_but_not_kept(self):
        marks = iter([2])
        value = self.cache.fetch('a', 1, self.load('a'), lambda: next(marks))
        self.assertEqual(value['name'], 'a')
        self.cache.fetch('a', 1, self.load('a'), lambda: 1)
        self.cache.fetch('a', 1, self.load('a'), lambda: 1)
        self.assertEqual(self.loads, ['a', 'a'])

    def test_overlapping_requests_for_a_missing_value_share_one_load(self):
        barrier = Barrier(4)
        results = []

        def slow():
            # Long enough for the other requests to arrive while this one loads.
            sleep(0.05)
            return self.load('a')()

        def ask():
            barrier.wait()
            results.append(self.cache.fetch('a', 1, slow))

        threads = [Thread(target=ask) for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(self.loads, ['a'])
        self.assertTrue(all(result is results[0] for result in results))

    def test_a_reader_with_an_outdated_mark_leaves_the_current_value_in_place(self):
        # A request that started before the evidence changed must not cost the next reader a load.
        current = self.cache.fetch('a', 2, self.load('a'), lambda: 2)
        outdated = self.cache.fetch('a', 1, self.load('a'), lambda: 2)
        self.assertIsNot(outdated, current)
        self.assertIs(self.cache.fetch('a', 2, self.load('a'), lambda: 2), current)
        self.assertEqual(self.loads, ['a', 'a'])

    def test_a_value_whose_evidence_changed_is_freed_before_its_replacement_is_loaded(self):
        kept = []
        self.cache.fetch('a', 1, self.load('a'), lambda: 1)

        def load():
            kept.append(list(self.cache._entries))
            return self.load('a')()

        self.cache.fetch('a', 2, load, lambda: 2)
        self.assertEqual(kept, [[]])

    def test_room_is_made_before_a_further_value_is_loaded(self):
        # Three decoded libraries must never be alive at once.
        kept = []

        def load(name):
            def read():
                kept.append(list(self.cache._entries))
                return self.load(name)()

            return read

        for name in ('a', 'b', 'c'):
            self.cache.fetch(name, 1, load(name), lambda: 1)
        self.cache.fetch('b', 1, load('b'), lambda: 1)
        self.cache.fetch('a', 1, load('a'), lambda: 1)
        self.assertEqual(kept, [[], ['a'], ['b'], ['b']])
        self.assertEqual(list(self.cache._entries), ['b', 'a'])
        # A reader whose mark is already outdated keeps nothing, so it makes no room either.
        self.cache.fetch('d', 1, load('d'), lambda: 2)
        self.assertEqual(kept[-1], ['b', 'a'])
        self.assertEqual(list(self.cache._entries), ['b', 'a'])

    def test_a_failed_load_keeps_nothing_and_lets_the_next_request_try(self):
        def fail():
            raise ValueError('Choose a saved Library lab snapshot')

        with self.assertRaises(ValueError):
            self.cache.fetch('a', 1, fail)
        self.assertEqual(self.cache.fetch('a', 1, self.load('a'))['name'], 'a')

    def test_clear_empties_every_cache_of_the_process(self):
        other = Recent(1)
        self.cache.fetch('a', 1, self.load('a'))
        other.fetch('b', 1, self.load('b'))
        shared_library.clear()
        self.cache.fetch('a', 1, self.load('a'))
        other.fetch('b', 1, self.load('b'))
        self.assertEqual(self.loads, ['a', 'b', 'a', 'b'])


if __name__ == '__main__':
    unittest.main()

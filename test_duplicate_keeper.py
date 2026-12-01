import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from duplicate_keeper import keeper_advice, keeper_advice_from_inputs, keeper_inputs
from file_status_cache import cached_statuses_for_keys, fingerprint
from workbench_store import Store


class DuplicateKeeperTests(unittest.TestCase):
    def test_manual_cue_precedes_every_other_signal(self):
        snapshot = {'capabilities': {'playlist_membership': True}}
        tracks = [
            {'id': '1', 'manual_cues': 0, 'auto_cues': 100, 'rating': 5, 'play_count': 100,
             'playlists': [str(i) for i in range(30)]},
            {'id': '2', 'manual_cues': 1},
            {'id': '3', 'manual_cues': None},
        ]
        observation = {'status': 'playable', 'checked_at': 123.5}
        advice = keeper_advice(snapshot, tracks, {'1': observation})
        self.assertEqual((advice['suggested_track_id'], advice['reason']), ('2', 'manual_cues'))
        first, second, third = (advice['records'][track_id] for track_id in ('1', '2', '3'))
        self.assertEqual([first['score'], second['score'], third['score']], [90, 101, 0])
        self.assertEqual((first['accessibility'], first['checked_at']), ('playable', 123.5))
        self.assertEqual((first['playlist_count'], second['playlist_count']), (30, 0))
        self.assertEqual((first['manual_cues'], second['manual_cues'], third['manual_cues']), (0, 1, None))

    def test_advice_is_stable_and_zero_evidence_has_no_preference(self):
        records = [{'id': 'b', 'rating': 2.5}, {'id': 'a', 'play_count': 10}]
        for members in (records, list(reversed(records))):
            advice = keeper_advice({}, members)
            self.assertEqual((advice['suggested_track_id'], advice['reason']), ('a', 'tied_score'))
            self.assertEqual(advice['records']['b']['rating'], 2.5)
        inputs = keeper_inputs({}, records)
        advised = keeper_advice_from_inputs(inputs, {'b': {'status': 'playable', 'checked_at': 20}})
        self.assertEqual((advised['suggested_track_id'], advised['reason']), ('b', 'highest_score'))
        self.assertNotIn('score', inputs['b'])
        for tracks in ([], [{'id': 'a', 'manual_cues': 0}, {'id': 'b'}]):
            advice = keeper_advice({}, tracks, {'a': {'status': 'missing', 'checked_at': 21}})
            self.assertEqual((advice['suggested_track_id'], advice['reason']), (None, 'no_evidence'))

    def test_playlist_count_uses_distinct_saved_ids_and_respects_unknown(self):
        playlists = [
            {'id': '1', 'name': 'Night', 'tracks': ['1', '1', 'outside']},
            {'id': '2', 'name': 'Night', 'tracks': ['1']},
            {'id': '3', 'name': 'Folder', 'folder': True, 'tracks': ['2']},
        ]
        tracks = [{'id': '1'}, {'id': '2'}, {'id': '3', 'playlists': [' Set ', 'Set', '']}]
        inputs = keeper_inputs({'playlists': playlists}, tracks)
        self.assertEqual((inputs['1']['playlist_count'], inputs['1']['playlists']), (2, ['Night', 'Night']))
        self.assertEqual((inputs['2']['playlist_count'], inputs['2']['playlists']), (None, None))
        self.assertEqual((inputs['3']['playlist_count'], inputs['3']['playlists']), (1, ['Set']))
        captured = keeper_inputs({'playlists': playlists, 'capabilities': {'playlist_membership': True}}, tracks)
        self.assertEqual((captured['2']['playlist_count'], captured['2']['playlists']), (0, []))
        older = keeper_inputs({'capabilities': {'playlist_order': True}}, tracks)
        self.assertEqual((older['2']['playlist_count'], older['2']['playlists']), (0, []))
        partial = keeper_inputs({'capabilities': {'playlist_order': True, 'playlist_membership': False}}, tracks)
        self.assertEqual((partial['2']['playlist_count'], partial['2']['playlists']), (None, None))


class KeeperCachedStatusTests(unittest.TestCase):
    def test_read_uses_current_scope_and_recent_observations_without_probing(self):
        with tempfile.TemporaryDirectory() as folder:
            store = Store(Path(folder) / 'workbench-sidecar.sqlite3')
            track = {'current_path': '/music/example.wav'}
            key = fingerprint(track, roots=[])
            mismatched = fingerprint(track, mappings=[{'from': '/music', 'to': '/archive'}], roots=[])
            keys = {str(i): str(i) for i in range(505)}
            keys.update(playable=key, alias=key, mismatched=mismatched, stale='stale', malformed='malformed',
                        missing='missing', absent='absent', future='future', invalid_type='invalid_type')
            with store.connection() as db:
                db.executemany('INSERT INTO file_status_cache (key,status,checked_at,evidence) VALUES (?,?,?,?)', [
                    (key, 'playable', 10_000, '{}'),
                    ('stale', 'playable', 6_400, '{}'),
                    ('malformed', 'playable', 10_000, '\n{'),
                    ('missing', 'missing', 9_950, '{}'),
                    ('absent', 'playable', 10_000, None),
                    ('future', 'playable', 10_001, '{}'),
                    ('invalid_type', 'playable', 10_000, '[]'),
                ])
            with patch('file_status_cache.time.time', return_value=10_000), \
                    patch('file_status_cache.inspect_audio_details', side_effect=AssertionError('Unexpected file probe')):
                statuses = cached_statuses_for_keys(store, keys)
            playable = {'status': 'playable', 'checked_at': 10_000}
            self.assertEqual(statuses, {'playable': playable, 'alias': playable,
                                        'missing': {'status': 'missing', 'checked_at': 9_950}})


if __name__ == '__main__':
    unittest.main()

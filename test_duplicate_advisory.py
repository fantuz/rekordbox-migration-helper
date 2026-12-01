"""API coverage for saved duplicate confidence, facets and fresh keeper advice."""
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import RLock
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from flask import Flask, jsonify

from collection_views import DUPLICATE_BASES, register
from file_status_cache import fingerprint
from workbench_store import Store


ENDPOINT = '/api/collection/duplicates'


def captured(identity, title, path, **fields):
    return {'id': identity, 'title': title, 'artist': 'Synthetic artist', 'current_path': path,
            'duration': 180, 'size': 100000, **fields}


class DuplicateAdvisoryTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        data = Path(temporary.name)
        app = Flask(__name__)
        app.config['TESTING'] = True
        app.register_error_handler(ValueError, lambda error: (jsonify(error=str(error)), 400))
        register(SimpleNamespace(app=app, DATA=data, lock=RLock()))
        self.client = app.test_client()
        self.store = Store(data / 'workbench-sidecar.sqlite3')
        for target in ('cloud_analysis.provider_context', 'collection_views.playback_roots'):
            mocked = patch(target, return_value=[])
            mocked.start()
            self.addCleanup(mocked.stop)

    def save(self, tracks, playlists=(), **evidence):
        snapshot = self.store.save_snapshot({'schema': 1, 'scope_key': 'synthetic:advice',
            'source_kind': 'Synthetic', 'tracks': tracks, 'playlists': list(playlists),
            'capabilities': {'playlist_membership': True}, **evidence}, 'Advisory fixture')
        return 'snapshot:' + snapshot['id']

    def get(self, endpoint, source, **filters):
        response = self.client.get(endpoint, query_string={'source': source, **filters})
        self.assertEqual(response.status_code, 200, response.json)
        return response

    def test_confidence_filters_sort_and_explain_conflicting_same_path(self):
        source = self.save([
            captured('same-a', 'Same', '/Music/same.mp3'),
            captured('same-b', 'Same', '/Music/same.mp3'),
            captured('metadata-a', 'Similar', '/Volumes/A/Music/mix.mp3'),
            captured('metadata-b', 'Similar', '/mnt/backup/Music/other.mp3', duration=181),
            captured('stale-a', 'Changed', '/Music/changed.mp3'),
            captured('stale-b', 'Changed', '/Music/changed.mp3', size=200000),
        ])
        rows = self.get(ENDPOINT, source, basis='metadata', sort='confidence_tier', direction='asc').json['rows']
        self.assertEqual([row['confidence_tier'] for row in rows],
                         ['same_path', 'metadata_duration', 'conflicting'])
        conflicts = self.get(ENDPOINT, source, basis='metadata', confidence='conflicting', min_records=2).json
        self.assertEqual(conflicts['groups'], 1)
        detail = self.get(ENDPOINT + '/' + rows[-1]['id'], source, basis='metadata').json
        self.assertEqual(detail['confidence_tier'], 'conflicting')
        self.assertTrue(detail['evidence']['size_differs'])

    def test_mode_counts_include_zero_and_skip_single_usb_links(self):
        name = 'Synthetic original title with a long matching prefix'
        source = self.save([
            captured('one', 'Shared', 'C:/Users/Alpha/Music/Albums/shared.mp3'),
            captured('two', 'Shared', '/Volumes/Archive/Music/Albums/Shared.mp3'),
            captured('three', 'Shared', 'C:/Users/Alpha/Music/Albums/shared.mp3', size=200000),
            captured('usb', 'USB link', f'/contents_12345/A/B/{name[:40]}(2).mp3',
                     original_path=f'D:/Music/{name}.mp3'),
        ])
        facets = self.get('/api/collection/duplicate-facets', source).json['basis_counts']
        self.assertEqual(set(facets), set(DUPLICATE_BASES))
        self.assertEqual({key: facets[key] for key in ('path', 'metadata', 'stale_path', 'relative_path', 'usb_export')},
                         {'path': 1, 'metadata': 1, 'stale_path': 1, 'relative_path': 1, 'usb_export': 0})
        self.assertEqual(self.get(ENDPOINT, source, basis='usb_export').json['reference_count'], 1)

    def test_cached_detail_rechecks_file_evidence_without_exposing_lookup_keys(self):
        drive_a = captured('a', 'Mix', '/Music/a.mp3', manual_cues=0, rating=1)
        drive_b = captured('b', 'Mix', '/Music/b.mp3', manual_cues=0, rating=0)
        source = self.save([drive_a, drive_b], [{'id': 'set', 'name': 'Warm-up', 'tracks': ['a']}])
        identity = self.get(ENDPOINT, source, basis='metadata').json['rows'][0]['id']
        endpoint = ENDPOINT + '/' + identity
        first = self.get(endpoint, source, basis='metadata').json
        self.assertEqual(first['keeper']['suggested_track_id'], 'a')
        self.assertEqual(first['keeper']['suggested_title'], 'Mix')
        self.assertEqual(first['rows'][0]['keeper_inputs']['playlists'], ['Warm-up'])
        self.assertNotIn('_keeper_inputs', first)
        self.assertNotIn('_keeper_file_keys', first)
        key = fingerprint(drive_b, [], [])
        with self.store.connection() as db:
            db.execute('INSERT INTO file_status_cache(key,status,checked_at,evidence) VALUES(?,?,?,?)',
                       (key, 'playable', time.time(), '{}'))
        with patch('file_status_cache.inspect_audio_details', side_effect=AssertionError('audio probe')):
            cached = self.get(endpoint, source, basis='metadata')
        self.assertEqual(cached.headers.get('X-Workbench-Cache'), 'hit')
        self.assertEqual(cached.json['keeper']['suggested_track_id'], 'b')
        self.assertEqual(cached.json['rows'][1]['keeper_inputs']['accessibility'], 'playable')
        with self.store.connection() as db:
            db.execute('UPDATE file_status_cache SET checked_at=? WHERE key=?', (time.time()-4000, key))
        expired = self.get(endpoint, source, basis='metadata').json
        self.assertEqual(expired['keeper']['suggested_track_id'], 'a')
        self.assertIsNone(expired['rows'][1]['keeper_inputs']['accessibility'])

    def test_analysis_inventory_keeps_unlinked_folders_out_of_duplicate_estimate(self):
        keys = {name: 'usbanlz/p001/' + name for name in ('a', 'b', 'orphan', 'ambiguous')}
        paths = {name: '/PIONEER/' + key + '/ANLZ0000.DAT' for name, key in keys.items()}
        source = self.save([
            captured('a', 'Mix', '/Music/a.mp3', analysis_path=paths['a'], manual_cues=1),
            captured('b', 'Mix', '/Music/b.mp3', analysis_path=paths['b'], manual_cues=0),
        ], analysis_folder_bytes={keys['a']: 1000, keys['b']: 2000, keys['orphan']: 9000, keys['ambiguous']: None},
           asset_references=[paths['a'], paths['b']], capabilities={'analysis_references': True})

        group = self.get(ENDPOINT, source, basis='metadata').json['rows'][0]
        self.assertTrue(group['analysis_evidence']['distinct_per_record'])
        self.assertIsNone(group['analysis_evidence']['estimated_bytes'])
        detail = self.get(ENDPOINT + '/' + group['id'], source, basis='metadata').json
        self.assertEqual(detail['analysis_evidence']['estimated_bytes'], 2000)
        self.assertEqual(detail['analysis_evidence']['folders_with_size'], 2)
        self.assertNotIn('_analysis_inputs', detail)

        endpoint = '/api/collection/analysis-inventory'
        inventory = self.get(endpoint, source).json
        self.assertEqual(inventory['count'], 2)
        self.assertEqual(inventory['rows'], [{'folder': keys['ambiguous'], 'bytes': None},
                                             {'folder': keys['orphan'], 'bytes': 9000}])
        self.assertEqual(self.get(endpoint, source, offset=1).json['rows'], inventory['rows'][1:])
        self.assertIsNone(self.get(endpoint, self.save([])).json['count'])

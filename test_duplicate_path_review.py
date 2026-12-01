"""Synthetic API coverage for captured path matching and editable roots."""
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import RLock
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from flask import Flask, jsonify

from collection_views import register
from workbench_store import Store


ENDPOINT = '/api/collection/duplicates'


def records(label, paths):
    return [
        {'id': f'{label}-{index}', 'title': label, 'artist': 'Synthetic artist',
         'current_path': path, 'size': 100_000, 'duration': 180}
        for index, path in enumerate(paths)
    ]


class DuplicatePathReviewTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        data = Path(directory.name)
        app = Flask(__name__)
        app.config['TESTING'] = True
        app.register_error_handler(ValueError, lambda error: (jsonify(error=str(error)), 400))
        register(SimpleNamespace(app=app, DATA=data, lock=RLock()))
        self.client = app.test_client()
        roots = patch('cloud_analysis.provider_context', return_value=[])
        roots.start()
        self.addCleanup(roots.stop)
        self.store = Store(data / 'workbench-sidecar.sqlite3')

    def capture(self, tracks):
        record = self.store.save_snapshot({
            'schema': 1, 'scope_key': 'synthetic:path-review', 'source_kind': 'Synthetic',
            'tracks': tracks, 'playlists': [], 'capabilities': {}
        }, 'Path review')
        return 'snapshot:' + record['id']

    def get(self, source, basis='relative_path', identity=None, **query):
        endpoint = ENDPOINT + ('/' + identity if identity else '')
        response = self.client.get(endpoint, query_string={'source': source, 'basis': basis, **query})
        self.assertEqual(response.status_code, 200, response.json)
        return response.json

    def test_relative_match_across_profiles_mounts_and_duplicate_paths(self):
        tracks = records('Track A', [
            'C:/Users/Alpha/Music/Compilations/Track A.mp3',
            'c:/Users/Alpha/Music/Compilations/Track A.mp3',
            'C:/Users/Beta/Music/Compilations/track a.mp3',
            '/Volumes/Archive/Music/compilations/Track A.mp3',
            '/mnt/backup/Music/Compilations/Track A.mp3',
        ])
        source = self.capture(tracks)
        listing = self.get(source, min_roots='3')
        self.assertEqual((listing['groups'], listing['tracks']), (1, 5))
        row = listing['rows'][0]
        self.assertEqual(row['root_count'], 4)
        self.assertTrue(listing['read_only'])
        detail = self.get(source, identity=row['id'])
        self.assertEqual(detail['root_count'], 4)
        self.assertEqual(len(detail['stripped_roots']), 4)
        self.assertTrue(all('Music' in prefix for prefix in detail['stripped_roots']))
        response = self.client.post(f"{ENDPOINT}/{row['id']}/review", json={
            'source': source, 'basis': 'relative_path', 'status': 'candidate'
        })
        self.assertEqual(response.status_code, 400)

    def test_root_filter_combines_with_review_status_and_minimum_records(self):
        tracks = records('Track B', [
            'C:/Users/Alpha/Music/Song.mp3', 'C:/Users/Alpha/Music/Song.mp3',
            'C:/Users/Beta/Music/Song.mp3', '/Volumes/Archive/Music/Song.mp3',
            '/mnt/backup/Music/Song.mp3', '/contents_12345/Artist/Album/Song(3).mp3',
        ]) + records('Other track', ['K:/Music/Other.mp3', 'K:/Music/Other.mp3'])
        source = self.capture(tracks)
        listing = self.get(source, 'metadata', min_roots='3', min_records='5')
        self.assertEqual(listing['groups'], 1)
        row = listing['rows'][0]
        self.assertEqual((row['title'], row['count'], row['root_count']), ('Track B', 6, 5))
        detail = self.get(source, 'metadata', identity=row['id'])
        self.assertTrue(any('contents_12345' in root for root in detail['roots']))
        response = self.client.post(f"{ENDPOINT}/{row['id']}/review", json={
            'source': source, 'basis': 'metadata', 'status': 'candidate'
        })
        self.assertEqual(response.status_code, 200)
        filtered = self.get(source, 'metadata', min_roots='3', review_status='candidate')
        self.assertEqual(filtered['groups'], 1)
        self.assertEqual(self.get(source, 'metadata', min_roots='3', review_status='unreviewed')['groups'], 0)

    def test_root_settings_invalidate_same_query_and_stay_with_the_capture(self):
        tracks = records('Override', ['/srv/depot/Archive/Artist/Example.mp3',
                                      '/vault/records/Edition/artist/example.mp3'])
        source = self.capture(tracks)
        other = self.capture([dict(track, id=track['id'] + '-other') for track in tracks])
        self.assertEqual(self.get(source)['groups'], 0)
        endpoint = '/api/collection/duplicate-roots'
        roots = ['/srv/depot/Archive', '/vault/records/Edition']
        saved = self.client.post(endpoint, json={'source': source, 'roots': roots})
        self.assertEqual(saved.status_code, 200, saved.json)
        self.assertEqual(saved.json['roots'], roots)
        listing = self.get(source)
        self.assertEqual((listing['groups'], listing['custom_roots']), (1, roots))
        self.assertEqual(self.get(other)['custom_roots'], [])
        rejected = self.client.post(endpoint, json={'source': source, 'roots': ['../unsupported']})
        self.assertEqual(rejected.status_code, 400)
        self.assertEqual(self.get(source)['groups'], 1)
        self.assertEqual(self.client.post(endpoint, json={'source': source, 'roots': []}).status_code, 200)
        self.assertEqual(self.get(source)['groups'], 0)

    def test_usb_saved_reference_link_is_a_separate_one_record_entry(self):
        prefix = 'Synthetic Unique Extended Recording Name'.ljust(40, 'X')
        tracks = records('Track C', [f'/contents_12345/Artist/Album/{prefix}(2).mp3'])
        tracks[0]['original_path'] = 'D:/Music/' + prefix + ' Original Mix.mp3'
        source = self.capture(tracks)
        listing = self.get(source, 'usb_export')
        self.assertEqual((listing['groups'], listing['tracks'], listing['reference_count']), (0, 0, 1))
        row = listing['rows'][0]
        self.assertEqual((row['entry_kind'], row['count']), ('reference', 1))
        detail = self.get(source, 'usb_export', identity=row['id'])
        self.assertEqual(len(detail['rows']), 1)
        self.assertEqual(detail['rows'][0]['original_path'], tracks[0]['original_path'])
        self.assertEqual(set(detail['path_rules']), {'recorded_original', 'truncated_name', 'collision_suffix'})

"""Synthetic API coverage for captured path matching and editable roots."""
from hashlib import sha256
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

    def test_preset_facets_follow_full_results_and_preserve_review_after_hiding_sidecars(self):
        tracks = records('Relative', ['C:/Music/Albums/Song.mp3', 'D:/Music/Albums/Song.mp3'])
        tracks += records('Size conflict', ['/Music/Size conflict.mp3'] * 2)
        tracks[-1]['size'] += 2000
        tracks[-1]['duration'] = None  # The full-snapshot length scope includes unknown durations.
        tracks += records('Outside length cohort', ['/Music/Outside length cohort.mp3'] * 2)
        tracks[-1].update(duration=-1, size=80000)
        prefix = 'Synthetic Unique Extended Recording Name'.ljust(40, 'X')
        tracks += records('USB link', [f'/contents_12345/Artist/Album/{prefix}(2).mp3'])
        tracks[-1]['original_path'] = 'D:/Music/' + prefix + ' Original Mix.mp3'
        for index in range(52):
            tracks += records(f'Missing {index}', [f'/Music/Missing {index}.mp3'] * 2)
            tracks[-2]['artist'] = 'Unknown Artist'
        # The third member is hidden but still belongs to the saved review ID.
        tracks.append(dict(tracks[-1], id='sidecar-extra', filename='._ignored.mp3'))
        tracks += records('Sidecar artist', ['/Music/Sidecar artist.mp3'] * 3)
        tracks[-1].update(artist='', filename='._only-missing.mp3')
        source = self.capture(tracks)
        params = {'source': source, 'hide_metadata_sidecars': '1'}
        facets_endpoint = '/api/collection/duplicate-facets'
        before = self.client.get(facets_endpoint, query_string=params).json['preset_counts']
        self.assertEqual(before['missing_artist'], {'': 52, 'unreviewed': 52, 'candidate': 0, 'keep_separate': 0})
        initial = self.get(source, 'path', flag='missing_artist', q='Missing 51', hide_metadata_sidecars='1')
        self.assertEqual(initial['rows'][0]['count'], 2)
        identity = initial['rows'][0]['id']
        self.assertEqual(self.client.post(f'{ENDPOINT}/{identity}/review', json={
            'source': source, 'basis': 'path', 'status': 'candidate'
        }).status_code, 200)
        after = self.client.get(facets_endpoint, query_string=params).json['preset_counts']
        self.assertEqual(after['missing_artist'], {'': 52, 'unreviewed': 51, 'candidate': 1, 'keep_separate': 0})

        for preset, basis, filters, count in (
            ('relative_path', 'relative_path', {'min_roots': '2'}, 1),
            ('stale_path', 'stale_path', {'criterion': 'size_differs'}, 1),
            ('missing_artist', 'path', {'flag': 'missing_artist'}, 52),
            ('usb_export', 'usb_export', {}, 1),
        ):
            self.assertEqual(after[preset][''], count)
            for status, expected in after[preset].items():
                with self.subTest(preset=preset, status=status):
                    listed = self.get(source, basis, hide_metadata_sidecars='1', review_status=status, **filters)
                    self.assertEqual(listed['total'], expected)
                    self.assertEqual(len(listed['rows']), min(50, expected))

    def test_metadata_basis_skips_placeholders_and_preserves_valid_group_ids(self):
        tracks = records('Meaningful title', ['/Music/a.mp3', '/Music/b.mp3'])
        unknown_artist = records('Artist missing', ['/Music/c.mp3'] * 2)
        unknown_title = records('Unknown Title', ['/Music/d.mp3'] * 2)
        for track in unknown_artist:
            track['artist'] = 'UnknownArtist'
        source = self.capture(tracks + unknown_artist + unknown_title)
        metadata = self.get(source, 'metadata')
        valid_id = sha256('\0'.join(['metadata', *sorted(track['id'] for track in tracks)]).encode()).hexdigest()[:32]
        self.assertEqual([row['id'] for row in metadata['rows']], [valid_id])
        self.assertEqual(self.get(source, 'path')['total'], 2)

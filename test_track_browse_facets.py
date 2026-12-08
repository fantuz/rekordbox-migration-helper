"""Combined filters preserve the scope, effective stars and playlist order."""
import csv
from io import StringIO
from pathlib import Path
import tempfile
from unittest import TestCase
from unittest.mock import patch

import app as application
from test_dj_insights import song
from workbench_store import Store


class TrackBrowseTests(TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        data = Path(temporary.name)
        patcher = patch.object(application, 'DATA', data)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.store = Store(data / 'workbench-sidecar.sqlite3')
        self.snapshot = self.store.save_snapshot({
            'scope_key': 'synthetic:track-browse',
            'tracks': [
                song('0', title='Zero', rating=0, current_path='/Music/zero.wav'),
                song('1', title='One', rating=2, current_path='/Music/Dropbox/one.wav'),
                song('2', title='Two', rating=None, current_path='/Music/Dropbox/two.wav'),
                song('3', title='Three', rating=5, current_path='/Music/Google Drive/three.wav'),
                song('4', title='Four', rating=5),
            ],
            'capabilities': {'history_details': True, 'history_order': True, 'playlist_order': True},
            'playlists': [{'id': 'p', 'name': 'Test set', 'tracks': ['1', '2', '1', '3', '4', '0']}],
            'histories': [{'id': 'h', 'name': 'Test gig', 'entries': [
                {'track_id': item, 'position': number} for number, item in enumerate(['2', '1', '1', '0'], 1)
            ]}],
        }, 'Browse fixture')['id']
        self.source = 'snapshot:' + self.snapshot
        with self.store.connection() as db:
            db.executemany('INSERT INTO file_health_records (source,track_id,status,cloud_state,filename,providers) VALUES (?,?,?,?,?,?)',
                           [(self.source, key, status, cloud, filename, providers)
                            for key, status, cloud, filename, providers in [
                                ('0', 'playable', 'local', 'zero.WAV', 0),
                                ('1', 'playable', 'local', 'one.wav', 1),
                                ('2', 'unverified', 'online_only', 'two.wav', 1),
                                ('3', 'missing', '', 'three.wav', 2),
                            ]])
        self.client = application.app.test_client()

    def get(self, path, **query):
        return self.client.get(path, query_string={'snapshot': self.snapshot, 'track_facets': '1', **query})

    def test_access_location_and_stars_combine_with_independent_exclusion(self):
        result = self.get('/api/intelligence/contents', playlist='p', browse_access='accessible',
                          browse_location='dropbox', browse_location_mode='exclude', browse_stars='0').json
        self.assertEqual([row['track_id'] for row in result['rows']], ['0'])
        self.assertEqual(result['browse_facets']['access']['accessible'], 1)
        self.assertEqual(result['browse_facets']['stars']['rated'], 0)
        result = self.get('/api/intelligence/contents', playlist='p', browse_access='accessible',
                          browse_location='dropbox', browse_stars='rated').json
        self.assertEqual([(row['track_id'], row['sequence']) for row in result['rows']], [('1', 1), ('1', 3)])
        self.assertEqual(result['browse_facets']['location']['dropbox'], 2)
        self.assertEqual(result['browse_facets']['access']['accessible'], 2)

    def test_unknowns_are_not_failed_or_unrated_and_counters_are_not_page_counts(self):
        result = self.get('/api/intelligence/lenses', lens='all', browse_access='unchecked').json
        self.assertEqual([row['track_id'] for row in result['rows']], ['4'])
        self.assertEqual(result['browse_facets']['access']['unavailable'], 2)
        self.assertEqual(result['browse_facets']['access']['online_only'], 1)
        playlist = self.get('/api/intelligence/contents', playlist='p', browse_stars='unknown', offset='99').json
        self.assertEqual(playlist['rows'], [])
        self.assertEqual(playlist['total'], 1)
        self.assertEqual(playlist['browse_facets']['stars']['0'], 1)
        self.assertEqual(playlist['browse_facets']['stars']['unknown'], 1)

    def test_stage_a_star_then_rows_and_csv_follow_without_rewriting_captured_value(self):
        first = self.get('/api/insights/tracks', perspective='all', browse_stars='4').json
        self.assertEqual(first['total'], 0)
        self.store.save_override('synthetic:track-browse', '1', 'rating', 4, 2)
        query = {'perspective': 'all', 'browse_stars': '4'}
        second = self.get('/api/insights/tracks', **query).json
        self.assertEqual([(row['id'], row['rating']) for row in second['rows']], [('1', 2)])
        result = self.get('/api/insights/tracks.csv', **query)
        self.assertEqual([row['id'] for row in csv.DictReader(StringIO(result.text.lstrip('\ufeff')))], ['1'])
        session = self.get('/api/intelligence/session', history='h', browse_stars='4').json
        self.assertEqual([row['sequence'] for row in session['rows']], [2, 3])
        history = self.get('/api/lab/history/h/download', **{'browse_stars':'4'}).json
        self.assertEqual([row['position'] for row in history['rows']], [2, 3])
        self.assertEqual(self.store.snapshot(self.snapshot)['tracks'][1]['rating'], 2)

    def test_audition_candidate_combines_local_scan_and_advertised_browser_type(self):
        common = {'perspective': 'all', 'browse_audition': 'browser_candidate'}
        wav = self.get('/api/insights/tracks', browse_formats='wav,mp3', **common).json
        self.assertEqual([row['id'] for row in wav['rows']], ['0'])
        self.assertEqual(wav['context']['browse_facets']['access']['accessible'], 1)
        mp3 = self.get('/api/insights/tracks', browse_formats='mp3', **common).json
        self.assertEqual(mp3['rows'], [])
        access = self.get('/api/insights/tracks', perspective='all', browse_access='accessible').json
        self.assertEqual(access['total'], 2)
        self.assertEqual(self.get('/api/insights/tracks', browse_formats='unknown', **common).status_code, 400)

    def test_unrecognized_modes_and_facets_are_rejected(self):
        for path, query in (('/api/insights/tracks', {'perspective': 'all', 'browse_stars': '99'}),
                            ('/api/intelligence/contents', {'playlist': 'p', 'browse_access_mode': 'hide'})):
            with self.subTest(path=path):
                self.assertEqual(self.get(path, **query).status_code, 400)

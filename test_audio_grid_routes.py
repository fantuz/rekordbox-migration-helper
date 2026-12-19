"""The audio-against-grid routes: consent before any download, the action token, loopback, removal and the job."""

from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import time
import unittest
from unittest.mock import patch

import audio_grid_check
import beat_models
from file_workflow import fingerprint_inputs, pair_signature
from test_audio_grid_check import backup_with_grid, grid
from test_beat_models import LICENCE_TEXT, Downloads, madmom_pickle, pins
from test_beat_tracker import synthetic_weights
from test_support import workspace_client
from workbench_store import Store

CONSENT = {'consent': True, 'licence': 'CC-BY-NC-SA-4.0', 'revision': beat_models.REVISION}


class AudioGridRouteTests(unittest.TestCase):
    def setUp(self):
        import app as owner

        self.owner = owner
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        payloads = [madmom_pickle(synthetic_weights(7)), madmom_pickle(synthetic_weights(8)), LICENCE_TEXT]
        self.downloads = Downloads(payloads)
        inputs = self.root / 'inputs'
        inputs.mkdir()
        backup = inputs / 'backup.zip'
        analysis = backup_with_grid(backup, grid(seconds=30))
        xml = inputs / 'collection.xml'
        xml.write_text('<DJ_PLAYLISTS><COLLECTION Entries="0"/></DJ_PLAYLISTS>', encoding='utf-8')
        metadata = {'zip_path': str(backup), 'xml_path': str(xml)}
        metadata['input_fingerprints'] = fingerprint_inputs(metadata)
        metadata['pair_signature'] = pair_signature(backup, xml)
        tracks = {
            '1': {
                'title': 'Night Signal',
                'artist': 'Studio Example',
                'analysis_path': analysis,
                'current_path': str(self.root / 'Missing.wav'),
            },
            '2': {
                'title': 'Second Tune',
                'artist': 'Other Example',
                'analysis_path': analysis.replace('A1B2', 'A1B3'),
                'current_path': str(self.root / 'Second.wav'),
            },
            '3': {'title': 'No Analysis', 'artist': 'Studio Example', 'analysis_path': None},
        }
        self.session = {'id': 'example', 'metadata': metadata, 'catalog': SimpleNamespace(tracks=tracks)}
        for name, value in {'active': 'example', 'sessions': {'example': self.session}, 'DATA': self.root}.items():
            override = patch.object(owner, name, value)
            override.start()
            self.addCleanup(override.stop)
        for override in (
            patch.object(beat_models, 'FILES', pins(payloads)),
            patch.object(beat_models, 'fetch', self.downloads),
            patch.dict('os.environ', {beat_models.ENVIRONMENT: '1'}),
        ):
            override.start()
            self.addCleanup(override.stop)
        self.client = workspace_client(owner)
        self.headers = {'X-Workbench-Token': owner.TOKEN}

    def wait(self, job):
        for _ in range(600):
            state = self.client.get('/api/tasks/' + job).json
            if state['status'] != 'running':
                return state
            time.sleep(0.05)
        self.fail('job did not finish')

    def model(self):
        response = self.client.get('/api/audio-grid/model')
        self.assertEqual(response.status_code, 200, response.json)
        return response.json

    def download(self, body=CONSENT, **options):
        return self.client.post('/api/audio-grid/model/download', json=body, headers=self.headers, **options)

    def test_the_status_describes_the_download_and_sends_no_request(self):
        state = self.model()
        self.assertEqual(state['state'], 'missing')
        self.assertEqual(state['licence']['id'], 'CC-BY-NC-SA-4.0')
        self.assertEqual(state['licence']['url'], 'https://creativecommons.org/licenses/by-nc-sa/4.0/')
        self.assertEqual(state['source'], 'https://github.com/CPJKU/madmom_models')
        self.assertEqual(state['revision'], beat_models.REVISION)
        self.assertEqual([f['url'] for f in state['files']], [beat_models.url(s) for s in beat_models.FILES])
        self.assertTrue(state['download_allowed'])
        self.assertEqual(self.downloads.requests, [])

    def test_a_download_needs_the_token(self):
        response = self.client.post('/api/audio-grid/model/download', json=CONSENT)
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.downloads.requests, [])

    def test_a_download_needs_consent_to_the_licence_and_revision_shown(self):
        for body in ({}, {**CONSENT, 'consent': 'yes'}, {**CONSENT, 'licence': 'MIT'}, {**CONSENT, 'revision': 'main'}):
            with self.subTest(body=body):
                response = self.download(body)
                self.assertEqual(response.status_code, 400, response.json)
                self.assertEqual(
                    response.json['error_key'], 'Confirm the licence of the model files before downloading.'
                )
        self.assertEqual(self.downloads.requests, [])
        self.assertFalse((self.root / beat_models.FOLDER).exists())

    def test_a_download_is_refused_from_another_computer(self):
        response = self.download(environ_base={'REMOTE_ADDR': '10.1.2.3'})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.downloads.requests, [])

    def routes(self):
        return [
            ('get', '/api/audio-grid/model', None),
            ('get', '/api/audio-grid/tracks?session_id=example', None),
            ('post', '/api/audio-grid/model/download', CONSENT),
            ('post', '/api/audio-grid/model/remove', {'confirm': True}),
            ('post', '/api/audio-grid/check', {'session_id': 'example', 'track_ids': ['1']}),
        ]

    def assert_untouched(self, stored):
        self.assertEqual(self.downloads.requests[3:] if stored else self.downloads.requests, [])
        self.assertEqual((self.root / beat_models.FOLDER / 'manifest.json').is_file(), stored)
        self.assertFalse(audio_grid_check.RUNNING.locked())
        self.assertFalse(
            [t for t in self.owner.tasks.values() if t.get('_title') == 'Checking audio against beat grids']
        )

    def test_every_route_answers_only_on_this_computer(self):
        self.wait(self.download().json['job'])
        for method, path, body in self.routes():
            with self.subTest(path=path):
                response = getattr(self.client, method)(
                    path, json=body, headers=self.headers, environ_base={'REMOTE_ADDR': '10.1.2.3'}
                )
                self.assertEqual(response.status_code, 400, response.json)
                self.assertEqual(
                    response.json['error_key'], 'Use the local application to check audio against beat grids.'
                )
                self.assert_untouched(stored=True)

    def test_every_changing_route_needs_the_token(self):
        self.wait(self.download().json['job'])
        for method, path, body in self.routes():
            if method != 'post':
                continue
            with self.subTest(path=path):
                response = self.client.post(path, json=body)
                self.assertEqual(response.status_code, 403, response.json)
                self.assert_untouched(stored=True)
                response = self.client.post(path, json=body, headers={'X-Workbench-Token': 'wrong'})
                self.assertEqual(response.status_code, 403, response.json)
                self.assert_untouched(stored=True)
        self.assertEqual(self.model()['state'], 'ready')

    def test_download_progress_never_moves_back(self):
        works = []
        with patch.object(self.owner, 'launch', side_effect=lambda work, *a, **k: works.append(work) or 'job'):
            self.assertEqual(self.download().status_code, 200)
        amounts = []
        try:
            works[0](lambda amount, text: amounts.append(amount))
        finally:
            audio_grid_check.RUNNING.release()
        self.assertEqual(amounts, sorted(amounts))
        self.assertGreater(len(set(amounts)), 2)

    def test_a_status_that_fails_still_answers_so_the_card_can_offer_download_and_remove(self):
        with patch('beat_models.status', side_effect=RuntimeError('broken')):
            state = self.model()
        self.assertEqual(state['state'], 'damaged')
        self.assertEqual(state['reason_key'], beat_models.DAMAGED)
        self.assertTrue(state['download_allowed'])
        self.assertEqual(len(state['files']), 3)

    def test_downloads_turned_off_are_refused_before_any_request(self):
        with patch.dict('os.environ', {beat_models.ENVIRONMENT: '0'}):
            self.assertFalse(self.model()['download_allowed'])
            response = self.download()
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json['error_key'], beat_models.DISABLED)
        self.assertEqual(self.downloads.requests, [])

    def test_a_confirmed_download_stores_the_model_and_remove_deletes_it(self):
        response = self.download()
        self.assertEqual(response.status_code, 200, response.json)
        state = self.wait(response.json['job'])
        self.assertEqual(state['status'], 'complete', state)
        self.assertEqual(len(self.downloads.requests), 3)
        self.assertEqual(self.model()['state'], 'ready')
        self.assertEqual(
            self.client.post('/api/audio-grid/model/remove', json={}, headers=self.headers).status_code, 400
        )
        response = self.client.post('/api/audio-grid/model/remove', json={'confirm': True}, headers=self.headers)
        self.assertEqual(response.status_code, 200, response.json)
        self.assertEqual(response.json['state'], 'missing')
        self.assertFalse((self.root / beat_models.FOLDER).exists())

    def test_a_failed_download_reports_why(self):
        self.downloads.payloads[beat_models.url(beat_models.FILES[0])] += b'\0'
        state = self.wait(self.download().json['job'])
        self.assertEqual(state['status'], 'error')
        self.assertEqual(state['message_key'], beat_models.WRONG_SIZE)
        self.assertEqual(self.model()['state'], 'missing')

    def test_damaged_files_are_reported_with_a_reason(self):
        self.wait(self.download().json['job'])
        (self.root / beat_models.FOLDER / 'model7.npz').write_bytes(b'damaged')
        state = self.model()
        self.assertEqual(state['state'], 'damaged')
        self.assertEqual(state['reason_key'], beat_models.DAMAGED)
        self.assertEqual(state['reason_params'], {'file': 'model7.npz'})

    def test_track_search_lists_workspace_tracks_with_an_analysis_file(self):
        response = self.client.get('/api/audio-grid/tracks', query_string={'session_id': 'example', 'q': 'studio'})
        self.assertEqual(response.status_code, 200, response.json)
        self.assertEqual([row['id'] for row in response.json['tracks']], ['1'])
        self.assertFalse(response.json['has_more'])
        response = self.client.get('/api/audio-grid/tracks', query_string={'session_id': 'other'})
        self.assertEqual(response.status_code, 409)

    def test_the_check_saves_a_report_of_every_selected_track(self):
        self.wait(self.download().json['job'])
        response = self.client.post(
            '/api/audio-grid/check',
            headers=self.headers,
            json={'session_id': 'example', 'track_ids': ['1', '2'], 'include_synced': False},
        )
        self.assertEqual(response.status_code, 200, response.json)
        state = self.wait(response.json['job'])
        self.assertEqual(state['status'], 'complete', state)
        report = state['result']
        self.assertEqual(report['kind'], 'audio grid')
        self.assertEqual(report['summary']['tracks_checked'], 2)
        page = self.client.get('/api/lab/reports/' + report['id']).json
        rows = {row['track_id']: row for row in page['rows']}
        self.assertEqual(rows['1']['reason'], 'no_file')
        self.assertEqual(rows['2']['reason'], 'no_grid')
        self.assertEqual({row['section'] for row in page['sections']}, {'grid_not_checked'})
        self.assertEqual(page['sources'], ['session:example'])
        self.assertFalse(audio_grid_check.RUNNING.locked())

    def test_the_check_validates_its_selection(self):
        bad = [
            {'session_id': 'example', 'track_ids': []},
            {'session_id': 'example', 'track_ids': ['404']},
            {'session_id': 'example', 'track_ids': ['1', '1']},
            {'session_id': 'example', 'track_ids': '1'},
            {'session_id': 'example', 'track_ids': ['1'], 'include_synced': 'yes'},
            {'session_id': 'example', 'track_ids': [str(i) for i in range(audio_grid_check.MAX_TRACKS + 1)]},
        ]
        for body in bad:
            with self.subTest(body=str(body)[:60]):
                self.assertEqual(
                    self.client.post('/api/audio-grid/check', json=body, headers=self.headers).status_code, 400
                )
        self.assertFalse(audio_grid_check.RUNNING.locked())

    def test_one_check_or_download_at_a_time(self):
        with audio_grid_check.RUNNING:
            response = self.client.post(
                '/api/audio-grid/check', json={'session_id': 'example', 'track_ids': ['1']}, headers=self.headers
            )
            self.assertEqual(response.status_code, 409)
            self.assertEqual(self.download().status_code, 409)
            response = self.client.post('/api/audio-grid/model/remove', json={'confirm': True}, headers=self.headers)
            self.assertEqual(response.status_code, 409)
        self.assertEqual(self.downloads.requests, [])

    def test_the_workspace_mappings_are_used(self):
        Store(self.root / 'workbench-sidecar.sqlite3').set_setting('audio_paths:session:example', [])
        with patch('audio_grid_check.run_workspace_check', return_value=({'tracks_checked': 1}, [])) as run:
            response = self.client.post(
                '/api/audio-grid/check',
                headers=self.headers,
                json={'session_id': 'example', 'track_ids': ['1'], 'include_synced': True},
            )
            self.wait(response.json['job'])
        args, kwargs = run.call_args
        self.assertEqual(list(args[1]), ['1'])
        self.assertEqual(args[2], [])
        self.assertTrue(kwargs['include_synced'])


if __name__ == '__main__':
    unittest.main()

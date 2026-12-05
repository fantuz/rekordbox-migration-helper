"""The preview serves only the authorized local file and releases it on close."""

from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
import os
import time
import json

from flask import Flask, jsonify, request
from werkzeug.wsgi import FileWrapper

from collection_sources import resolve
from playback_preview import PREVIEW_TTL, ROUTE
from track_playback import register
from workbench_store import Store, insert_snapshot, snapshot_record


class PlaybackPreviewTests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        providers = patch('cloud_file_status.provider_context', return_value={})
        providers.start()
        self.addCleanup(providers.stop)
        self.path = self.root / 'audio.wav'
        self.data = bytes(range(256)) * 768
        self.path.write_bytes(self.data)
        app = Flask(__name__)
        app.testing = True

        @app.before_request
        def require_token():
            if request.method == 'POST' and request.headers.get('X-Workbench-Token') != 'fixture':
                return jsonify(error='Token required'), 403

        @app.errorhandler(ValueError)
        def bad(error):
            return jsonify(error=str(error)), 400

        track = {'current_path': str(self.path), 'artist': 'Artist', 'title': 'Title'}
        session = {'id': 'fixture', 'catalog': SimpleNamespace(tracks={'track': track})}
        self.owner = SimpleNamespace(app=app, DATA=self.root, active='fixture', sessions={'fixture': session})
        register(self.owner)
        self.client = app.test_client()
        self.headers = {'X-Workbench-Token': 'fixture', 'Sec-Fetch-Site': 'same-origin'}
        self.source = {'workspace': 'fixture', 'track_id': 'track'}

    def start(self):
        response = self.client.post(ROUTE, json=self.source, headers=self.headers)
        self.assertEqual(response.status_code, 200, response.json)
        self.assertEqual(response.json, {'id': response.json['id'], 'size': len(self.data),
                                        'title': 'Title', 'artist': 'Artist', 'filename': self.path.name, 'cues': []})
        self.assertRegex(response.json['id'], r'^[a-f0-9]{48}$')
        self.assertIn('HttpOnly', response.headers['Set-Cookie'])
        self.assertIn('SameSite=Strict', response.headers['Set-Cookie'])
        self.assertTrue(response.cache_control.no_store)
        return f'{ROUTE}/{response.json["id"]}'

    def test_streams_ranges_with_a_client_bound_grant(self):
        url = self.start()
        self.assertEqual(self.owner.app.test_client().get(url).status_code, 404)
        self.assertEqual(self.client.get(url, headers={'Sec-Fetch-Site': 'same-site'}).status_code, 403)
        self.assertEqual(self.client.get(url, headers={'Origin': 'http://localhost:9'}).status_code, 403)
        self.assertEqual(self.client.get(url, environ_overrides={'REMOTE_ADDR': '192.0.2.1'}).status_code, 400)

        head = self.client.head(url, headers={'Range': 'bytes=0-3'})
        self.assertEqual(head.status_code, 200)
        self.assertEqual(head.content_length, len(self.data))
        self.assertEqual(head.headers['Accept-Ranges'], 'bytes')
        self.assertEqual(head.data, b'')

        partial = self.client.get(url, headers={'Range': 'bytes=100000-100003'}, buffered=True)
        self.assertEqual(partial.status_code, 206)
        self.assertEqual(partial.mimetype, 'audio/wav')
        self.assertEqual(partial.headers['Content-Range'], f'bytes 100000-100003/{len(self.data)}')
        self.assertEqual(partial.headers['Cross-Origin-Resource-Policy'], 'same-origin')
        self.assertTrue(partial.cache_control.no_store)
        self.assertEqual(partial.data, self.data[100000:100004])
        suffix = self.client.get(url, headers={'Range': 'bytes=-8'}, buffered=True)
        self.assertEqual(suffix.status_code, 206)
        self.assertEqual(suffix.data, self.data[-8:])

        invalid = self.client.get(url, headers={'Range': f'bytes={len(self.data)}-'})
        self.assertEqual(invalid.status_code, 416)
        self.assertEqual(invalid.headers['Content-Range'], f'bytes */{len(self.data)}')

    def test_first_small_range_does_not_read_a_full_stream_chunk(self):
        url = self.start()
        sizes = []

        class RecordingWrapper(FileWrapper):
            def __next__(self):
                sizes.append(self.buffer_size)
                return super().__next__()

        with patch('playback_preview.FileWrapper', RecordingWrapper):
            response = self.client.get(url, headers={'Range': 'bytes=0-1'}, buffered=True)
        self.assertEqual(response.status_code, 206)
        self.assertEqual(response.data, self.data[:2])
        self.assertEqual(sizes, [2])

    def test_first_saved_source_is_reused_and_archival_revokes_new_playback(self):
        store = Store(self.root / 'workbench-sidecar.sqlite3')
        payload = {'scope_key': 'fixture', 'tracks': [{'id': 'track', 'current_path': str(self.path),
                                                      'title': 'Café', 'artist': 'Artist',
                                                      'cues': [{'kind': 1, 'in_ms': 750, 'label': 'Private cue label'}]}]}
        identity = store.save_snapshot(payload, 'Saved playback')['id']
        source = {'snapshot': identity, 'track_id': 'track'}
        hydrate = Store.snapshot
        with patch.object(Store, 'snapshot', autospec=True, side_effect=hydrate) as load:
            availability = self.client.post('/api/playback/availability',
                                            json={'snapshot': identity, 'track_ids': ['track']},
                                            headers=self.headers)
            self.assertEqual(availability.json['tracks'], {'track': True})
            preview = self.client.post(ROUTE, json=source, headers=self.headers)
            self.assertEqual(preview.json['title'], 'Café')
            self.assertEqual(preview.json['cues'], [{'seconds': 0.75, 'kind': 'hot', 'letter': 'A',
                                                     'name': 'Private cue label'}])
            with patch('track_playback.open_audio') as open_audio:
                opened = self.client.post('/api/playback/open', json=source, headers=self.headers)
            self.assertEqual(opened.status_code, 200)
            open_audio.assert_called_once_with(self.path.resolve())
            self.assertEqual(load.call_count, 1)

            payload['tracks'][0]['title'] = 'Édition'
            payload['tracks'][0]['cues'][0]['in_ms'] = 1250
            with store.connection() as db:
                db.execute('DELETE FROM snapshots WHERE id=?', (identity,))
                insert_snapshot(db, snapshot_record(payload, 'Updated saved playback', identity))
            updated = self.client.post(ROUTE, json=source, headers=self.headers)
            self.assertEqual(updated.json['title'], 'Édition')
            self.assertEqual(updated.json['cues'], [{'seconds': 1.25, 'kind': 'hot', 'letter': 'A',
                                                     'name': 'Private cue label'}])
            self.assertEqual(load.call_count, 2)
            with store.connection() as db:
                db.execute('DELETE FROM snapshots WHERE id=?', (identity,))
            self.assertEqual(self.client.post(ROUTE, json=source, headers=self.headers).status_code, 400)
            self.assertEqual(load.call_count, 2)

    def test_capture_cache_follows_selected_data_file_and_requires_the_report(self):
        capture = self.root / 'analyzers' / ('c' * 32)
        capture.mkdir(parents=True)
        report = capture / 'report.json'
        report.write_text('{}', encoding='utf-8')
        payload = {'tracks': [{'id': 'track', 'current_path': str(self.path), 'title': 'Captured'}]}
        (capture / 'metadata.json').write_text(json.dumps(payload), encoding='utf-8')
        source = {'snapshot': 'capture:' + capture.name, 'track_id': 'track'}
        with patch('collection_sources.resolve', wraps=resolve) as load:
            for _ in range(2):
                preview = self.client.post(ROUTE, json=source, headers=self.headers)
                self.assertEqual(preview.json['title'], 'Captured')
                self.assertEqual(preview.json['cues'], [])
            self.assertEqual(load.call_count, 1)
            payload['tracks'][0]['title'] = 'More detailed capture'
            payload['tracks'][0]['cues'] = [{'kind': 0, 'in_ms': 500, 'out_ms': 750, 'uuid': 'Private ID'}]
            (capture / 'comparison.json').write_text(json.dumps(payload), encoding='utf-8')
            updated = self.client.post(ROUTE, json=source, headers=self.headers)
            self.assertEqual(updated.json['title'], 'More detailed capture')
            self.assertEqual(updated.json['cues'], [{'seconds': 0.5, 'kind': 'memory', 'end': 0.75}])
            self.assertEqual(load.call_count, 2)
            report.unlink()
            self.assertEqual(self.client.post(ROUTE, json=source, headers=self.headers).status_code, 400)
            self.assertEqual(load.call_count, 2)

    def test_workspace_preview_sends_bounded_cue_details_without_identifiers(self):
        catalog = self.owner.sessions['fixture']['catalog']
        catalog.cues = {'track': [
            {'Kind': 3, 'InMsec': 750, 'OutMsec': 1000, 'Comment': 'Private hot label', 'ID': 'private-1'},
            {'Kind': 0, 'InMsec': 0, 'Comment': 'Private memory label'},
            {'Kind': 3, 'InMsec': 750},
            {'Kind': 4, 'InMsec': 1250},
            {'Kind': 0, 'InMsec': -10},
            {'Kind': 0, 'InMsec': float('nan')},
            {'Kind': 1, 'InMsec': True},
            {'Kind': 1, 'InMsec': None},
        ]}
        response = self.client.post(ROUTE, json=self.source, headers=self.headers)
        self.assertEqual(response.status_code, 200, response.json)
        self.assertEqual(response.json['cues'], [{'seconds': 0, 'kind': 'memory', 'name': 'Private memory label'},
                                                 {'seconds': 0.75, 'kind': 'hot', 'letter': 'C', 'end': 1,
                                                  'name': 'Private hot label'},
                                                 {'seconds': 1.25, 'kind': 'cue'}])
        self.assertNotIn('private-1', response.get_data(as_text=True))

    def test_revokes_active_stream_on_close(self):
        url = self.start()
        self.assertEqual(self.client.post(url + '/close', json={}).status_code, 403)
        response = self.client.get(url, buffered=False)
        with response:
            head = next(response.response)
            self.assertEqual(head, self.data[:64 * 1024])
            self.assertEqual(self.client.post(url + '/close', json={}, headers=self.headers).status_code, 204)
            self.assertEqual(list(response.response), [])
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_rejects_expired_and_stale_workspace_grants(self):
        url = self.start()
        with patch('playback_preview.time.monotonic', return_value=time.monotonic() + PREVIEW_TTL + 1):
            self.assertEqual(self.client.get(url).status_code, 404)
        url = self.start()
        self.owner.active = 'other'
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_replacement_does_not_get_streamed(self):
        url = self.start()
        old = self.path.stat()
        replacement = self.root / 'replacement.wav'
        replacement.write_bytes(b'x' * len(self.data))
        os.utime(replacement, ns=(old.st_atime_ns, old.st_mtime_ns))
        replacement.replace(self.path)
        response = self.client.get(url)
        self.assertEqual(response.status_code, 404)
        self.assertNotIn(str(self.path).encode(), response.data)

    def test_only_recorded_local_audio_can_be_authorized(self):
        self.assertEqual(self.client.post(ROUTE, json=self.source).status_code, 403)
        response = self.client.post(ROUTE, json={**self.source, 'track_id': 'other', 'path': str(self.path)},
                                    headers=self.headers)
        self.assertEqual(response.status_code, 400)
        with patch('track_playback.inspect_audio_details', return_value={'path': self.path, 'playback_cloud': True}):
            self.assertEqual(self.client.post(ROUTE, json=self.source, headers=self.headers).status_code, 400)
        with patch('playback_preview.cloud_placeholder', return_value=True):
            self.assertEqual(self.client.post(ROUTE, json=self.source, headers=self.headers).status_code, 400)

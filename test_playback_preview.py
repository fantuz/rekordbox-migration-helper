"""The preview serves only the authorized local file and releases it on close."""

from base64 import b64decode
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import patch
import os
import struct
import threading
import time
import json
import shutil
import sys

from flask import Flask, jsonify, request
from werkzeug.wsgi import FileWrapper
import subprocess
import wave
from io import BytesIO

import ffmpeg_decoder

from collection_sources import frozen
from playback_preview import COOKIE_NAME, PREVIEW_TTL, ROUTE, PlaybackPreviews, PreviewGrant, file_fingerprint
from preview_formats import PcmLayout
from test_ffmpeg_decoder import FakeProcess
from track_playback import register
from workbench_store import Store, insert_snapshot, snapshot_record
from test_preview_formats import aiff, mp4, view


REAL_PROBE, REAL_SPAWN = ffmpeg_decoder.probe, ffmpeg_decoder.spawn


class PlaybackPreviewTests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        providers = patch('cloud_file_status.provider_context', return_value={})
        providers.start()
        self.addCleanup(providers.stop)
        # These tests describe a computer without FFmpeg, as in 1.3.20; FFmpegPreviewTests installs one.
        decoder = patch('ffmpeg_decoder.locate', return_value=self.ffmpeg())
        decoder.start()
        self.addCleanup(decoder.stop)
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

    def ffmpeg(self):
        return None

    def start(self):
        response = self.client.post(ROUTE, json=self.source, headers=self.headers)
        self.assertEqual(response.status_code, 200, response.json)
        self.assertEqual(response.json, {'id': response.json['id'], 'size': len(self.data),
                                        'title': 'Title', 'artist': 'Artist', 'filename': self.path.name, 'cues': [],
                                        'codec': None, 'media_type': 'audio/wav', 'content': 'unknown',
                                        'content_format': None, 'recorded_length': None})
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

    def use(self, name, data):
        path = self.root / name
        path.write_bytes(data)
        self.owner.sessions['fixture']['catalog'].tracks['track']['current_path'] = str(path)
        return path

    def test_aiff_is_served_as_wav_with_ranges_over_the_converted_length(self):
        samples = struct.pack('>40000h', *(index % 2000 - 1000 for index in range(40000)))
        data = aiff(samples, 2, 16, 20000)
        expected = view(data).read()
        self.use('Tone.aiff', data)
        grant = self.client.post(ROUTE, json=self.source, headers=self.headers)
        self.assertEqual((grant.json['size'], grant.json['codec'], grant.json['media_type']),
                         (len(expected), 'pcm', 'audio/wav'))
        url = f'{ROUTE}/{grant.json["id"]}'

        head = self.client.head(url)
        self.assertEqual((head.status_code, head.mimetype, head.content_length), (200, 'audio/wav', len(expected)))
        whole = self.client.get(url, buffered=True)
        self.assertEqual((whole.mimetype, whole.content_length), ('audio/wav', len(expected)))
        self.assertEqual(whole.data, expected)
        for first, last in ((40, 47), (43, 44), (101, 70000), (len(expected) - 3, len(expected) - 1)):
            part = self.client.get(url, headers={'Range': f'bytes={first}-{last}'}, buffered=True)
            self.assertEqual(part.status_code, 206)
            self.assertEqual(part.headers['Content-Range'], f'bytes {first}-{last}/{len(expected)}')
            self.assertEqual(part.data, expected[first : last + 1])
        invalid = self.client.get(url, headers={'Range': f'bytes={len(expected)}-'})
        self.assertEqual(invalid.status_code, 416)
        self.assertEqual(invalid.headers['Content-Range'], f'bytes */{len(expected)}')
        peaks = self.client.get(url + '/waveform').json['peaks']
        self.assertEqual(len(peaks), 180)
        self.assertTrue(all(0 < level <= 1 for level in peaks))

    def test_grant_names_codecs_and_streams_other_files_unchanged(self):
        good = aiff(struct.pack('>2h', 1, 2), 1, 16, 2)
        rate = good.index(b'COMM') + 16
        huge = good[:rate] + bytes.fromhex('7ffeffffffffffffffff') + good[rate + 10 :]
        cases = (('Lossless.m4a', mp4(b'alac'), 'alac', 'audio/mp4; codecs="alac"', 'audio/mp4'),
                 ('Lossy.m4a', mp4(b'mp4a'), 'aac', 'audio/mp4; codecs="mp4a.40.2"', 'audio/mp4'),
                 ('Windows.wma', bytes.fromhex('3026b2758e66cf11a6d900aa0062ce6c') + b'\0' * 64, 'wma',
                  'audio/x-ms-wma', 'audio/x-ms-wma'),
                 ('Compressed.aifc', aiff(b'\0' * 68, 1, 16, 128, compression=b'ima4'), 'aifc', 'audio/aiff', 'audio/aiff'),
                 ('Huge rate.aiff', huge, None, 'audio/aiff', 'audio/aiff'))
        for name, data, codec, media_type, served in cases:
            with self.subTest(name):
                self.use(name, data)
                grant = self.client.post(ROUTE, json=self.source, headers=self.headers)
                self.assertEqual((grant.json['size'], grant.json['codec'], grant.json['media_type']),
                                 (len(data), codec, media_type))
                stream = self.client.get(f'{ROUTE}/{grant.json["id"]}', buffered=True)
                self.assertEqual((stream.mimetype, stream.data), (served, data))

    def test_grant_says_what_the_file_holds_and_its_recorded_length(self):
        # #280: when the browser cannot decode a file, the player names the cause.
        # An empty file never gets a grant: it is not playable audio (see test_track_playback).
        cases = (('Wrapped.mp3', b'\x00\x00\x00\x20ftypM4A ' + b'\0' * 64, 'other', 'MP4/AAC'),
                 ('Real.wav', b'RIFF\x24\x00\x00\x00WAVEfmt ' + b'\0' * 64, 'expected', None))
        for name, data, content, found in cases:
            with self.subTest(name):
                self.use(name, data)
                grant = self.client.post(ROUTE, json=self.source, headers=self.headers)
                self.assertEqual(grant.status_code, 200, grant.json)
                self.assertEqual((grant.json['content'], grant.json['content_format']), (content, found))
        self.owner.sessions['fixture']['catalog'].tracks['track']['duration'] = 0
        grant = self.client.post(ROUTE, json=self.source, headers=self.headers)
        self.assertEqual(grant.json['recorded_length'], 0)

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

    def test_large_saved_availability_uses_the_shared_library_and_builds_the_index_once(self):
        from collection_sources import shared
        from track_playback import index_saved_playback
        store = Store(self.root / 'workbench-sidecar.sqlite3')
        count = 100_001
        payload = {'scope_key': 'large-fixture',
                   'tracks': [{'id': str(index)} for index in range(count - 1)]}
        row = {'id': str(count - 1), 'current_path': str(self.path), 'title': 'Last track'}
        payload['tracks'].append(row)
        identity = store.save_snapshot(payload, 'Beyond the former playback cap')['id']
        hydrate = Store.snapshot
        with (patch.object(Store, 'snapshot', autospec=True, side_effect=hydrate) as load,
              patch('track_playback.index_saved_playback', wraps=index_saved_playback) as build):
            source = 'snapshot:' + identity
            library = shared(self.owner, source)
            for _ in range(2):
                response = self.client.post('/api/playback/availability',
                    json={'source':source,'track_ids':[row['id']]}, headers=self.headers)
                self.assertEqual(response.json['tracks'], {row['id']: True})
            self.assertEqual(load.call_count, 1)
            self.assertEqual(build.call_count, 1)
            scope, index = shared(self.owner, source, derive=('playback-track-index', index_saved_playback))
            self.assertEqual(scope, 'large-fixture')
            self.assertIs(index[row['id']], library['tracks'][-1])
            self.assertEqual(len(index), count)
            with self.assertRaises(TypeError):
                index['other'] = row

    def test_capture_cache_follows_selected_data_file_and_requires_the_report(self):
        capture = self.root / 'analyzers' / ('c' * 32)
        capture.mkdir(parents=True)
        report = capture / 'report.json'
        report.write_text('{}', encoding='utf-8')
        payload = {'tracks': [{'id': 'track', 'current_path': str(self.path), 'title': 'Captured'}]}
        (capture / 'metadata.json').write_text(json.dumps(payload), encoding='utf-8')
        source = {'snapshot': 'capture:' + capture.name, 'track_id': 'track'}
        with patch('collection_sources.frozen', wraps=frozen) as load:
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

    def test_workspace_preview_uses_only_same_track_paired_xml_colour(self):
        catalog = self.owner.sessions['fixture']['catalog']
        catalog.cues = {'track': [
            {'Kind': 3, 'InMsec': 750, 'Comment': 'Native label', 'Color': 0x0000ff},
            {'Kind': 1, 'InMsec': 750, 'ColorTableIndex': 1},
        ]}
        track = catalog.tracks['track']
        mark = {'Type': '0', 'Num': '2', 'Start': '0.750', 'Red': '255', 'Green': '0', 'Blue': '0'}
        catalog.tracks['other'] = {**track, 'october_xml': True, 'xml_marks': [mark]}
        track['xml_marks'] = [mark]

        unpaired = self.client.post(ROUTE, json=self.source, headers=self.headers)
        self.assertEqual(unpaired.status_code, 200, unpaired.json)
        # Unpaired, only the palette index gives a colour (#231); djmdCue.Color is never read.
        self.assertEqual([cue.get('color') for cue in unpaired.json['cues']], ['#305aff', None])

        track['october_xml'] = True
        paired = self.client.post(ROUTE, json=self.source, headers=self.headers)
        self.assertEqual(paired.status_code, 200, paired.json)
        self.assertEqual(paired.json['cues'], [
            {'seconds': 0.75, 'kind': 'hot', 'letter': 'A', 'color': '#305aff'},
            {'seconds': 0.75, 'kind': 'hot', 'letter': 'C', 'name': 'Native label', 'color': '#ff0000'},
        ])
        self.assertNotIn('color', catalog.cues['track'][0])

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

    def test_without_ffmpeg_grants_and_routes_are_those_of_1_3_20(self):
        cases = (('Lossless.m4a', mp4(b'alac')), ('Windows.wma', bytes.fromhex('3026b2758e66cf11a6d900aa0062ce6c') + b'\0' * 64),
                 ('Compressed.aifc', aiff(b'\0' * 68, 1, 16, 128, compression=b'ima4')), ('audio.wav', self.data))
        for name, data in cases:
            with self.subTest(name):
                self.use(name, data)
                grant = self.client.post(ROUTE, json=self.source, headers=self.headers)
                self.assertEqual(set(grant.json), {'id', 'title', 'artist', 'filename', 'size', 'codec', 'media_type', 'cues',
                                                   'content', 'content_format', 'recorded_length'})
                url = f'{ROUTE}/{grant.json["id"]}'
                self.assertEqual(self.client.get(url + '/decoded').status_code, 404)
                self.assertEqual(self.client.head(url + '/decoded').status_code, 404)
                self.assertEqual(self.client.get(url + '/decoded/waveform').status_code, 404)
                self.assertEqual(self.client.get(url + '/waveform').json, {'peaks': []} if name != 'audio.wav' else
                                 self.client.get(url + '/waveform').json)


class DecodedStreamTests(TestCase):
    """The decoded routes with a stand-in FFmpeg, on every system: slots, superseded streams and the Windows check."""

    use = PlaybackPreviewTests.use

    def ffmpeg(self):
        return ffmpeg_decoder.Tools('ffmpeg', 'ffprobe', True)

    def setUp(self):
        FakeProcess.instances = []
        self.layout = PcmLayout(2, 8000, 2, 80000, 0, False, False)
        self.pcm = bytes(range(256)) * (80000 * 4 // 256)
        for target, value in (('ffmpeg_decoder.MAX_PROCESSES', 1), ('playback_preview.DECODE_WAIT', 0)):
            patcher = patch(target, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        PlaybackPreviewTests.setUp(self)
        for target, options in (
            ('ffmpeg_decoder.probe', {'return_value': self.layout}),
            ('ffmpeg_decoder.spawn', {'side_effect': self.spawn}),
        ):
            patcher = patch(target, **options)
            patcher.start()
            self.addCleanup(patcher.stop)

    def spawn(self, command, keep):
        frame = round(float(command[command.index('-ss') + 1]) * 8000) if '-ss' in command else 0
        process = FakeProcess(self.pcm[frame * 4 :], stall=True)
        self.addCleanup(lambda: process.poll() is None and process.terminate())
        return process

    def grant(self):
        response = self.client.post(ROUTE, json=self.source, headers=self.headers)
        self.assertEqual(response.json.get('decoder'), 'ffmpeg')
        return f'{ROUTE}/{response.json["id"]}'

    def counted_client(self, url):
        # Flask's client is not thread-safe. Bind the same proof to an independent client.
        proof = self.client.get_cookie(COOKIE_NAME, path=url)
        client = self.owner.app.test_client()
        client.set_cookie(COOKIE_NAME, proof.value, path=url)
        return client

    def test_counted_timeout_is_retryable_and_success_is_reused_until_file_changes(self):
        path = self.use('Mix.mp3', b'fixture')
        with patch('ffmpeg_decoder.probe', side_effect=[
            ffmpeg_decoder.PacketProbeIncomplete('too slow'), self.layout, self.layout,
        ]) as probe:
            grant = self.grant()
            self.assertEqual(self.client.head(grant + '/decoded').status_code, 503)
            self.assertEqual(self.client.head(grant + '/decoded').status_code, 200)
            self.assertEqual(self.client.post(grant + '/close', json={}, headers=self.headers).status_code, 204)
            grant = self.grant()
            self.assertEqual(self.client.head(grant + '/decoded').status_code, 200)
            self.assertEqual(probe.call_count, 2)
            path.write_bytes(b'changed file')
            grant = self.grant()
            self.assertEqual(self.client.head(grant + '/decoded').status_code, 200)
            self.assertEqual(probe.call_count, 3)

    def test_concurrent_counted_requests_share_one_probe(self):
        self.use('Mix.mp3', b'fixture')
        first, second = self.grant(), self.grant()
        clients = [self.counted_client(url) for url in (first, second)]
        active, ready, joined = (threading.Event() for _ in range(3))
        responses = []
        class Flight(threading.Event):
            def wait(self, *args, **kwargs):
                joined.set()
                return super().wait(*args, **kwargs)

        def scan(*args, **kwargs):
            active.set()
            self.assertTrue(ready.wait(2))
            return self.layout

        with patch('ffmpeg_decoder.probe', side_effect=scan) as probe, patch('playback_preview.Event', Flight):
            threads = [threading.Thread(target=lambda c=c, u=u: responses.append(c.head(u + '/decoded').status_code))
                       for c, u in zip(clients, (first, second))]
            threads[0].start()
            try:
                self.assertTrue(active.wait(2))
                threads[1].start()
                self.assertTrue(joined.wait(2))
            finally:
                ready.set()
                for thread in threads:
                    if thread.ident is not None:
                        thread.join(3)
            self.assertEqual(responses, [200, 200])
            self.assertEqual(probe.call_count, 1)

    def test_close_counted_probe_stops_child_and_frees_slot(self):
        self.use('Mix.mp3', b'fixture')
        grant = self.grant()
        self.use('Other.mp3', b'other fixture')
        other = self.grant()
        client = self.counted_client(grant)
        started = threading.Event()
        children = []
        result = {}
        audio = b'{"streams":[{"codec_type":"audio","sample_rate":"8000","channels":2,"time_base":"1/8000"}]}'

        def spawn(command, keep):
            child = REAL_SPAWN(command, keep)
            children.append(child)
            started.set()
            return child

        with (patch('ffmpeg_decoder.probe', side_effect=REAL_PROBE),
              patch('ffmpeg_decoder.ffprobe', return_value=audio),
              patch('ffmpeg_decoder.probe_command', return_value=([sys.executable, '-c', 'import time; time.sleep(30)'], ())),
              patch('ffmpeg_decoder.spawn', side_effect=spawn)):
            thread = threading.Thread(target=lambda: result.update(response=client.head(grant + '/decoded')), daemon=True)
            thread.start()
            try:
                self.assertTrue(started.wait(3))
                self.assertEqual(self.client.head(other + '/decoded').status_code, 503)
                self.assertEqual(self.client.post(grant + '/close', json={}, headers=self.headers).status_code, 204)
                thread.join(2)
                self.assertFalse(thread.is_alive())
                self.assertIsNotNone(children[0].poll())
                self.assertEqual(result['response'].status_code, 404)
            finally:
                for child in children:
                    if child.poll() is None:
                        child.kill()
                thread.join(3)
        self.assertEqual(self.client.head(other + '/decoded').status_code, 200)

    def test_a_new_stream_of_the_same_grant_takes_over_the_decode_slot(self):
        # A browser plays one stream per grant. While seeking, a superseded request can hold its slot until the
        # server notices the client left; the newest request of the grant must not wait for that.
        url = self.grant() + '/decoded'
        first = self.client.get(url, buffered=False)
        self.assertEqual(first.status_code, 200)
        next(first.response)
        self.assertEqual(len(FakeProcess.instances), 1)
        again = self.client.get(url, headers={'Range': 'bytes=160044-160047'}, buffered=True)
        self.assertEqual(again.status_code, 206)
        self.assertEqual(again.data, self.pcm[160000:160004])
        self.assertIsNotNone(FakeProcess.instances[0].poll())
        first.close()
        # Another grant still finds the slot taken by a stream it does not own.
        held = self.client.get(url, buffered=False)
        next(held.response)
        other = self.grant() + '/decoded'
        self.assertEqual(self.client.get(other).status_code, 503)
        self.assertEqual(self.client.head(other).status_code, 200)
        held.close()
        self.assertEqual(self.client.get(other, headers={'Range': 'bytes=0-47'}).status_code, 206)

    def test_superseded_streams_give_back_their_read_slots_and_send_nothing_more(self):
        # A browser may keep a superseded connection open without reading it, so its server thread can stay
        # blocked. Stopping its stream must free both its FFmpeg slot and its read slot, or a drag across the
        # seek bar uses up the eight read slots and the next request gets 503.
        url = self.grant() + '/decoded'
        responses = []
        for index in range(12):
            response = self.client.get(url, headers={'Range': f'bytes={44 + index * 4000}-'}, buffered=False)
            self.assertEqual(response.status_code, 206, index)
            responses.append(response)
        self.assertEqual(self.client.head(url).status_code, 200)
        for index, response in enumerate(responses[:-1]):
            # A stopped stream ends after the chunk the test client already took: no silence follows.
            first = (index * 4000) // 4 * 4
            self.assertEqual(b''.join(response.response), self.pcm[first : first + 64 * 1024])
            response.close()
        self.assertEqual(len(next(responses[-1].response)), 64 * 1024)
        responses[-1].close()

    def test_closing_the_preview_ends_its_waveform_and_frees_the_slot(self):
        # Skipping through long mixes: the page closes each track's preview, and the waveform FFmpeg was still
        # sampling for it must not keep the only decode slot from the next track's stream.
        long = PcmLayout(2, 8000, 2, 8000 * 3600, 0, False, False)
        size = ffmpeg_decoder.SAMPLE_SECONDS * ffmpeg_decoder.WAVEFORM_RATE * 2

        def window(command, keep):
            return FakeProcess(b'\1\0' * size, delay=0.1)

        url = self.grant()
        result = {}
        reader = self.counted_client(url)
        with patch('ffmpeg_decoder.probe', return_value=long), patch('ffmpeg_decoder.spawn', side_effect=window):
            waiting = threading.Thread(target=lambda: result.update(response=reader.get(url + '/decoded/waveform')))
            waiting.start()
            deadline = time.monotonic() + 5
            while len(FakeProcess.instances) < 2 and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertEqual(self.client.post(url + '/close', json={}, headers=self.headers).status_code, 204)
            closed = time.monotonic()
            waiting.join(5)
            self.assertLess(time.monotonic() - closed, 1)
        self.assertEqual(result['response'].json, {'peaks': []})
        self.assertLess(len(FakeProcess.instances), ffmpeg_decoder.SAMPLES)
        self.assertTrue(all(process.poll() is not None for process in FakeProcess.instances))
        # The only slot is free for the next track at once.
        other = self.grant() + '/decoded'
        self.assertEqual(self.client.get(other, headers={'Range': 'bytes=0-47'}).status_code, 206)

    def test_the_windows_check_follows_the_verified_file(self):
        preview = PlaybackPreviews(lambda: None, lambda workspace: True)
        path = self.use('Track.wma', b'w' * 4096)
        grant = PreviewGrant(path, file_fingerprint(path.lstat()), None, time.monotonic() + 60)
        with patch('playback_preview.os.name', 'posix'):
            self.assertIsNone(preview.identity_check(grant))
        with patch('playback_preview.os.name', 'nt'):
            check = preview.identity_check(grant)
        self.assertIsNotNone(check)
        check()
        replacement = self.root / 'replacement.wma'
        replacement.write_bytes(b'x' * 4096)
        replacement.replace(path)
        with self.assertRaises(OSError):
            check()

    def test_a_failed_windows_check_ends_the_stream_and_its_waveform(self):
        def changed():
            raise OSError('Audio file changed')

        url = self.grant() + '/decoded'
        with patch('playback_preview.PlaybackPreviews.identity_check', return_value=changed):
            self.assertEqual(self.client.get(url + '/waveform').json, {'peaks': []})
            self.assertTrue(all(process.poll() is not None for process in FakeProcess.instances))
            # The first audio bytes are never sent: the response fails (the server then closes the connection).
            with self.assertRaises(OSError):
                self.client.get(url, headers={'Range': 'bytes=44-'}, buffered=False)
        self.assertTrue(FakeProcess.instances)
        self.assertTrue(all(process.poll() is not None for process in FakeProcess.instances))
        # The slot is free again.
        self.assertEqual(self.client.get(url, headers={'Range': 'bytes=0-47'}).status_code, 206)


REAL_FFMPEG = ffmpeg_decoder.locate()
ffmpeg_decoder.reset()


def generate(path, codec, *, rate=44100, channels=2, seconds=3):
    """A synthetic tone, quiet in its first half and loud in its second, encoded by the real FFmpeg."""
    tone = (f'aevalsrc=0.05*sin(2*PI*220*t)*lt(t\\,{seconds / 2})+0.6*sin(2*PI*220*t)*gte(t\\,{seconds / 2})'
            f':s={rate}:d={seconds}')
    subprocess.run([REAL_FFMPEG.ffmpeg, '-nostdin', '-hide_banner', '-loglevel', 'error', '-y', '-f', 'lavfi',
                    '-i', tone, '-ac', str(channels), '-c:a', codec, str(path)], check=True, timeout=60)
    return path.read_bytes()


@skipUnless(REAL_FFMPEG, 'FFmpeg is not installed on this computer')
class FFmpegPreviewTests(TestCase):
    setUp = PlaybackPreviewTests.setUp
    use = PlaybackPreviewTests.use

    def ffmpeg(self):
        return REAL_FFMPEG

    def watch_processes(self):
        processes = []
        real = ffmpeg_decoder.spawn

        def spawn(command, keep):
            process = real(command, keep)
            processes.append(process)
            return process

        patcher = patch('ffmpeg_decoder.spawn', side_effect=spawn)
        patcher.start()
        self.addCleanup(patcher.stop)
        return processes

    def ended(self, processes):
        deadline = time.monotonic() + 5
        while any(process.poll() is None for process in processes) and time.monotonic() < deadline:
            time.sleep(0.02)
        return all(process.poll() is not None for process in processes)

    def test_a_path_with_spaces_and_non_ascii_characters_is_decoded(self):
        # #202: Windows passes FFmpeg a path ("file:<path>"), POSIX a descriptor; both must reach the file.
        folder = self.root / 'Música nueva' / 'Grüße · 日本 🎧'
        folder.mkdir(parents=True)
        original = generate(folder / 'Lossless track (live).m4a', 'alac', rate=22050, channels=1)
        path = self.use('Música nueva/Grüße · 日本 🎧/Lossless track (live).m4a', original)
        self.assertEqual(path.read_bytes(), original)
        grant = self.client.post(ROUTE, json=self.source, headers=self.headers).json
        self.assertEqual((grant['codec'], grant['decoder']), ('alac', 'ffmpeg'))
        decoded = self.client.get(f'{ROUTE}/{grant["id"]}/decoded', buffered=True)
        self.assertEqual(decoded.status_code, 200)
        with wave.open(BytesIO(decoded.data)) as reader:
            self.assertAlmostEqual(reader.getnframes() / 22050, 3, delta=0.05)

    def test_named_codecs_are_decoded_to_exact_wav_with_ranges_seeks_and_a_waveform(self):
        # How far, in sample values, a seek may differ from decoding from the start: none for ALAC, and none for
        # WMA, whose seek starts FFmpeg at the beginning because ASF timestamps land up to 0.1 s away; for IMA
        # ADPCM the decoder state differs a little, far below the 1,200 that one sample of misalignment of
        # this loud 220 Hz tone would make.
        cases = (('Lossless.m4a', 'alac', 'alac', 44100, 2, 0),
                 ('Windows.wma', 'wmav2', 'wma', 44100, 2, 0),
                 ('Compressed.aifc', 'adpcm_ima_qt', 'aifc', 22050, 1, 128))
        processes = self.watch_processes()
        for name, encoder, codec, rate, channels, tolerance in cases:
            with self.subTest(name):
                original = generate(self.root / name, encoder, rate=rate, channels=channels)
                self.use(name, original)
                grant = self.client.post(ROUTE, json=self.source, headers=self.headers).json
                self.assertEqual((grant['codec'], grant['decoder'], grant['size']), (codec, 'ffmpeg', len(original)))
                url = f'{ROUTE}/{grant["id"]}/decoded'

                head = self.client.head(url)
                self.assertEqual((head.status_code, head.mimetype), (200, 'audio/wav'))
                self.assertEqual(head.headers['Accept-Ranges'], 'bytes')
                self.assertTrue(head.cache_control.no_store)
                self.assertEqual(head.headers['Cross-Origin-Resource-Policy'], 'same-origin')
                size = head.content_length
                whole = self.client.get(url, buffered=True)
                self.assertEqual((whole.status_code, len(whole.data), whole.content_length), (200, size, size))
                with wave.open(BytesIO(whole.data)) as reader:
                    self.assertEqual((reader.getnchannels(), reader.getframerate(), reader.getsampwidth()),
                                     (channels, rate, 2))
                    self.assertAlmostEqual(reader.getnframes() / rate, 3, delta=0.05)
                    self.assertEqual(44 + reader.getnframes() * channels * 2, size)
                    samples = reader.readframes(reader.getnframes())
                self.assertGreater(max(abs(value) for value in memoryview(samples).cast('h')), 10000)

                for first, last in ((0, 3), (40, 47), (43, 44), (44, 45)):
                    part = self.client.get(url, headers={'Range': f'bytes={first}-{last}'}, buffered=True)
                    self.assertEqual(part.status_code, 206)
                    self.assertEqual(part.headers['Content-Range'], f'bytes {first}-{last}/{size}')
                    self.assertEqual(part.data, whole.data[first : last + 1])
                # A seek into the second half starts FFmpeg there, at a byte inside a frame.
                first = 44 + int(rate * 2.2) * channels * 2 + 1
                part = self.client.get(url, headers={'Range': f'bytes={first}-'}, buffered=True)
                self.assertEqual((part.status_code, len(part.data)), (206, size - first))
                aligned = channels * 2 - 1
                sought = memoryview(part.data[aligned:]).cast('h')
                expected = memoryview(whole.data[first + aligned :]).cast('h')
                self.assertGreater(max(abs(value) for value in sought[: rate // 2]), 10000)
                self.assertLessEqual(max(abs(a - b) for a, b in zip(sought, expected)), tolerance)
                invalid = self.client.get(url, headers={'Range': f'bytes={size}-'})
                self.assertEqual((invalid.status_code, invalid.headers['Content-Range']), (416, f'bytes */{size}'))

                peaks = self.client.get(url + '/waveform').json['peaks']
                self.assertEqual(len(peaks), 180)
                self.assertGreater(min(peaks[100:170]), 4 * max(peaks[:80]))
                # The stream's own waveform route is unchanged.
                self.assertEqual(self.client.get(f'{ROUTE}/{grant["id"]}/waveform').json, {'peaks': []})
                self.assertTrue(self.ended(processes))
        self.assertTrue(processes)

    def test_other_files_offer_decoding_and_are_probed_when_first_decoded(self):
        original = generate(self.root / 'Tone.flac', 'flac', seconds=2)
        self.use('Tone.flac', original)
        with patch('ffmpeg_decoder.probe', wraps=ffmpeg_decoder.probe) as probe:
            grant = self.client.post(ROUTE, json=self.source, headers=self.headers).json
            self.assertEqual((grant['codec'], grant['decoder'], grant['media_type']), (None, 'ffmpeg', 'audio/flac'))
            probe.assert_not_called()
            url = f'{ROUTE}/{grant["id"]}'
            self.assertEqual(self.client.get(url, buffered=True).data, original)
            probe.assert_not_called()
            self.assertEqual(self.client.head(url + '/decoded').content_length, 44 + 88200 * 4)
            self.assertEqual(self.client.head(url + '/decoded').content_length, 44 + 88200 * 4)
            self.assertEqual(probe.call_count, 1)

    def test_a_variable_bit_rate_mp3_without_a_length_header_is_not_cut(self):
        # Without a Xing header ffprobe estimates the duration from the first frames' bit rate; this file is
        # quiet for ten seconds and then loud, so the estimate falls seconds short of its 20 seconds.
        path = self.root / 'Variable.mp3'
        tone = 'aevalsrc=(0.01+0.6*gte(t\\,10))*sin(2*PI*220*t)*sin(2*PI*3000*t):s=44100:d=20'
        encoded = subprocess.run([REAL_FFMPEG.ffmpeg, '-nostdin', '-hide_banner', '-loglevel', 'error', '-y', '-f',
                                  'lavfi', '-i', tone, '-c:a', 'libmp3lame', '-q:a', '9', '-write_xing', '0',
                                  str(path)], timeout=60)
        if encoded.returncode:
            self.skipTest('This FFmpeg has no MP3 encoder')
        self.use(path.name, path.read_bytes())
        grant = self.client.post(ROUTE, json=self.source, headers=self.headers).json
        whole = self.client.get(f'{ROUTE}/{grant["id"]}/decoded', buffered=True)
        self.assertEqual(whole.status_code, 200)
        with wave.open(BytesIO(whole.data)) as reader:
            self.assertAlmostEqual(reader.getnframes() / 44100, 20, delta=0.1)
            reader.setpos(reader.getnframes() - 44100)
            last_second = memoryview(reader.readframes(22050)).cast('h')
        self.assertGreater(max(abs(value) for value in last_second), 3000)

    def decoded_frames(self, path, rate, channels):
        """How many sample frames FFmpeg itself decodes from the file, at the rate and channels the server uses."""
        output = subprocess.run([REAL_FFMPEG.ffmpeg, '-nostdin', '-hide_banner', '-loglevel', 'error', '-i', str(path),
                                 '-map', '0:a:0', '-ac', str(channels), '-ar', str(rate), '-f', 's16le', 'pipe:1'],
                                stdout=subprocess.PIPE, check=True, timeout=60).stdout
        return len(output) // (2 * channels)

    def test_ordinary_mp3s_with_a_gapless_header_play_at_their_exact_length(self):
        # LAME and FFmpeg write a Xing/LAME header and mark the encoder delay and padding as side data of the
        # first and last packets. Those packets must neither make the file unplayable nor add silence.
        tone = 'aevalsrc=(0.05+0.55*gte(t\\,4))*sin(2*PI*220*t):s=44100:d=6.5'
        for name, options in (('Constant.mp3', ['-b:a', '192k']), ('Variable.mp3', ['-q:a', '2'])):
            with self.subTest(name):
                path = self.root / name
                encoded = subprocess.run([REAL_FFMPEG.ffmpeg, '-nostdin', '-hide_banner', '-loglevel', 'error', '-y',
                                          '-f', 'lavfi', '-i', tone, '-ac', '2', '-c:a', 'libmp3lame', *options,
                                          str(path)], timeout=60)
                if encoded.returncode:
                    self.skipTest('This FFmpeg has no MP3 encoder')
                self.use(name, path.read_bytes())
                grant = self.client.post(ROUTE, json=self.source, headers=self.headers).json
                self.assertEqual(grant['decoder'], 'ffmpeg')
                url = f'{ROUTE}/{grant["id"]}/decoded'
                frames = self.decoded_frames(path, 44100, 2)
                self.assertAlmostEqual(frames / 44100, 6.5, delta=0.001)
                self.assertEqual(self.client.head(url).content_length, 44 + frames * 4)
                whole = self.client.get(url, buffered=True)
                self.assertEqual(whole.status_code, 200)
                with wave.open(BytesIO(whole.data)) as reader:
                    self.assertEqual(reader.getnframes(), frames)
                    reader.setpos(frames - 4410)
                    last = memoryview(reader.readframes(4410)).cast('h')
                self.assertGreater(max(abs(value) for value in last), 10000)
                # A seek starts FFmpeg at that time. The MP3 decoder starts without the frames before it, so the
                # first tenth of a second or so can be silent or quieter (0.2 seconds in this file); after a
                # quarter of a second, the samples are those of the whole decode, give or take one or two.
                first = 44 + 198450 * 4
                part = self.client.get(url, headers={'Range': f'bytes={first}-'}, buffered=True)
                self.assertEqual((part.status_code, len(part.data)), (206, len(whole.data) - first))
                settled = 11025 * 4
                sought = memoryview(part.data[settled:]).cast('h')
                expected = memoryview(whole.data[first + settled :]).cast('h')
                self.assertLessEqual(max(abs(a - b) for a, b in zip(sought, expected)), 2)
                peaks = self.client.get(url + '/waveform').json['peaks']
                self.assertGreater(min(peaks[115:175]), 4 * max(peaks[:100]))

    def test_a_long_mix_gets_a_sampled_waveform_within_seconds(self):
        # One hour of 8 kHz mono MP3 (about 5 seconds to encode): quiet for the first half hour, then loud.
        path = self.root / 'Mix.mp3'
        tone = 'aevalsrc=(0.05+0.55*gte(t\\,1800))*sin(2*PI*220*t):s=8000:d=3600'
        encoded = subprocess.run([REAL_FFMPEG.ffmpeg, '-nostdin', '-hide_banner', '-loglevel', 'error', '-y', '-f',
                                  'lavfi', '-i', tone, '-c:a', 'libmp3lame', '-b:a', '32k', str(path)], timeout=120)
        if encoded.returncode:
            self.skipTest('This FFmpeg has no MP3 encoder')
        self.use(path.name, path.read_bytes())
        processes, overlapping, commands = [], [], []
        real = ffmpeg_decoder.spawn

        def spawn(command, keep):
            overlapping.extend(process for process in processes if process.poll() is None)
            process = real(command, keep)
            processes.append(process)
            commands.append(command)
            return process

        grant = self.client.post(ROUTE, json=self.source, headers=self.headers).json
        url = f'{ROUTE}/{grant["id"]}/decoded/waveform'
        with patch('ffmpeg_decoder.spawn', side_effect=spawn):
            started = time.monotonic()
            peaks = self.client.get(url).json['peaks']
            elapsed = time.monotonic() - started
            half = ffmpeg_decoder.SAMPLES // 2
            self.assertEqual(len(peaks), ffmpeg_decoder.SAMPLES)
            self.assertGreater(min(peaks[half:]), 4 * max(peaks[:half]))
            self.assertLess(elapsed, ffmpeg_decoder.WAVEFORM_TIMEOUT)
            # One FFmpeg at a time, each stopped before the next starts.
            self.assertEqual((len(processes), overlapping), (ffmpeg_decoder.SAMPLES + 1, []))
            self.assertEqual(commands[0][0], REAL_FFMPEG.ffprobe)
            self.assertEqual([command[0] for command in commands[1:]], [REAL_FFMPEG.ffmpeg] * ffmpeg_decoder.SAMPLES)
            self.assertTrue(self.ended(processes))
            # The levels are kept for the file.
            self.assertEqual(self.client.get(url).json['peaks'], peaks)
            self.assertEqual(len(processes), ffmpeg_decoder.SAMPLES + 1)

    def test_the_sampled_waveform_of_a_long_variable_bit_rate_mp3_without_a_header_is_in_place(self):
        # Three hours of 8 kHz VBR MP3 without a Xing header, after an ID3v2 tag: a 20-minute part, quiet for its
        # first 10 minutes, nine times over. Seeking by the bit rate (FFmpeg's fast seek) put the first loud bar of
        # one such part at 27 instead of 30; an exact seek reads the file from the start up to each window. Each
        # window starts FFmpeg at the byte position of a packet that the length count listed.
        part = self.root / 'Part.mp3'
        tone = 'aevalsrc=(0.05+0.55*gte(t\\,600))*sin(2*PI*220*t):s=8000:d=1200'
        encoded = subprocess.run([REAL_FFMPEG.ffmpeg, '-nostdin', '-hide_banner', '-loglevel', 'error', '-y', '-f',
                                  'lavfi', '-i', tone, '-c:a', 'libmp3lame', '-q:a', '6', '-write_xing', '0',
                                  '-id3v2_version', '0', str(part)], timeout=120)
        if encoded.returncode:
            self.skipTest('This FFmpeg has no MP3 encoder')
        title = b'\x00Headerless mix' + b'\x00' * 2000
        frame = b'TIT2' + len(title).to_bytes(4, 'big') + b'\x00\x00' + title
        size = bytes((len(frame) >> shift) & 0x7F for shift in (21, 14, 7, 0))
        path = self.root / 'Headerless.mp3'
        path.write_bytes(b'ID3\x03\x00\x00' + size + frame + part.read_bytes() * 9)
        self.use(path.name, path.read_bytes())
        commands = []
        real = ffmpeg_decoder.spawn

        def spawn(command, keep):
            commands.append(command)
            return real(command, keep)

        grant = self.client.post(ROUTE, json=self.source, headers=self.headers).json
        with patch('ffmpeg_decoder.spawn', side_effect=spawn):
            started = time.monotonic()
            peaks = self.client.get(f'{ROUTE}/{grant["id"]}/decoded/waveform').json['peaks']
            elapsed = time.monotonic() - started
        samples = ffmpeg_decoder.SAMPLES
        self.assertEqual(len(peaks), samples)
        middles = [3 * 3600 * (window + 0.5) / samples % 1200 for window in range(samples)]
        loud = [peak for peak, middle in zip(peaks, middles) if middle >= 600]
        quiet = [peak for peak, middle in zip(peaks, middles) if middle < 600]
        self.assertEqual(len(loud), samples // 2)
        self.assertGreater(min(loud), 4 * max(quiet), peaks)
        self.assertLess(elapsed, ffmpeg_decoder.WAVEFORM_TIMEOUT)
        self.assertEqual(commands[0][0], REAL_FFMPEG.ffprobe)
        windows = commands[1:]
        offsets = [int(command[command.index('-skip_initial_bytes') + 1]) for command in windows]
        self.assertEqual(len(offsets), samples)
        self.assertEqual(offsets, sorted(offsets))
        self.assertGreater(offsets[0], len(frame))
        self.assertFalse(any('-ss' in command for command in windows))

    def test_every_supported_format_is_probed_to_the_length_ffmpeg_decodes(self):
        # (file, encoder options, largest difference in seconds). Opus, WMA and AAC in MP4 report lengths up to
        # a few hundredths of a second from what FFmpeg decodes; the stream pads or cuts the difference.
        cases = (
            ('Constant.mp3', ['-c:a', 'libmp3lame', '-b:a', '320k'], 0),
            ('Variable.mp3', ['-c:a', 'libmp3lame', '-q:a', '2'], 0),
            ('Headerless.mp3', ['-c:a', 'libmp3lame', '-q:a', '6', '-write_xing', '0'], 0),
            ('Stream.aac', ['-c:a', 'aac', '-b:a', '128k'], 0),
            ('Lossless.flac', ['-c:a', 'flac'], 0),
            ('Vorbis.ogg', None, 0),
            ('Opus.opus', ['-c:a', 'libopus'], 0.01),
            ('Opus.ogg', ['-c:a', 'libopus'], 0.01),
            ('Lossless.m4a', ['-c:a', 'alac'], 0),
            ('Advanced.m4a', ['-c:a', 'aac'], 0.02),
            ('Windows.wma', ['-c:a', 'wmav2'], 0.05),
            ('Compressed.aifc', ['-c:a', 'adpcm_ima_qt', '-ar', '22050'], 0),
        )
        tone = 'aevalsrc=0.4*sin(2*PI*220*t):s=44100:d=4.3'
        for name, options, tolerance in cases:
            with self.subTest(name):
                path = self.root / name
                if options is None:
                    # The native bottle need not encode Vorbis to qualify its
                    # decoder. This checked-in fixture is a synthetic stereo
                    # tone from the shared lavfi source, encoded by FFmpeg
                    # 7.1.6 with -ac 2 -c:a libvorbis -fflags +bitexact
                    # -flags:a +bitexact; contains no third-party recordings.
                    fixture = Path(__file__).with_name('test_fixtures') / 'ffmpeg-vorbis.ogg.b64'
                    vorbis = b64decode(b''.join(fixture.read_bytes().split()), validate=True)
                    self.assertEqual(sha256(vorbis).hexdigest(),
                                     '3023afbb6009e9d43afcc5634059570c8e5e761f0e3781358c30af5b037b9e36')
                    path.write_bytes(vorbis)
                else:
                    encoded = subprocess.run([REAL_FFMPEG.ffmpeg, '-nostdin', '-hide_banner', '-loglevel', 'error', '-y',
                                              '-f', 'lavfi', '-i', tone, '-ac', '2', *options, str(path)], timeout=60)
                    if encoded.returncode:
                        # Shown as a skipped subtest, so a missing encoder is not mistaken for a pass.
                        self.skipTest(f'This FFmpeg cannot encode {name}')
                self.use(name, path.read_bytes())
                grant = self.client.post(ROUTE, json=self.source, headers=self.headers).json
                self.assertEqual(grant['decoder'], 'ffmpeg')
                header = self.client.get(f'{ROUTE}/{grant["id"]}/decoded', headers={'Range': 'bytes=0-43'},
                                         buffered=True)
                self.assertEqual(header.status_code, 206)
                with wave.open(BytesIO(header.data)) as reader:
                    rate, channels, frames = reader.getframerate(), reader.getnchannels(), reader.getnframes()
                expected = self.decoded_frames(path, rate, channels)
                self.assertLessEqual(abs(frames - expected), tolerance * rate, (frames, expected))

    def test_a_file_ffmpeg_cannot_read_is_refused(self):
        grant = self.client.post(ROUTE, json=self.source, headers=self.headers).json
        self.assertEqual(grant['decoder'], 'ffmpeg')
        url = f'{ROUTE}/{grant["id"]}/decoded'
        self.assertEqual(self.client.get(url).status_code, 415)
        self.assertEqual(self.client.head(url).status_code, 415)
        self.assertEqual(self.client.get(url + '/waveform').status_code, 415)
        # A named codec that FFmpeg cannot read keeps the 1.3.20 grant, so the page names it at once.
        self.use('Broken.wma', bytes.fromhex('3026b2758e66cf11a6d900aa0062ce6c') + b'\0' * 64)
        grant = self.client.post(ROUTE, json=self.source, headers=self.headers).json
        self.assertEqual(grant['codec'], 'wma')
        self.assertNotIn('decoder', grant)

    def test_decoded_routes_are_authorized_like_the_stream(self):
        self.use('Lossless.m4a', generate(self.root / 'Lossless.m4a', 'alac', seconds=1))
        grant = self.client.post(ROUTE, json=self.source, headers=self.headers).json
        url = f'{ROUTE}/{grant["id"]}/decoded'
        for path in (url, url + '/waveform'):
            self.assertEqual(self.owner.app.test_client().get(path).status_code, 404)
            self.assertEqual(self.client.get(path, headers={'Sec-Fetch-Site': 'cross-site'}).status_code, 403)
            self.assertEqual(self.client.get(path + '?x=1').status_code, 404)
        old = (self.root / 'Lossless.m4a').stat()
        replacement = self.root / 'replacement.m4a'
        replacement.write_bytes(b'x' * old.st_size)
        os.utime(replacement, ns=(old.st_atime_ns, old.st_mtime_ns))
        replacement.replace(self.root / 'Lossless.m4a')
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_closing_the_response_or_the_grant_stops_ffmpeg(self):
        self.use('Lossless.m4a', generate(self.root / 'Lossless.m4a', 'alac', seconds=30))
        processes = self.watch_processes()
        grant = self.client.post(ROUTE, json=self.source, headers=self.headers).json
        url = f'{ROUTE}/{grant["id"]}'
        response = self.client.get(url + '/decoded', buffered=False)
        next(response.response)
        next(response.response)
        self.assertEqual(len(processes), 1)
        response.close()
        self.assertTrue(self.ended(processes))

        response = self.client.get(url + '/decoded', headers={'Range': 'bytes=1000000-'}, buffered=False)
        next(response.response)
        self.assertEqual(len(processes), 2)
        self.assertEqual(self.client.post(url + '/close', json={}, headers=self.headers).status_code, 204)
        self.assertTrue(self.ended(processes))
        self.assertEqual(list(response.response), [])
        response.close()

    def test_concurrent_decodes_are_bounded(self):
        self.use('Lossless.m4a', generate(self.root / 'Lossless.m4a', 'alac', seconds=30))
        processes = self.watch_processes()

        def decoded_url():
            grant = self.client.post(ROUTE, json=self.source, headers=self.headers).json
            return f'{ROUTE}/{grant["id"]}/decoded'

        open_responses = []
        with patch('playback_preview.DECODE_WAIT', 0):
            # One stream for each of three players (grants) holds every slot.
            for _ in range(ffmpeg_decoder.MAX_PROCESSES):
                response = self.client.get(decoded_url(), buffered=False)
                self.assertEqual(response.status_code, 200)
                next(response.response)
                open_responses.append(response)
            url = decoded_url()
            busy = self.client.get(url)
            self.assertEqual(busy.status_code, 503)
            # Header requests start no process.
            self.assertEqual(self.client.head(url).status_code, 200)
            # A seek in the first player stops its previous stream and takes over its slot.
            first = open_responses[0].request.path
            seek = self.client.get(first, headers={'Range': 'bytes=1000000-1000003'}, buffered=True)
            self.assertEqual(seek.status_code, 206)
            self.assertIsNotNone(processes[0].poll())
            open_responses.pop().close()
            again = self.client.get(url, headers={'Range': 'bytes=0-43'}, buffered=True)
            self.assertEqual(again.status_code, 206)
        for response in open_responses:
            response.close()
        self.assertTrue(self.ended(processes))


# Runs static/audition.js in Node with a stand-in page, an audio element that never answers on its own and a
# clock moved by hand, then runs one scenario from SCENARIOS.
AUDITION_HARNESS = r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const [source, scenario] = process.argv.slice(2);

let now = 0;
let nextTimer = 1;
const timers = new Map();
const setTimeout = (callback, delay = 0) => {
  timers.set(nextTimer, {at: now + delay, callback});
  return nextTimer++;
};
const clearTimeout = id => timers.delete(id);
const flush = () => new Promise(resolve => setImmediate(resolve));
async function advance(ms) {
  const end = now + ms;
  for (;;) {
    await flush();
    const due = [...timers].filter(([, timer]) => timer.at <= end).sort((a, b) => a[1].at - b[1].at)[0];
    if (!due) break;
    timers.delete(due[0]);
    now = due[1].at;
    due[1].callback();
  }
  now = end;
  await flush();
}

class Element {
  constructor(id) {
    Object.assign(this, {id, textContent: '', title: '', hidden: false, disabled: false, value: '80', max: '1',
      dataset: {}, attributes: {}, listeners: {}});
    this.style = {setProperty() {}, removeProperty() {}};
  }
  setAttribute(name, value) { this.attributes[name] = String(value); }
  getAttribute(name) { return this.attributes[name] ?? null; }
  removeAttribute(name) { delete this.attributes[name]; }
  toggleAttribute() {}
  addEventListener(type, listener) { (this.listeners[type] ||= []).push(listener); }
  dispatch(type) { for (const listener of this.listeners[type] || []) listener({type, target: this}); }
  querySelectorAll() { return []; }
  replaceChildren() {}
  contains() { return false; }
  getBoundingClientRect() { return {width: 0, height: 0, top: 0, bottom: 0, left: 0, right: 0}; }
  getClientRects() { return []; }
  getContext() { return null; }
  focus() {}
  get parentElement() { return new Element('parent'); }
  replaceWith(node) { elements[this.id] = node; }
}

const players = [];
class Audio extends Element {
  constructor() {
    super('');
    Object.assign(this, {readyState: 0, paused: true, error: null, currentTime: 0, duration: NaN, sources: []});
    players.push(this);
  }
  set src(value) { this.sources.push(value); this.attributes.src = value; this.readyState = 0; }
  get src() { return this.attributes.src || ''; }
  canPlayType(type) { return playable(type); }
  // An engine that neither plays the file nor reports an error: play() never settles.
  play() { this.paused = false; return new Promise(() => {}); }
  pause() { this.paused = true; }
  load() {}
}

let playable = () => 'maybe';
let grant = {};
// The answer to the page's waveform requests. A scenario can hold it back to see the bar while it waits.
let waveformReply = async () => ({peaks: []});
const heads = [];
const elements = {};
for (const name of ['dock', 'audio', 'title', 'artist', 'toggle', 'seek', 'volume', 'time', 'status', 'waveform',
  'waveform-note', 'waveform-measuring', 'waveform-live', 'cues', 'cue-summary', 'external', 'close', 'fallback',
  'cause', 'fallback-open', 'fallback-reveal', 'fallback-retry', 'fallback-ffmpeg', 'fallback-check']) {
  elements['audition-' + name] = new Element('audition-' + name);
}
// As in index.html, the waveform and the notes in its row start hidden.
for (const name of ['waveform', 'waveform-note', 'waveform-measuring', 'fallback', 'cause', 'fallback-retry',
  'fallback-ffmpeg']) elements['audition-' + name].hidden = true;
const root = new Element('root');
const context = {
  document: {
    getElementById: id => elements[id],
    createElement: tag => tag === 'audio' ? new Audio() : new Element(tag),
    documentElement: root, activeElement: null, addEventListener() {}, querySelector: () => null,
    dispatchEvent() { return true; },
  },
  CustomEvent: class { constructor(type, options = {}) { this.type = type; this.detail = options.detail; } },
  I18n: {t: key => key, apply() {}},
  Activity: {responseStatus: () => null},
  api: async (path, options = {}) => {
    if (options.method === 'POST' && path === '/api/playback/preview') return {...grant};
    if (path.endsWith('/waveform')) return waveformReply(path, options);
    return {};
  },
  fetch: async (url, options) => { heads.push([options.method, url]); return {ok: true, status: 200}; },
  notify() {}, setTimeout, clearTimeout, AbortController, getComputedStyle: () => ({getPropertyValue: () => ''}),
  ResizeObserver: class { observe() {} }, requestAnimationFrame() {}, devicePixelRatio: 1,
  addEventListener() {},
};
context.window = context;
vm.createContext(context);
vm.runInContext(fs.readFileSync(source, 'utf8'), context);
const {TrackAudition} = context;
const status = () => elements['audition-status'].textContent;
const player = () => players.at(-1);
const stream = id => '/api/playback/preview/' + id;
const DECODE = 'This browser could not decode the audio. Open it in your default media player.';
// What the waveform row shows: the waveform, the wait, the note that there is none, and what was announced.
const row = () => ({
  waveform: !elements['audition-waveform'].hidden,
  measuring: !elements['audition-waveform-measuring'].hidden,
  note: !elements['audition-waveform-note'].hidden,
  announced: elements['audition-waveform-live'].textContent,
});
// Holds the next waveform answer back until the scenario releases it.
function holdWaveform() {
  let release;
  const held = new Promise(resolve => { release = resolve; });
  waveformReply = () => held;
  return peaks => { release({peaks}); return advance(0); };
}
async function startPlaying(id) {
  const audio = await open(id, {decoder: undefined});
  audio.paused = false;
  audio.dispatch('playing');
  await advance(0);
  return audio;
}
async function open(id, details = {}) {
  grant = {id, title: 'Synthetic ' + id, media_type: 'audio/ogg', codec: null, decoder: 'ffmpeg', ...details};
  void TrackAudition.start({snapshot: 'synthetic'}, id, null, async () => false);
  await advance(0);
  return player();
}

const SCENARIOS = {
  // With FFmpeg, a file that gives neither its length nor an error is played from FFmpeg's output after 10 s.
  async silent_failure_retries_with_ffmpeg() {
    const audio = await open('opus');
    assert.deepEqual(audio.sources, [stream('opus')]);
    await advance(9999);
    assert.equal(status(), 'Loading audio…');
    assert.deepEqual(heads, []);
    await advance(1);
    assert.deepEqual(heads, [['HEAD', stream('opus')]]);
    assert.deepEqual(audio.sources, [stream('opus'), stream('opus') + '/decoded']);
    assert.equal(audio.paused, false);
    // FFmpeg's output is not watched: a slow decode is left to the server's own limits.
    await advance(60000);
    assert.equal(heads.length, 1);
    assert.equal(audio.src, stream('opus') + '/decoded');
  },
  // Without FFmpeg, the bar says the browser could not decode the file, instead of loading for ever. The file
  // may only be slow to arrive, so Retry stays available and loads it again.
  async silent_failure_without_ffmpeg_is_named() {
    const audio = await open('opus', {decoder: undefined});
    await advance(10000);
    assert.deepEqual(heads, [['HEAD', stream('opus')]]);
    assert.equal(status(), DECODE);
    assert.equal(elements['audition-toggle'].disabled, false);
    assert.equal(elements['audition-toggle'].dataset.transport, 'retry');
    assert.deepEqual(audio.sources, [stream('opus')]);
    elements['audition-toggle'].dispatch('click');
    await advance(0);
    assert.notEqual(player(), audio);
    assert.deepEqual(player().sources, [stream('opus')]);
    assert.equal(status(), 'Loading audio…');
  },
  // A decode error the browser reports still ends the preview without Retry.
  async reported_decode_error_without_ffmpeg_cannot_be_retried() {
    const audio = await open('opus', {decoder: undefined});
    audio.error = {code: 4};
    audio.dispatch('error');
    await advance(0);
    assert.equal(status(), DECODE);
    assert.equal(elements['audition-toggle'].disabled, true);
  },
  // #280: the failure offers the ways to the file; a recorded length of 0 names rekordbox's own failure.
  async decode_failure_offers_a_fallback_and_names_the_cause() {
    const audio = await open('opus', {decoder: undefined, recorded_length: 0, content: 'expected'});
    assert.equal(elements['audition-fallback'].hidden, true);
    audio.error = {code: 4};
    audio.dispatch('error');
    await advance(0);
    assert.equal(elements['audition-fallback'].hidden, false);
    assert.equal(elements['audition-fallback-retry'].hidden, true);
    assert.equal(elements['audition-fallback-ffmpeg'].hidden, false);
    assert.equal(elements['audition-cause'].hidden, false);
    assert.match(elements['audition-cause'].textContent, /^rekordbox could not read this file either/);
    elements['audition-close'].dispatch('click');
    assert.equal(elements['audition-fallback'].hidden, true);
    const other = await open('opus', {decoder: 'ffmpeg', content: 'other', content_format: 'MP4/AAC', filename: 'Song.mp3'});
    other.error = {code: 4};
    other.dispatch('error');
    await advance(0);
    if (!elements['audition-fallback'].hidden) {
      assert.match(elements['audition-cause'].textContent, /MP4\/AAC.*\.mp3/);
      assert.equal(elements['audition-fallback-ffmpeg'].hidden, true);
    }
  },
  // Pages may wait less; the browser checks do. A wait setTimeout cannot hold is ignored.
  async wait_can_be_shortened() {
    context.auditionLoadTimeout = 1500;
    await open('opus');
    await advance(1499);
    assert.deepEqual(heads, []);
    await advance(1);
    assert.equal(heads.length, 1);
    for (const wait of [Infinity, 2 ** 31, -1, 'soon']) {
      context.auditionLoadTimeout = wait;
      heads.length = 0;
      await open('wait-' + String(wait));
      await advance(9999);
      assert.deepEqual(heads, [], String(wait));
      await advance(1);
      assert.equal(heads.length, 1, String(wait));
    }
  },
  // Audio that keeps arriving starts the wait again; the length ends it.
  async progress_restarts_the_wait_and_metadata_ends_it() {
    const audio = await open('slow');
    await advance(8000);
    audio.dispatch('progress');
    await advance(8000);
    audio.dispatch('progress');
    await advance(9999);
    assert.deepEqual(heads, []);
    audio.readyState = 1;
    audio.dispatch('loadedmetadata');
    await advance(60000);
    assert.deepEqual(heads, []);
    assert.deepEqual(audio.sources, [stream('slow')]);
    assert.equal(status(), 'Loading audio…');
  },
  // Closing the bar, or playing another track, stops the wait for the earlier file.
  async closing_or_replacing_stops_the_wait() {
    await open('first');
    await advance(5000);
    elements['audition-close'].dispatch('click');
    await advance(60000);
    assert.deepEqual(heads, []);
    await open('second');
    await advance(5000);
    const third = await open('third');
    await advance(9999);
    assert.deepEqual(heads, []);
    await advance(1);
    assert.deepEqual(heads, [['HEAD', stream('third')]]);
    assert.equal(third.src, stream('third') + '/decoded');
  },
  // A browser that names no decoder for the file type gets FFmpeg's output at once, for any format.
  async unplayable_type_is_decoded_at_once() {
    playable = type => type === 'audio/ogg' ? '' : 'maybe';
    const audio = await open('opus');
    assert.deepEqual(audio.sources, [stream('opus') + '/decoded']);
    // Without FFmpeg, a format the server does not name is still given to the browser.
    const plain = await open('vorbis', {decoder: undefined});
    assert.deepEqual(plain.sources, [stream('vorbis')]);
  },
  // From the start of playback until its levels arrive, the row says that the waveform is being measured.
  // The waveform then takes its place, and the end of the wait is announced (#228).
  async measuring_shows_until_the_waveform_arrives() {
    const release = holdWaveform();
    await open('quiet', {decoder: undefined});
    // Before playback starts, nothing is measured yet.
    assert.deepEqual(row(), {waveform: false, measuring: false, note: false, announced: ''});
    player().paused = false;
    player().dispatch('playing');
    await advance(0);
    assert.deepEqual(row(), {waveform: false, measuring: true, note: false, announced: ''});
    await release([0.2, 0.8]);
    assert.deepEqual(row(), {waveform: true, measuring: false, note: false, announced: 'Waveform ready'});
  },
  // When the measurement gives no levels, the note replaces the wait and is announced.
  async measuring_gives_way_to_the_note_when_there_is_no_waveform() {
    const release = holdWaveform();
    await startPlaying('silent');
    assert.deepEqual(row(), {waveform: false, measuring: true, note: false, announced: ''});
    await release([]);
    assert.deepEqual(row(), {waveform: false, measuring: false, note: true, announced: 'No waveform for this file'});
  },
  // A preview that fails, or a bar that is closed, while the waveform is measured no longer says it is measured.
  async measuring_ends_when_the_preview_fails_or_closes() {
    holdWaveform();
    const audio = await startPlaying('broken');
    assert.equal(row().measuring, true);
    audio.error = {code: 4};
    audio.dispatch('error');
    await advance(0);
    assert.deepEqual(row(), {waveform: false, measuring: false, note: false, announced: ''});
    holdWaveform();
    await startPlaying('closed');
    assert.equal(row().measuring, true);
    elements['audition-close'].dispatch('click');
    await advance(0);
    assert.equal(row().announced, '');
  },
};
SCENARIOS[scenario]().then(() => console.log('passed ' + scenario), error => {
  console.error(error);
  process.exitCode = 1;
});
"""

NODE = shutil.which('node')


@skipUnless(NODE, 'Node.js is not installed on this computer')
class AuditionLoadWatchdogTests(TestCase):
    """The player stops waiting for a file the browser neither plays nor reports (#214)."""

    def run_scenario(self, scenario):
        script = Path(__file__).resolve().parent / 'static' / 'audition.js'
        with TemporaryDirectory() as temp:
            harness = Path(temp) / 'audition-harness.cjs'
            harness.write_text(AUDITION_HARNESS, encoding='utf-8')
            result = subprocess.run(
                [NODE, str(harness), str(script), scenario], capture_output=True, text=True, timeout=60
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), 'passed ' + scenario)

    def test_silent_failure_retries_with_ffmpeg(self):
        self.run_scenario('silent_failure_retries_with_ffmpeg')

    def test_silent_failure_without_ffmpeg_is_named(self):
        self.run_scenario('silent_failure_without_ffmpeg_is_named')

    def test_reported_decode_error_without_ffmpeg_cannot_be_retried(self):
        self.run_scenario('reported_decode_error_without_ffmpeg_cannot_be_retried')

    def test_decode_failure_offers_a_fallback_and_names_the_cause(self):
        self.run_scenario('decode_failure_offers_a_fallback_and_names_the_cause')

    def test_wait_can_be_shortened(self):
        self.run_scenario('wait_can_be_shortened')

    def test_progress_restarts_the_wait_and_metadata_ends_it(self):
        self.run_scenario('progress_restarts_the_wait_and_metadata_ends_it')

    def test_closing_or_replacing_stops_the_wait(self):
        self.run_scenario('closing_or_replacing_stops_the_wait')

    def test_unplayable_type_is_decoded_at_once(self):
        self.run_scenario('unplayable_type_is_decoded_at_once')

    # The waveform row says that the waveform is being measured until it arrives or is known to be missing (#228).
    def test_measuring_shows_until_the_waveform_arrives(self):
        self.run_scenario('measuring_shows_until_the_waveform_arrives')

    def test_measuring_gives_way_to_the_note_when_there_is_no_waveform(self):
        self.run_scenario('measuring_gives_way_to_the_note_when_there_is_no_waveform')

    def test_measuring_ends_when_the_preview_fails_or_closes(self):
        self.run_scenario('measuring_ends_when_the_preview_fails_or_closes')

"""The preview serves only the authorized local file and releases it on close."""

from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import patch
import os
import struct
import time
import json

from flask import Flask, jsonify, request
from werkzeug.wsgi import FileWrapper
import subprocess
import wave
from io import BytesIO

import ffmpeg_decoder

from collection_sources import resolve
from playback_preview import PREVIEW_TTL, ROUTE
from track_playback import register
from workbench_store import Store, insert_snapshot, snapshot_record
from test_preview_formats import aiff, mp4, view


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
                                        'codec': None, 'media_type': 'audio/wav'})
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

    def test_without_ffmpeg_grants_and_routes_are_those_of_1_3_20(self):
        cases = (('Lossless.m4a', mp4(b'alac')), ('Windows.wma', bytes.fromhex('3026b2758e66cf11a6d900aa0062ce6c') + b'\0' * 64),
                 ('Compressed.aifc', aiff(b'\0' * 68, 1, 16, 128, compression=b'ima4')), ('audio.wav', self.data))
        for name, data in cases:
            with self.subTest(name):
                self.use(name, data)
                grant = self.client.post(ROUTE, json=self.source, headers=self.headers)
                self.assertEqual(set(grant.json), {'id', 'title', 'artist', 'filename', 'size', 'codec', 'media_type', 'cues'})
                url = f'{ROUTE}/{grant.json["id"]}'
                self.assertEqual(self.client.get(url + '/decoded').status_code, 404)
                self.assertEqual(self.client.head(url + '/decoded').status_code, 404)
                self.assertEqual(self.client.get(url + '/decoded/waveform').status_code, 404)
                self.assertEqual(self.client.get(url + '/waveform').json, {'peaks': []} if name != 'audio.wav' else
                                 self.client.get(url + '/waveform').json)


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

    def test_named_codecs_are_decoded_to_exact_wav_with_ranges_seeks_and_a_waveform(self):
        # How far, in sample values, a seek may differ from decoding from the start: none for ALAC; for IMA
        # ADPCM the decoder state differs a little, far below the 1,200 that one sample of misalignment of
        # this loud 220 Hz tone would make; nothing is compared for lossy WMA.
        cases = (('Lossless.m4a', 'alac', 'alac', 44100, 2, 0),
                 ('Windows.wma', 'wmav2', 'wma', 44100, 2, None),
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
                if tolerance is not None:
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
        grant = self.client.post(ROUTE, json=self.source, headers=self.headers).json
        url = f'{ROUTE}/{grant["id"]}/decoded'
        open_responses = []
        with patch('playback_preview.DECODE_WAIT', 0):
            for _ in range(ffmpeg_decoder.MAX_PROCESSES):
                response = self.client.get(url, buffered=False)
                self.assertEqual(response.status_code, 200)
                next(response.response)
                open_responses.append(response)
            busy = self.client.get(url)
            self.assertEqual(busy.status_code, 503)
            # Header requests start no process.
            self.assertEqual(self.client.head(url).status_code, 200)
            open_responses.pop().close()
            again = self.client.get(url, headers={'Range': 'bytes=0-43'}, buffered=True)
            self.assertEqual(again.status_code, 206)
        for response in open_responses:
            response.close()

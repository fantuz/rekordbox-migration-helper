"""Synthetic local file and route evidence for optional duplicate verification."""
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import RLock
from types import SimpleNamespace
import os
import unittest
from unittest.mock import patch

from flask import Flask, jsonify

import collection_views
import duplicate_hash
import investigations
from task_control import OperationCancelled
from workbench_store import Store


DUPLICATES = '/api/collection/duplicates'


def track(identity, path):
    return {'id': identity, 'title': 'Synthetic title', 'artist': 'Synthetic artist',
            'duration': 322, 'current_path': str(path)}


class DuplicateHashTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.first = self.root / 'one.wav'
        self.second = self.root / 'two.wav'
        self.first.write_bytes(b'tiny synthetic audio bytes')
        self.second.write_bytes(self.first.read_bytes())
        self.tracks = [track('one', self.first), track('two', self.second)]

    def verify(self, tracks=None, budget=256 * 1024 ** 2, progress=lambda *_: None):
        return duplicate_hash.verify_audio_bytes(tracks or self.tracks, [], [], budget, progress)

    def test_equal_different_and_same_resolved_file(self):
        checkpoints = []
        equal = self.verify(progress=lambda percent, _: checkpoints.append(percent))
        self.assertEqual(equal['status'], 'identical')
        self.assertEqual(equal['file_count'], 2)
        self.assertEqual(equal['record_count'], 2)
        self.assertEqual(equal['bytes_read'], 2 * self.first.stat().st_size)
        self.assertEqual(checkpoints, sorted(checkpoints))
        self.second.write_bytes(b'X' + self.first.read_bytes()[1:])
        self.assertEqual(self.verify()['status'], 'different')

        alias = track('alias', self.first.as_uri())
        shared = self.verify([self.tracks[0], alias])
        self.assertEqual(shared['status'], 'identical')
        self.assertEqual(shared['file_count'], 1)
        self.assertEqual(shared['record_count'], 2)
        self.assertEqual(shared['bytes_read'], self.first.stat().st_size)

    def test_budget_and_cloud_validation_hold_before_open(self):
        with patch('duplicate_hash.open_without_recalling') as opener:
            with self.assertRaisesRegex(ValueError, 'exceed the audio read budget'):
                self.verify(budget=self.first.stat().st_size)
            with patch('media.cloud_placeholder', return_value=True):
                with self.assertRaisesRegex(ValueError, 'accessible local audio'):
                    self.verify()
            opener.assert_not_called()

    def test_changes_during_read_are_rejected_and_cancellation_propagates(self):
        def cancel(percent, _):
            if percent:
                raise OperationCancelled('Cancelled by test')
        with self.assertRaises(OperationCancelled):
            self.verify(progress=cancel)

        original = self.first.stat()
        def change(percent, _):
            if 0 < percent < 95:
                os.utime(self.first, ns=(original.st_atime_ns, original.st_mtime_ns + 2_000_000_000))
        with self.assertRaisesRegex(ValueError, 'changed during comparison'):
            self.verify(progress=change)

    def test_proof_key_binds_all_members_and_path_resolution_inputs(self):
        key = duplicate_hash.proof_key('group', self.tracks, [])
        self.assertEqual(duplicate_hash.proof_key('group', list(reversed(self.tracks)), []), key)
        self.assertNotEqual(duplicate_hash.proof_key('group', self.tracks[:1], []), key)
        moved = [self.tracks[0], {**self.tracks[1], 'original_path': '/Music/alternate.wav'}]
        self.assertNotEqual(duplicate_hash.proof_key('group', moved, []), key)
        self.assertNotEqual(duplicate_hash.proof_key('group', self.tracks, [{'recorded_root': '/Music'}]), key)

    def test_route_is_explicit_local_cached_and_archived_with_source(self):
        data = self.root / 'workbench'
        app = Flask(__name__)
        app.config['TESTING'] = True
        app.register_error_handler(ValueError, lambda error: (jsonify(error=str(error)), 400))
        jobs = []
        def launch(work, message, *, local_only, on_finished):
            self.assertTrue(local_only)
            jobs.append(work(lambda *_: None))
            on_finished('complete')
            return 'test-job'
        owner = SimpleNamespace(app=app, DATA=data, lock=RLock(), launch=launch, active=None, sessions={}, tasks={})
        collection_views.register(owner)
        investigations.register(owner)
        client = app.test_client()
        saved = Store(data / 'workbench-sidecar.sqlite3')
        payload = {'schema': 1, 'scope_key': 'synthetic:duplicate-hash', 'tracks': self.tracks,
                   'capabilities': {}, 'playlists': []}
        source = 'snapshot:' + saved.save_snapshot(payload, 'Synthetic saved source')['id']
        query = {'source': source, 'basis': 'metadata'}
        for target in ('cloud_analysis.provider_context', 'collection_views.playback_roots'):
            mock = patch(target, return_value=[])
            mock.start()
            self.addCleanup(mock.stop)

        with patch('duplicate_hash.open_without_recalling') as opener:
            first_page = client.get(DUPLICATES, query_string=query)
            row = first_page.json['rows'][0]
            self.assertIsNone(row['content_hash'])
            self.assertNotIn('_hash_key', row)
            detail = DUPLICATES + '/' + row['id']
            self.assertEqual(client.get(detail, query_string=query).json['content_hash_options']['default_budget_mib'], 256)
            denied = client.post(detail + '/verify-bytes', json={'budget_mib': 64}, query_string=query,
                                 environ_overrides={'REMOTE_ADDR': '192.0.2.1'})
            self.assertEqual(denied.status_code, 403)
            self.assertEqual(client.post(detail + '/verify-bytes', json={'budget_mib': 63},
                                         query_string=query).status_code, 400)
            self.assertFalse(jobs)
            opener.assert_not_called()

        response = client.post(detail + '/verify-bytes', json={'budget_mib': 64}, query_string=query)
        self.assertEqual(response.json, {'job': 'test-job'})
        result, = jobs
        self.assertEqual(result['status'], 'identical')
        self.assertNotIn(str(self.root), str(result))
        self.assertEqual(client.get(detail, query_string=query).json['content_hash'], result)
        page = client.get(DUPLICATES, query_string=query)
        self.assertEqual(page.headers.get('X-Workbench-Cache'), 'hit')
        self.assertEqual(page.json['rows'][0]['content_hash'], result)
        different_source = 'snapshot:' + saved.save_snapshot(payload, 'Second saved source')['id']
        self.assertIsNone(client.get(detail, query_string={**query, 'source': different_source}).json['content_hash'])

        keys = ['snapshots:' + source.split(':')[1]]
        plan = client.post('/api/investigations/preview', json={'keys': keys}).json
        archived = client.post('/api/investigations/archive', json={'keys': keys, 'token': plan['token']})
        self.assertEqual(archived.status_code, 200, archived.json)
        with saved.connection() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM duplicate_hash_evidence').fetchone()[0], 0)
        restored = client.post('/api/investigations/' + archived.json['id'] + '/restore')
        self.assertEqual(restored.status_code, 200, restored.json)
        self.assertEqual(client.get(detail, query_string=query).json['content_hash'], result)


if __name__ == '__main__':
    unittest.main()

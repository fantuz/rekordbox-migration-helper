"""Exercise reviewed Beatport assignment and byte-preserving local MP3 writes."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import app
from onetagger_catalog_ids import catalog_id_revision, catalog_ids_for_tracks
from onetagger_catalog_tags import read_catalog_ids
from temporary_files import TemporaryWorkspace
from workbench_store import Store


BASE = '/api/onetagger/catalog-ids/'
# The tagged MP3 parser requires a valid MPEG Layer III frame header. The
# bytes after the header are synthetic and must survive the rewrite intact.
AUDIO = bytes.fromhex('fffb9064') + b'synthetic recording' * 50
UNRELATED = b'TIT2\x00\x00\x00\x07\x00\x00\x00A song'


def sample_mp3():
    padding = bytes(44)
    tag = UNRELATED + padding
    return b'ID3\x03\x00\x00\x00\x00\x00' + bytes((len(tag),)) + tag + AUDIO


class CatalogIdTests(TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.audio = self.root / 'Catalog 日本.mp3'
        self.original = sample_mp3()
        self.audio.write_bytes(self.original)
        self.store = Store(self.root / 'workbench-sidecar.sqlite3')
        self.scope = 'capture:' + 'a' * 32
        tracks = [{'id': 'one', 'current_path': str(self.audio)},
                  {'id': 'missing', 'current_path': str(self.root / 'disconnected.mp3')}]
        self.sid = self.store.save_snapshot({'scope_key': self.scope, 'tracks': tracks}, 'IDs')['id']
        self.before = self.store.snapshot(self.sid)
        workspace = TemporaryWorkspace(self.root)
        self.addCleanup(workspace.best_effort_cleanup)
        for name, value in [('DATA', self.root), ('TEMPORARY', workspace)]:
            mocked = patch.object(app, name, value)
            mocked.start()
            self.addCleanup(mocked.stop)
        self.client = app.app.test_client()
        self.headers = {'X-Workbench-Token': app.TOKEN}
        self.job_result = None

    def request(self, operation, *, track_id='one', revision=0, **body):
        return self.client.post(BASE + operation, headers=self.headers, json={
            'snapshot': self.sid, 'track_id': track_id, 'expected_revision': revision, **body})

    def stage(self, *, track_id='one', revision=0, release='456', catalog='123'):
        return self.request('stage', track_id=track_id, revision=revision, provider='beatport',
                            catalog_track_id=catalog, catalog_release_id=release)

    def launch(self, work, *args, **options):
        self.assertTrue(options['local_only'])
        try:
            self.job_result = work(lambda *_: None)
        except BaseException:
            options['on_finished']('error')
            raise
        options['on_finished']('complete')
        return 'job'

    def test_stage_is_durable_scope_local_and_requires_current_revision(self):
        response = self.stage(track_id='missing')
        self.assertEqual(response.status_code, 200, response.json)
        expected = {'track_id': '123', 'release_id': '456', 'revision': 1}
        self.assertEqual(response.json['catalog_ids']['beatport'], expected)
        self.assertEqual(self.stage(track_id='missing', catalog='987').status_code, 409)
        self.assertEqual(self.stage(track_id='missing', revision=1, catalog='-9').status_code, 400)
        identical = self.stage(track_id='missing', revision=1, release=None)
        self.assertEqual(identical.json['catalog_ids']['beatport'], expected)
        reopened = Store(self.store.path)
        self.assertEqual(catalog_ids_for_tracks(reopened, self.scope, ['missing']), {'missing': {'beatport': expected}})
        self.assertEqual(catalog_ids_for_tracks(reopened, self.scope, ['one']), {})
        self.assertEqual(catalog_id_revision(reopened, self.scope), 1)
        self.assertEqual(catalog_id_revision(reopened, 'capture:' + 'b' * 32), 0)
        self.assertEqual(reopened.snapshot(self.sid), self.before)
        self.assertEqual(self.audio.read_bytes(), self.original)

    def test_library_lab_limits_catalog_reads_to_the_page_unless_searching_catalog_ids(self):
        self.assertEqual(self.stage(track_id='missing', catalog='87654321').status_code, 200)
        tracks = [{'id': f'fixture-{i}', 'title': f'Track {i}'} for i in range(30)]
        tracks.append(self.before['tracks'][1])
        sid = self.store.save_snapshot({'scope_key': self.scope, 'tracks': tracks}, 'Lab page')['id']
        with (
            patch('lab_routes.catalog_ids') as all_assignments,
            patch('lab_routes.catalog_ids_for_tracks', wraps=catalog_ids_for_tracks) as page_assignments,
        ):
            for params in ({'offset': 30}, {'q': 'library-id:missing'}):
                response = self.client.get('/api/lab/tracks', query_string={'snapshot': sid, **params})
                self.assertEqual(response.status_code, 200, response.json)
                rows = response.json['rows']
                self.assertEqual([row['original']['id'] for row in rows], ['missing'])
                self.assertEqual(rows[0]['catalog_ids']['beatport']['track_id'], '87654321')
            all_assignments.assert_not_called()
            self.assertEqual([call.args[1:] for call in page_assignments.call_args_list],
                             [(self.scope, ['missing']), (self.scope, ['missing'])])

        response = self.client.get('/api/lab/tracks', query_string={'snapshot': sid, 'q': '6543'})
        self.assertEqual(response.status_code, 200, response.json)
        self.assertEqual([row['original']['id'] for row in response.json['rows']], ['missing'])

    def test_explicit_save_preserves_unrelated_frames_audio_and_original_backup(self):
        self.assertEqual(self.stage().status_code, 200)
        preview = self.request('preview', revision=1)
        self.assertEqual(preview.status_code, 200, preview.json)
        desired = {'track_id': '123', 'release_id': '456'}
        self.assertEqual(preview.json['before'], {'track_id': None, 'release_id': None})
        self.assertEqual(preview.json['after'], desired)
        review_revision = preview.json['review_revision']
        self.assertEqual(self.request('write', revision=1, review_revision=review_revision).status_code, 400)
        with patch.object(app, 'launch', side_effect=self.launch):
            saved = self.request('write', revision=1, review_revision=review_revision, confirmed=True)
        self.assertEqual(saved.status_code, 200, saved.json)
        self.assertEqual(self.job_result['written'], 1)
        self.assertEqual(read_catalog_ids(self.audio), desired)
        self.assertIn(UNRELATED, self.audio.read_bytes())
        self.assertTrue(self.audio.read_bytes().endswith(AUDIO))
        backup = Path(self.job_result['backup_directory']) / 'audio-1.mp3'
        self.assertEqual(backup.read_bytes(), self.original)
        self.assertEqual(self.store.snapshot(self.sid), self.before)
        self.assertEqual(self.request('preview', revision=1).json['changed'], False)

    def test_file_and_sidecar_changes_invalidate_write_approval(self):
        self.assertEqual(self.stage().status_code, 200)
        first = self.request('preview', revision=1).json['review_revision']
        changed = self.original + b'new audio bytes'
        self.audio.write_bytes(changed)
        with patch.object(app, 'launch', side_effect=AssertionError('A stale review must not start a job')):
            response = self.request('write', revision=1, review_revision=first, confirmed=True)
            self.assertEqual(response.status_code, 409, response.json)
            second = self.request('preview', revision=1).json['review_revision']
            self.assertEqual(self.stage(revision=1, catalog='789').status_code, 200)
            response = self.request('write', revision=1, review_revision=second, confirmed=True)
            self.assertEqual(response.status_code, 409, response.json)
        self.assertEqual(self.audio.read_bytes(), changed)

    def test_catalog_stage_requires_local_session_and_action_token(self):
        values = {'snapshot': self.sid, 'track_id': 'one', 'provider': 'beatport',
                  'catalog_track_id': '123', 'catalog_release_id': '456', 'expected_revision': 0}
        self.assertEqual(self.client.post(BASE + 'stage', json=values).status_code, 403)
        remote = self.client.post(BASE + 'stage', headers=self.headers, json=values,
                                  environ_overrides={'REMOTE_ADDR': '192.0.2.1'})
        self.assertEqual(remote.status_code, 400, remote.json)
        self.assertEqual(catalog_ids_for_tracks(self.store, self.scope), {})

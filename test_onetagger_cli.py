"""Exercise the local AutoTagger handoff without sending provider requests."""
from copy import deepcopy
from io import BytesIO
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

import app
import onetagger_cli
from onetagger_bridge import read_tags, stamp
from onetagger_results import EXTENDED_FIELDS, IDENTITY, validate_report
from task_control import OperationCancelled
from temporary_files import TemporaryWorkspace
import test_onetagger_bridge as bridge_fixtures
from test_onetagger_results import mp3_tags


RUN_ID = 'd' * 32
ORIGINAL_TAGS = {'title': 'Existing disk title', 'artist': 'DJ', 'album': 'Existing disk album'}
ENRICHED_TAGS = {**ORIGINAL_TAGS, 'genre': 'Progressive house', 'year': 2020}
AVAILABLE = {'available': True, 'providers': [{'id': 'musicbrainz', 'label': 'MusicBrainz'}],
             'max_tracks': 100, 'max_bytes': 16 * 1024**3}


def make_cli_file(folder):
    executable = folder / ('onetagger-cli.exe' if sys.platform == 'win32' else 'onetagger-cli')
    executable.write_bytes(b'Offline executable fixture')
    executable.chmod(0o700)
    return executable.resolve()


def report_for(manifest, *, status='written', declared_tags=None):
    rows = []
    for entry in manifest['tracks']:
        path = Path(entry['local_path'])
        tags, file_stamp, _ = read_tags(path)
        values = tags if declared_tags is None else declared_tags
        rows.append({'track_id': entry['track_id'], 'local_path': str(path), 'final_path': str(path),
                     'status': status, 'before': {f: ORIGINAL_TAGS.get(f) for f in EXTENDED_FIELDS},
                     'after': {f: values.get(f) for f in EXTENDED_FIELDS},
                     'before_error': None, 'after_error': None,
                     'file_state': {'size': file_stamp[2], 'modified_ns': str(file_stamp[3])},
                     'attempts': [{'provider': 'musicbrainz', 'track_id': 'provider-track',
                                   'release_id': None, 'status': status, 'reason': 'fuzzy',
                                   'score': .91, 'used_shazam': False}]})
    return {'schema': 'onetagger.tagging-results', 'version': 2, 'run_id': RUN_ID,
            'application_version': '2.6.0', 'application_commit': 'offline-test',
            'created_at': '2026-11-17T12:00:00Z', 'completed_at': '2026-11-17T12:01:00Z',
            'cancelled': False, 'selection': {key: manifest[key] for key in IDENTITY}, 'tracks': rows}


class OneTaggerCliBridgeTests(TestCase):
    export = bridge_fixtures.OneTaggerBridgeTests.export

    def setUp(self):
        bridge_fixtures.OneTaggerBridgeTests.setUp(self)
        self.temporary = TemporaryWorkspace(self.root)
        self.addCleanup(self.temporary.best_effort_cleanup)
        temporary = patch.object(app, 'TEMPORARY', self.temporary)
        temporary.start()
        self.addCleanup(temporary.stop)
        self.audio = self.root / '100%20 Café 日本.mp3'
        mp3_tags(self.audio, ORIGINAL_TAGS)
        self.bytes = self.audio.read_bytes()
        self.unselected = self.root / 'same directory, unselected.mp3'
        mp3_tags(self.unselected, {**ORIGINAL_TAGS, 'title': 'Unselected file'})
        self.unselected_bytes = self.unselected.read_bytes()
        self.track = {**self.track, 'current_path': 'D:/Music/' + self.audio.name}
        other = {**self.track, 'id': 'unselected', 'current_path': 'D:/Music/' + self.unselected.name}
        self.sid = self.store.save_snapshot({'scope_key': self.before['scope_key'], 'tracks': [self.track, other]},
                                            'CLI fixture')['id']
        self.before = deepcopy(self.store.snapshot(self.sid))
        self.identity = self.export()
        self.base = '/api/onetagger/' + self.identity
        self.copy_directories = []

    def review(self):
        return self.review_response()['scan']

    def review_response(self):
        response = self.client.get(self.base + '/review')
        self.assertEqual(response.status_code, 200, response.json)
        return response.json

    def request_run(self, **changes):
        return self.client.post(self.base + '/enrich', headers=self.headers, json={
            'provider': 'musicbrainz', 'overwrite': False, 'acknowledged': True, **changes})

    def launch(self, work, *args, **kwargs):
        self.assertTrue(kwargs.get('local_only'))
        try:
            work(lambda *_: None)
        finally:
            if kwargs.get('on_finished'):
                kwargs['on_finished']('complete')
        return 'offline-job'

    def offline_tagger(self, directory, manifest, provider, overwrite, progress, *, status='written', declared_tags=None,
                      cli_path=None):
        self.assertRegex(manifest['id'], r'^[a-f0-9]{32}$')
        self.assertEqual(manifest['snapshot'], self.sid)
        self.assertEqual(provider, 'musicbrainz')
        self.assertFalse(overwrite)
        self.assertEqual([entry['track_id'] for entry in manifest['tracks']], ['one'])
        self.copy_directories.append(directory)
        copy_path = Path(manifest['tracks'][0]['local_path'])
        self.assertTrue(copy_path.resolve().is_relative_to(directory.resolve()))
        self.assertNotEqual(copy_path.resolve(), self.audio.resolve())
        self.assertEqual(copy_path.read_bytes(), self.bytes)
        self.assertFalse(copy_path.samefile(self.audio))
        mp3_tags(copy_path, ENRICHED_TAGS)
        return validate_report(report_for(manifest, status=status, declared_tags=declared_tags), manifest)

    def enrich(self, runner=None):
        with patch.object(app, 'launch', side_effect=self.launch), \
                patch.object(onetagger_cli, 'cli_status', return_value=AVAILABLE), \
                patch.object(onetagger_cli, 'cli_executable', return_value=self.root / 'onetagger-cli'), \
                patch.object(onetagger_cli, 'run_autotagger', side_effect=runner or self.offline_tagger):
            response = self.request_run()
        self.assertEqual(response.status_code, 200, response.json)
        self.assertEqual(response.json['job'], 'offline-job')
        return self.review()

    def stage(self, scan, *, reviewed=True, unlock=True, edit_revision=None):
        unlock_response = self.client.post('/api/lab/unlock', headers=self.headers,
                                           json={'snapshot': self.sid, 'unlocked': unlock})
        self.assertEqual(unlock_response.status_code, 200, unlock_response.json)
        return self.client.post(self.base + '/stage', headers=self.headers, json={
            'reviewed': reviewed, 'review_revision': scan['review_revision'],
            'edit_revision': scan['edit_revision'] if edit_revision is None else edit_revision,
            'changes': [{'track_id': 'one', 'field': 'genre'}]})

    def write(self, scan, **changes):
        with patch.object(app, 'launch', side_effect=self.launch):
            return self.client.post(self.base + '/write', headers=self.headers, json={
                'track_ids': ['one'], 'review_revision': scan['review_revision'], 'confirmed': True, **changes})

    def test_auto_tagging_uses_a_real_copy_and_only_stages_reviewed_changes(self):
        scan = self.enrich()
        self.assertEqual(scan['mode'], 'cli')
        self.assertEqual(scan['report']['run_id'], RUN_ID)
        row = scan['rows'][0]
        self.assertEqual(row['status'], 'read')
        self.assertEqual({change['field'] for change in row['changes']}, {'genre', 'year'})
        self.assertEqual(row['report']['attempts'][0]['track_id'], 'provider-track')
        self.assertEqual(self.store.overrides(self.before['scope_key']), {})
        response = self.client.get(row['download'])
        try:
            self.assertEqual(response.status_code, 200)
            self.assertIn('attachment', response.headers['Content-Disposition'])
            downloaded = self.root / 'downloaded-copy.mp3'
            downloaded.write_bytes(response.data)
        finally:
            response.close()
        self.assertEqual(read_tags(downloaded)[0], ENRICHED_TAGS)
        remote = self.client.get(row['download'], environ_overrides={'REMOTE_ADDR': '192.0.2.1'})
        self.assertNotEqual(remote.status_code, 200)
        self.assertEqual(self.stage(scan, reviewed=False).status_code, 400)
        self.assertEqual(self.stage(scan, unlock=False).status_code, 400)
        response = self.stage(scan)
        self.assertEqual(response.status_code, 200, response.json)
        edits = self.store.overrides(self.before['scope_key'])['one']
        self.assertEqual(set(edits), {'genre'})
        self.assertEqual(edits['genre']['value'], ENRICHED_TAGS['genre'])
        self.assertEqual(json.loads(edits['genre']['origin'])['report']['run_id'], RUN_ID)
        self.assertEqual(self.store.snapshot(self.sid), self.before)
        self.assertEqual(self.audio.read_bytes(), self.bytes)
        self.assertEqual(self.unselected.read_bytes(), self.unselected_bytes)

    def test_stage_holds_changed_original_or_intervening_edit(self):
        scan = self.enrich()
        self.audio.write_bytes(self.bytes + b'changed externally')
        self.assertEqual(self.stage(scan).status_code, 409)
        self.assertEqual(self.store.overrides(self.before['scope_key']), {})
        self.audio.write_bytes(self.bytes)
        scan = self.enrich()
        scope = self.before['scope_key']
        self.store.save_override(scope, 'one', 'title', 'Manual edit', self.track['title'])
        edit_revision = self.store.edit_state(scope)['edit_revision']
        self.assertEqual(self.stage(scan, edit_revision=edit_revision).status_code, 409)
        self.assertEqual(set(self.store.overrides(scope)['one']), {'title'})

    def test_explicitly_writing_a_reviewed_copy_keeps_a_byte_identical_backup(self):
        scan = self.enrich()
        self.assertEqual(self.write(scan, confirmed=False).status_code, 400)
        self.assertEqual(self.write(scan, track_ids=['forged-track']).status_code, 400)
        self.assertEqual(self.write(scan, review_revision='stale').status_code, 409)
        self.assertEqual(self.audio.read_bytes(), self.bytes)

        response = self.write(scan)
        self.assertEqual(response.status_code, 200, response.json)
        self.assertEqual(response.json['job'], 'offline-job')
        review = self.review_response()
        writeback = review['writeback']
        self.assertEqual((writeback['written'], writeback['failed']), (1, 0))
        self.assertEqual(writeback['rows'][0]['track_id'], 'one')
        backup = (Path(writeback['backup_directory']) / writeback['rows'][0]['backup']).resolve()
        self.assertTrue(backup.is_relative_to(self.root.resolve()))
        self.assertEqual(backup.read_bytes(), self.bytes)
        self.assertEqual(read_tags(self.audio)[0], ENRICHED_TAGS)
        self.assertEqual(self.unselected.read_bytes(), self.unselected_bytes)
        self.assertTrue(review['scan']['rows'][0]['written_to_source'])
        self.assertEqual(review['scan']['rows'][0]['file_stamp'], stamp(self.audio))
        self.assertEqual(self.store.overrides(self.before['scope_key']), {})
        self.assertEqual(self.store.snapshot(self.sid), self.before)

    def test_writeback_holds_an_original_changed_after_review(self):
        scan = self.enrich()
        mp3_tags(self.audio, {**ORIGINAL_TAGS, 'genre': 'External edit'})
        external = self.audio.read_bytes()
        response = self.write(scan)
        self.assertEqual(response.status_code, 200, response.json)
        result = self.review_response()['writeback']
        self.assertEqual((result['written'], result['failed']), (0, 1))
        self.assertEqual(self.audio.read_bytes(), external)
        self.assertEqual(self.store.overrides(self.before['scope_key']), {})

    def test_report_disagreement_or_failed_status_does_not_offer_changes(self):
        for runner in (lambda *args: self.offline_tagger(*args, declared_tags={**ENRICHED_TAGS, 'genre': 'Different'}),
                       lambda *args: self.offline_tagger(*args, status='failed')):
            with self.subTest(runner=runner):
                scan = self.enrich(runner)
                row = scan['rows'][0]
                self.assertEqual(row['changes'], [])
                self.assertFalse(row.get('download'))
        self.assertEqual(self.audio.read_bytes(), self.bytes)

    def test_completed_new_run_replaces_only_the_temporary_copy_set(self):
        original_review = self.enrich()
        expired = original_review['rows'][0]['download']
        current_review = self.enrich()
        self.assertNotEqual(expired, current_review['rows'][0]['download'])
        self.assertEqual(self.client.get(expired).status_code, 409)
        self.assertFalse(self.copy_directories[0].exists())
        self.assertTrue(self.copy_directories[1].is_dir())
        self.assertEqual(self.audio.read_bytes(), self.bytes)

    def test_distinct_selected_references_to_one_audio_file_share_one_copy(self):
        snapshot = deepcopy(self.before)
        snapshot['tracks'].append({**snapshot['tracks'][0], 'id': 'two'})
        self.sid = self.store.save_snapshot(snapshot, 'Two library references')['id']
        selection = self.client.post('/api/onetagger/export', headers=self.headers,
                                     json={'snapshot': self.sid, 'track_ids': ['one', 'two']})
        self.assertEqual(selection.status_code, 200, selection.json)
        self.identity = selection.json['id']
        self.base = '/api/onetagger/' + self.identity

        def run(_directory, manifest, *_args, **_options):
            self.assertEqual([row['track_id'] for row in manifest['tracks']], ['one', 'two'])
            files = {Path(row['local_path']) for row in manifest['tracks']}
            self.assertEqual(len(files), 1)
            mp3_tags(files.pop(), ENRICHED_TAGS)
            return validate_report(report_for(manifest), manifest)

        scan = self.enrich(run)
        self.assertEqual([row['track_id'] for row in scan['rows']], ['one', 'two'])
        self.assertTrue(all(row['status'] == 'read' and row.get('download') for row in scan['rows']))
        self.assertEqual(self.audio.read_bytes(), self.bytes)

    def test_failed_or_cancelled_run_removes_its_copies_and_keeps_completed_review(self):
        scan = self.enrich()
        finished = self.copy_directories[-1]
        for exception, status in ((ValueError('Offline fixture failure'), 'error'),
                                  (OperationCancelled('Offline fixture cancellation'), 'cancelled')):
            def fail(directory, *_):
                self.copy_directories.append(directory)
                raise exception
            pending = []
            def queue(work, *_, **options):
                pending.append((work, options.get('on_finished')))
                return 'queued'
            with patch.object(app, 'launch', side_effect=queue), \
                    patch.object(onetagger_cli, 'cli_status', return_value=AVAILABLE), \
                    patch.object(onetagger_cli, 'cli_executable', return_value=self.root / 'onetagger-cli'), \
                    patch.object(onetagger_cli, 'run_autotagger', side_effect=fail):
                response = self.request_run()
                self.assertEqual(response.status_code, 200, response.json)
                try:
                    with self.assertRaises(type(exception)):
                        pending[0][0](lambda *_: None)
                finally:
                    if pending[0][1]:
                        pending[0][1](status)
            self.assertFalse(self.copy_directories[-1].exists())
            self.assertTrue(finished.is_dir())
            self.assertEqual(self.review(), scan)
        self.assertEqual(self.audio.read_bytes(), self.bytes)

    def test_run_requires_a_local_authorized_request_and_valid_selection(self):
        payload = {'provider': 'musicbrainz', 'overwrite': False, 'acknowledged': True}
        url = self.base + '/enrich'
        with patch.object(app, 'launch', side_effect=AssertionError('Invalid input reached background processing')):
            self.assertEqual(self.client.post(url, json=payload).status_code, 403)
            remote = self.client.post(url, json=payload, headers=self.headers, environ_overrides={'REMOTE_ADDR': '192.0.2.1'})
            self.assertEqual(remote.status_code, 400)
            for change in ({'acknowledged': False}, {'provider': ['musicbrainz']},
                           {'provider': 'external'}, {'overwrite': 'true'}):
                with self.subTest(change=change):
                    self.assertEqual(self.request_run(**change).status_code, 400)
            unknown = self.client.post('/api/onetagger/' + 'b' * 32 + '/enrich', json=payload, headers=self.headers)
            self.assertEqual(unknown.status_code, 404)
            self.assertEqual(unknown.json['error'], 'Choose an existing OneTagger selection')
        self.assertIsNone(self.review())

    def test_browse_cli_selects_a_draft_without_saving_or_executing_it(self):
        installation = self.root / 'Downloaded CLI'
        installation.mkdir()
        executable = make_cli_file(installation)
        path = '/api/onetagger/cli/browse'
        with patch('onetagger_picker.available', return_value=True), \
                patch('onetagger_picker.choose_executable', side_effect=[None, str(executable)]) as choose:
            self.assertTrue(self.client.get('/api/onetagger').json['cli']['can_browse'])
            self.assertEqual(self.client.post(path, json={}).status_code, 403)
            self.assertEqual(self.client.post(path, headers=self.headers, json={},
                                             environ_overrides={'REMOTE_ADDR': '192.0.2.1'}).status_code, 400)
            self.assertEqual(self.client.post(path, headers=self.headers, json={'path': str(executable)}).status_code, 400)
            choose.assert_not_called()

            cancelled = self.client.post(path, headers=self.headers, json={})
            self.assertEqual(cancelled.status_code, 200)
            self.assertEqual(cancelled.json, {'path': None})
            picked = self.client.post(path, headers=self.headers, json={})
            self.assertEqual(picked.status_code, 200, picked.json)
            self.assertEqual(picked.json, {'path': str(executable)})
            self.assertIsNone(self.store.setting('onetagger_cli_path'))
            self.assertEqual(choose.call_count, 2)

    def test_browse_cli_rejects_selection_outside_approved_roots(self):
        with TemporaryDirectory() as outside:
            executable = make_cli_file(Path(outside))
            with patch('onetagger_picker.available', return_value=True), \
                    patch('onetagger_picker.choose_executable', return_value=str(executable)), \
                    patch.object(onetagger_cli, 'cli_installation_roots', return_value=(self.root,)):
                response = self.client.post('/api/onetagger/cli/browse', headers=self.headers, json={})
        self.assertEqual(response.status_code, 400, response.json)
        self.assertIsNone(self.store.setting('onetagger_cli_path'))

    def test_cli_setting_resolves_a_trusted_installation_without_changing_invalid_settings(self):
        installation = self.root / 'OneTagger CLI'
        installation.mkdir()
        executable = make_cli_file(installation)
        url = '/api/onetagger/cli'
        payload = {'path': str(installation)}
        self.assertEqual(self.client.post(url, json=payload).status_code, 403)
        remote = self.client.post(url, headers=self.headers, json=payload,
                                  environ_overrides={'REMOTE_ADDR': '192.0.2.1'})
        self.assertEqual(remote.status_code, 400)
        response = self.client.post(url, headers=self.headers, json=payload)
        self.assertEqual(response.status_code, 200, response.json)
        self.assertTrue(response.json['available'])
        self.assertEqual(response.json['path'], str(executable))
        self.assertEqual(self.store.setting('onetagger_cli_path'), str(executable))

        other = self.root / ('another-program.exe' if sys.platform == 'win32' else 'another-program')
        other.write_bytes(b'Unrelated binary')
        other.chmod(0o700)
        for invalid in (str(other), 'relative/onetagger-cli', 123):
            with self.subTest(invalid=invalid):
                response = self.client.post(url, headers=self.headers, json={'path': invalid})
                self.assertEqual(response.status_code, 400, response.json)
                self.assertEqual(self.store.setting('onetagger_cli_path'), str(executable))
        cleared = self.client.post(url, headers=self.headers, json={'path': ''})
        self.assertEqual(cleared.status_code, 200, cleared.json)
        self.assertFalse(cleared.json.get('path'))


class OneTaggerCliRunnerTests(TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.job = self.root / 'job'
        audio = self.job / 'audio'
        audio.mkdir(parents=True)
        self.file = audio / '0001.mp3'
        mp3_tags(self.file, ENRICHED_TAGS)
        self.report_root = self.root / 'profile' / 'runs'
        self.report_root.mkdir(parents=True)
        self.report = self.report_root / f'tagging-results-{RUN_ID}.json'
        self.manifest = {'schema': 1, 'results_version': 2, 'id': 'a' * 32, 'snapshot': 'fixture',
                         'snapshot_digest': 'a' * 64, 'mapping_revision': 'b' * 64,
                         'scope_key': 'capture:fixture', 'tracks': [{'track_id': 'one', 'local_path': str(self.file)}]}
        self.report.write_text(json.dumps(report_for(self.manifest)), encoding='utf-8')

    def run_fixture(self, selected_report=None, *, overwrite=False):
        calls = []
        defaults = {'postCommand': 'should never run', 'moveSuccess': True, 'moveFailed': True,
                    'enableShazam': True, 'forceShazam': True, 'overwrite': True,
                    'overwriteTags': ['title'], 'tags': ['title', 'artist'], 'platforms': ['other']}

        def command(_executable, arguments, directory, _progress, _timeout, **_options):
            calls.append(list(arguments))
            self.assertEqual(directory, self.job)
            if arguments == ['--autotagger-config']:
                return json.dumps(defaults).encode()
            self.assertEqual(arguments, ['autotagger', '--path', str(self.job / 'audio'),
                                         '--config', str(self.job / 'config.json'),
                                         '--selection-manifest', str(self.job / 'selection.json')])
            config = json.loads((self.job / 'config.json').read_bytes())
            self.assertFalse(config.get('postCommand'))
            for key in ('moveSuccess', 'moveFailed', 'enableShazam', 'forceShazam'):
                self.assertIs(config.get(key), False)
            self.assertIs(config['overwrite'], overwrite)
            self.assertEqual(config['overwriteTags'], [])
            self.assertEqual(set(config['tags']), {'genre', 'album', 'releaseDate', 'label'})
            self.assertEqual(config['platforms'], ['musicbrainz'])
            self.assertEqual(json.loads((self.job / 'selection.json').read_bytes()), self.manifest)
            return f'Output log\nResults JSON: {selected_report or self.report}\n'.encode()

        with patch.object(onetagger_cli, 'cli_executable', return_value=self.root / 'onetagger-cli'), \
                patch.object(onetagger_cli, '_run', side_effect=command), \
                patch.object(onetagger_cli, '_report_roots', return_value=(self.report_root,)):
            result = onetagger_cli.run_autotagger(self.job, self.manifest, 'musicbrainz', overwrite, lambda *_: None)
        self.assertEqual(len(calls), 2)
        return result

    def test_uses_only_server_generated_config_and_validates_report(self):
        result = self.run_fixture()
        self.assertEqual(result['run_id'], RUN_ID)
        self.assertEqual(result['rows']['one']['after']['genre'], ENRICHED_TAGS['genre'])

    def test_rejects_report_outside_one_tagger_runs_folder(self):
        other = self.root / self.report.name
        other.write_bytes(self.report.read_bytes())
        with patch.object(onetagger_cli, 'decode_report', side_effect=AssertionError('Opened untrusted report')):
            with self.assertRaises(ValueError):
                self.run_fixture(other)

    def test_subprocess_output_is_bounded_and_never_uses_a_shell(self):
        executable = self.root / 'onetagger-cli'
        output = b'x' * (onetagger_cli.OUTPUT_LIMIT + 16) + b' end of report\n'
        for tail in (False, True):
            process = Mock(returncode=0, stdout=BytesIO(output))
            process.poll.return_value = 0
            with patch.object(onetagger_cli.subprocess, 'Popen', return_value=process) as create:
                if tail:
                    result = onetagger_cli._run(executable, ['autotagger'], self.job, lambda: None, 1, tail=True)
                    self.assertEqual(result, output[-onetagger_cli.OUTPUT_LIMIT:])
                else:
                    with self.assertRaises(ValueError):
                        onetagger_cli._run(executable, ['autotagger'], self.job, lambda: None, 1)
            self.assertEqual(create.call_args.args, ([str(executable), 'autotagger'],))
            self.assertFalse(create.call_args.kwargs.get('shell', False))
            self.assertEqual(create.call_args.kwargs['cwd'], self.job)

    def test_subprocess_is_stopped_and_reaped_if_cancelled_during_the_run(self):
        process = Mock(returncode=None, stdout=BytesIO())
        process.poll.return_value = None
        checkpoints = Mock(side_effect=[None, OperationCancelled('Cancelled during tagging')])
        with patch.object(onetagger_cli.subprocess, 'Popen', return_value=process):
            with self.assertRaises(OperationCancelled):
                onetagger_cli._run(self.root / 'onetagger-cli', ['autotagger'], self.job, checkpoints, 1)
        process.terminate.assert_called_once_with()
        process.wait.assert_called_once_with(timeout=2)


class OneTaggerCatalogLookupTests(TestCase):
    def setUp(self):
        root = TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.executable = make_cli_file(Path(root.name))
        self.evidence = {'schema': 2, 'provider': 'Beatport', 'status': 'matched',
                         'candidates': [{'track_id': '12345678', 'release_id': '1234567',
                                         'artist': 'Synthetic DJ', 'title': 'Synthetic Remix'}]}

    def test_browser_installation_rejects_a_path_outside_its_trusted_roots(self):
        unrelated = self.executable.parent / 'allowed'
        unrelated.mkdir()
        with self.assertRaises(ValueError):
            onetagger_cli.resolve_browser_cli_path(str(self.executable), (unrelated,))
        self.assertEqual(onetagger_cli.resolve_cli_path(str(self.executable)), self.executable)
        self.assertIsNone(onetagger_cli.cli_executable(str(self.executable), allowed_roots=(unrelated,)))

    def test_windows_cli_filename_accepts_download_copies_only(self):
        with patch.object(onetagger_cli.sys, 'platform', 'win32'):
            for name in ('OneTagger-windows-cli (2).exe', 'OneTagger-windows-cli(2).exe', 'onetagger-cli.EXE'):
                self.assertTrue(onetagger_cli._cli_name(name), name)
            for name in ('OneTagger-windows.exe', 'onetagger-cli-new.exe', 'onetagger-cli (2).exe.bak'):
                self.assertFalse(onetagger_cli._cli_name(name), name)

    def test_id_only_request_and_read_only_candidate(self):
        def run(executable, arguments, directory, progress, timeout, *, stdin, failure):
            self.assertEqual(executable, self.executable)
            self.assertEqual(arguments, ['lookup', '--json', '--provider', 'beatport'])
            self.assertEqual(json.load(stdin), {'track_id': '12345678'})
            return json.dumps(self.evidence).encode()

        with patch.dict(os.environ, {'ONETAGGER_BEATPORT_TOKEN': 'offline-fixture'}):
            with patch.object(onetagger_cli, '_run', side_effect=run):
                result = onetagger_cli.run_catalog_lookup('12345678', cli_path=str(self.executable))
        self.assertEqual(result, self.evidence['candidates'][0])

    def test_rejects_different_id_and_malformed_release(self):
        for field, value in [('track_id', '12345679'), ('release_id', 'other')]:
            evidence = deepcopy(self.evidence)
            evidence['candidates'][0][field] = value
            with self.subTest(field=field):
                with patch.dict(os.environ, {'ONETAGGER_BEATPORT_TOKEN': 'offline-fixture'}):
                    with patch.object(onetagger_cli, '_run', return_value=json.dumps(evidence).encode()):
                        with self.assertRaises(ValueError):
                            onetagger_cli.run_catalog_lookup('12345678', cli_path=str(self.executable))

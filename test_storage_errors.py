"""A full or read-only data disk: saved work stays readable, caches are optional and errors name the disk."""

import errno
import json
import shutil
import sqlite3
import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from flask import Flask, jsonify

import app as application
import file_status_cache
import result_cache
import storage_errors
from localization import LANGUAGES, PLACEHOLDERS
from test_support import workspace_client
from workbench_store import Store

FULL_DISK = shutil._ntuple_diskusage(10 * 1024**3, 10 * 1024**3, 0)
ROOMY_DISK = shutil._ntuple_diskusage(10 * 1024**3, 1024**3, 9 * 1024**3)


def unopenable(db, timeout):
    """What SQLite reports when a full disk refuses the -wal and -shm files of a WAL database."""
    raise sqlite3.OperationalError('disk I/O error')


class StorageClassificationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.data = Path(temporary.name)

    def test_full_and_read_only_disks_are_named_with_the_data_folder(self):
        with patch('shutil.disk_usage', return_value=FULL_DISK):
            for error in (
                OSError(errno.ENOSPC, 'No space left on device'),
                sqlite3.OperationalError('database or disk is full'),
                sqlite3.OperationalError('disk I/O error'),
                sqlite3.OperationalError('attempt to write a readonly database'),
            ):
                message = storage_errors.describe(error, self.data)
                self.assertEqual(message.key, storage_errors.FULL, error)
                self.assertEqual(message.params, {'path': str(self.data), 'free': '0 bytes'})
                self.assertEqual(str(message), storage_errors.FULL.format(**message.params))
        with patch('shutil.disk_usage', return_value=ROOMY_DISK):
            # An I/O error with plenty of free space is not a full disk.
            self.assertIsNone(storage_errors.describe(sqlite3.OperationalError('disk I/O error'), self.data))
            for error in (
                sqlite3.OperationalError('attempt to write a readonly database'),
                OSError(errno.EROFS, 'Read-only file system', str(self.data / 'exports' / 'x.zip')),
                OSError(errno.EACCES, 'Permission denied', str(self.data / 'workbench-sidecar.sqlite3')),
            ):
                message = storage_errors.describe(error, self.data)
                self.assertEqual(
                    (message.key, message.params), (storage_errors.READ_ONLY, {'path': str(self.data)}), error
                )
            # A music file or another folder that cannot be written is not a data folder problem.
            self.assertIsNone(
                storage_errors.describe(OSError(errno.EACCES, 'Permission denied', '/elsewhere/a.mp3'), self.data)
            )
            self.assertIsNone(storage_errors.describe(RuntimeError('unrelated'), self.data))
            # The cause is found behind a wrapping exception.
            try:
                try:
                    raise OSError(errno.ENOSPC, 'No space left on device')
                except OSError as error:
                    raise ValueError('The report could not be saved') from error
            except ValueError as wrapped:
                self.assertEqual(storage_errors.describe(wrapped, self.data).key, storage_errors.FULL)
        self.assertEqual(storage_errors.fields('plain text', 'error'), {})

    def test_every_language_has_the_disk_messages_with_their_placeholders(self):
        messages = json.loads((Path(__file__).parent / 'static/locales.json').read_text(encoding='utf-8'))['messages']
        for key in (storage_errors.FULL, storage_errors.READ_ONLY, 'Retry'):
            self.assertEqual(set(messages[key]), set(LANGUAGES) - {'en'}, key)
            for language, text in messages[key].items():
                self.assertEqual(sorted(PLACEHOLDERS.findall(text)), sorted(PLACEHOLDERS.findall(key)), (key, language))


class ReadOnlyFallbackTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / 'workbench-sidecar.sqlite3'
        storage_errors._reported.clear()
        self.store = Store(self.path)
        self.snapshot = self.store.save_snapshot(
            {'tracks': [], 'scope_key': 'synthetic'}, 'Saved before the disk filled'
        )['id']

    def test_saved_work_is_read_when_the_wal_files_cannot_be_created(self):
        with patch('workbench_store.write_ahead_log', unopenable), self.assertLogs('storage_errors', 'WARNING'):
            saved = Store(self.path)
            self.assertEqual([row['id'] for row in saved.snapshots()], [self.snapshot])
            with self.assertRaisesRegex(sqlite3.OperationalError, 'readonly'):
                saved.set_setting('changed', 1)
        # Once the disk has room again, the working database is written as before.
        self.store.set_setting('changed', 2)
        self.assertEqual(self.store.setting('changed'), 2)

    def test_workspace_revision_is_read_on_a_full_disk(self):
        # Every Duplicate review request checks this revision before it answers.
        from metadata_concurrency import saved_revision

        with self.store.connection() as db:
            db.execute("INSERT INTO override_revisions(scope_key,revision) VALUES ('session:synthetic',7)")
        real = sqlite3.connect

        class Refused:
            def execute(self, *args):
                raise sqlite3.OperationalError('disk I/O error')

            def close(self):
                pass

        def connect(database, *args, uri=False, **kwargs):
            return real(database, *args, uri=uri, **kwargs) if uri else Refused()

        with patch('sqlite3.connect', connect), self.assertLogs('storage_errors', 'WARNING'):
            self.assertEqual(saved_revision(self.path, 'session:synthetic'), '7')

    def test_unsaved_changes_in_the_log_are_never_hidden_by_a_read_only_view(self):
        with closing(sqlite3.connect(self.path)) as holder:
            holder.execute('PRAGMA wal_autocheckpoint=0')
            holder.execute("INSERT INTO settings(name,value) VALUES ('pending','1')")
            holder.commit()
            self.assertGreater(self.path.with_name(self.path.name + '-wal').stat().st_size, 0)
            with (
                patch('workbench_store.write_ahead_log', unopenable),
                self.assertRaisesRegex(sqlite3.OperationalError, 'disk I/O'),
            ):
                Store(self.path).snapshots()

    def test_a_locked_database_is_not_read_through_a_stale_view(self):
        def locked(db, timeout):
            raise sqlite3.OperationalError('database is locked')

        with (
            patch('workbench_store.write_ahead_log', locked),
            self.assertRaisesRegex(sqlite3.OperationalError, 'locked'),
        ):
            Store(self.path)


class FullDiskRouteTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.data = Path(temporary.name)
        metadata = {'name': 'Synthetic library', 'version': '6.7.7'}
        self.session = {
            'id': 'b' * 32,
            'name': metadata['name'],
            'metadata': metadata,
            'catalog': SimpleNamespace(metadata=metadata, counts={}, tracks={}, pairs={}),
            'decisions': {},
            'relocations': {},
            'events': [],
            'policy': 'newest',
            'backup_acknowledged': None,
        }
        for name, value in (
            ('DATA', self.data),
            ('sessions', {self.session['id']: self.session}),
            ('active', self.session['id']),
        ):
            patcher = patch.object(application, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        target = patch('export_references.target_info', return_value={'requested': 'auto', 'target': None})
        target.start()
        self.addCleanup(target.stop)
        self.store = Store(self.data / 'workbench-sidecar.sqlite3')
        self.snapshot = self.store.save_snapshot(
            {'tracks': [], 'scope_key': 'synthetic'}, 'Saved before the disk filled'
        )['id']
        self.client = workspace_client(application)

    def full_disk(self):
        stack = patch('workbench_store.write_ahead_log', unopenable)
        stack.start()
        self.addCleanup(stack.stop)
        usage = patch('shutil.disk_usage', return_value=FULL_DISK)
        usage.start()
        self.addCleanup(usage.stop)

    def test_status_keeps_the_token_workspace_and_reports_the_full_disk(self):
        self.full_disk()
        response = self.client.get('/api/status')
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        self.assertEqual(response.json['token'], application.TOKEN)
        self.assertEqual(response.json['session']['id'], self.session['id'])
        self.assertEqual(response.json['storage'], {'data_dir': str(self.data), 'free_bytes': 0, 'low': True})

    def test_status_without_a_readable_working_database_is_degraded_not_lost(self):
        with patch.object(Store, 'edit_state', side_effect=sqlite3.OperationalError('disk I/O error')):
            response = self.client.get('/api/status')
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        self.assertEqual(response.json['token'], application.TOKEN)
        self.assertTrue(response.json['session']['degraded'])
        self.assertEqual(response.json['session']['metadata_override_fields'], 0)
        self.assertIn('storage', response.json)

    def test_library_lab_and_saved_investigations_open_read_only(self):
        self.full_disk()
        lab = self.client.get('/api/lab')
        self.assertEqual(lab.status_code, 200, lab.get_data(as_text=True))
        self.assertEqual([row['id'] for row in lab.json['snapshots']], [self.snapshot])
        investigations = self.client.get('/api/investigations')
        self.assertEqual(investigations.status_code, 200, investigations.get_data(as_text=True))
        self.assertIn('snapshots:' + self.snapshot, [row['key'] for row in investigations.json['items']])
        self.assertEqual(investigations.json['archives'], [])

    def test_a_failed_request_names_the_full_disk_and_its_translation(self):
        failure = sqlite3.OperationalError('database or disk is full')
        with (
            patch.object(application, 'discover_locations', side_effect=failure),
            patch('shutil.disk_usage', return_value=FULL_DISK),
            self.assertLogs(application.app.logger, 'WARNING'),
        ):
            response = self.client.get('/api/discovery')
        self.assertEqual(response.status_code, 507)
        expected = storage_errors.FULL.format(path=str(self.data), free='0 bytes')
        self.assertEqual(response.json['error'], expected)
        self.assertEqual(
            (response.json['error_key'], response.json['error_params']),
            (storage_errors.FULL, {'path': str(self.data), 'free': '0 bytes'}),
        )
        refused = OSError(errno.EROFS, 'Read-only file system', str(self.data / 'discovery' / 'x.json'))
        with (
            patch.object(application, 'discover_locations', side_effect=refused),
            patch('shutil.disk_usage', return_value=ROOMY_DISK),
            self.assertLogs(application.app.logger, 'WARNING'),
        ):
            response = self.client.get('/api/discovery')
        self.assertEqual((response.status_code, response.json['error_key']), (507, storage_errors.READ_ONLY))
        # Other failures keep the generic reply with a reference.
        with (
            patch.object(
                application, 'discover_locations', side_effect=OSError(errno.EACCES, 'Permission denied', '/elsewhere')
            ),
            self.assertLogs(application.app.logger, 'ERROR'),
        ):
            response = self.client.get('/api/discovery')
        self.assertEqual(response.status_code, 500)
        self.assertNotIn('error_key', response.json)

    def test_a_job_that_fills_the_disk_reports_the_classified_message(self):
        def work(progress):
            raise OSError(errno.ENOSPC, 'No space left on device')

        with patch('shutil.disk_usage', return_value=FULL_DISK):
            job = application.launch(work, 'Synthetic job')
            deadline = time.monotonic() + 10
            while application.tasks[job]['status'] == 'running' and time.monotonic() < deadline:
                time.sleep(0.02)
            response = self.client.get('/api/tasks/' + job)
        self.assertEqual(response.json['status'], 'error')
        self.assertEqual(response.json['message'], storage_errors.FULL.format(path=str(self.data), free='0 bytes'))
        self.assertEqual(response.json['message_key'], storage_errors.FULL)
        self.assertEqual(response.json['message_params'], {'path': str(self.data), 'free': '0 bytes'})


class OptionalCacheTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.data = Path(temporary.name)
        # Each storage problem is logged once per process; these tests expect to see it.
        storage_errors._reported.clear()
        self.store = Store(self.data / 'workbench-sidecar.sqlite3')
        self.snapshot = self.store.save_snapshot({'tracks': [], 'scope_key': 'synthetic'}, 'Synthetic')['id']
        flask = Flask(__name__)
        self.owner = SimpleNamespace(DATA=self.data, app=flask)
        self.calls = 0

        @flask.get('/view')
        @result_cache.cached_collection(self.owner)
        def view():
            self.calls += 1
            return jsonify(computed=True)

        self.client = flask.test_client()

    def test_collection_views_are_computed_when_the_cache_cannot_be_used(self):
        refused = sqlite3.OperationalError('database or disk is full')
        with patch('result_cache.connection', side_effect=refused), self.assertLogs('storage_errors', 'WARNING'):
            response = self.client.get('/view?source=snapshot:' + self.snapshot)
        self.assertEqual((response.status_code, response.json, self.calls), (200, {'computed': True}, 1))
        # The signature lookup reads the working database; when that fails the view is computed uncached.
        with patch('result_cache.snapshot_capture', side_effect=sqlite3.OperationalError('disk I/O error')):
            response = self.client.get('/view?source=snapshot:' + self.snapshot)
        self.assertEqual((response.status_code, response.json, self.calls), (200, {'computed': True}, 2))
        # With room again, results are cached as before.
        self.assertEqual(self.client.get('/view?source=snapshot:' + self.snapshot).headers['X-Workbench-Cache'], 'miss')
        self.assertEqual(self.client.get('/view?source=snapshot:' + self.snapshot).headers['X-Workbench-Cache'], 'hit')

    def test_file_statuses_are_returned_when_they_cannot_be_cached(self):
        track = {'id': '1', 'current_path': str(self.data / 'missing.wav')}
        with (
            patch('file_status_cache.inspect_audio_details', return_value={'status': 'missing'}),
            patch.object(self.store, 'connection', side_effect=sqlite3.OperationalError('database or disk is full')),
            self.assertLogs('storage_errors', 'WARNING'),
        ):
            statuses, hits = file_status_cache.inspect(self.owner, {'1': track}, refresh=True, store=self.store)
        self.assertEqual((statuses, hits), ({'1': 'missing'}, {'1': False}))


if __name__ == '__main__':
    unittest.main()

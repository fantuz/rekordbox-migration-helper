"""Background jobs: unplanned failures, late cancellation, the running-job listing and Cancel checkpoints.

Invented data only. Synthetic folders and XML are written to temporary directories.
"""

from contextlib import nullcontext
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

import app as application
import lab_routes
from engine import parse_xml
from library_checks import collection_coverage, metadata_consistency
from media import scan as scan_media
from migration_readiness import export_readiness, tempo_key_review
from storage_audit import scan_storage
from task_control import OperationCancelled
from test_support import workspace_client
from xml_analysis import analyze_xml

TOKEN = {'X-Workbench-Token': application.TOKEN}
REMOTE = {'REMOTE_ADDR': '192.0.2.13'}


class QueuedPool:
    def submit(self, work):
        self.work = work


class JobTestCase(unittest.TestCase):
    def setUp(self):
        for patcher in (
            patch.object(application, 'tasks', {}),
            patch.object(application, 'task_controls', {}),
            patch.object(application, 'pool_jobs', {}),
            patch.object(application.TEMPORARY, 'operation', side_effect=lambda: nullcontext()),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.pool = QueuedPool()
        self.client = workspace_client(application)


class UnplannedFailureTests(JobTestCase):
    def test_an_unplanned_error_shows_a_reference_and_logs_the_traceback(self):
        private = '/home/invented-user/Music/Invented Artist - Invented Title.mp3'

        def work(progress):
            open(private, 'rb')

        job = application.launch(work, 'Checking invented files', self.pool)
        with self.assertLogs(application.app.logger, 'ERROR') as logged:
            self.pool.work()
        state = self.client.get('/api/tasks/' + job).json
        self.assertEqual(state['status'], 'error')
        self.assertRegex(state['reference'], r'^[0-9a-f]{8}$')
        self.assertEqual(state['message'], application.unexpected_message(state['reference']))
        page = self.client.get('/api/tasks/' + job).get_data(as_text=True)
        for detail in ('invented-user', 'Invented Title', 'Errno', 'No such file', 'FileNotFoundError'):
            self.assertNotIn(detail, page)
        # The log names the reference and the job, and holds the traceback with the exception text.
        self.assertEqual(len(logged.records), 1)
        record = logged.records[0]
        self.assertIn(state['reference'], record.getMessage())
        self.assertIn('Checking invented files', record.getMessage())
        self.assertIsNotNone(record.exc_info)
        self.assertIn('Traceback', logged.output[0])
        self.assertIn('FileNotFoundError', logged.output[0])
        self.assertIn(private, logged.output[0])
        self.assertNotIn(job, application.task_controls)

    def test_the_http_handler_and_a_job_use_one_message(self):
        message = application.unexpected_message('0a1b2c3d')
        self.assertIn('Quote reference 0a1b2c3d when reporting it.', message)
        self.assertTrue(message.startswith('Library Workbench could not complete this request'))

    def test_planned_errors_keep_their_own_message_and_are_not_logged(self):
        from werkzeug.exceptions import Conflict

        for error, expected in (
            (ValueError('Choose between one and twenty music folders'), 'Choose between one and twenty music folders'),
            (Conflict('A OneTagger operation is already active'), 'A OneTagger operation is already active'),
            (InterruptedError('Stopping: temporary analysis copies are being cleaned'), 'Stopping'),
        ):
            with self.subTest(error=type(error).__name__):

                def work(progress, error=error):
                    raise error

                job = application.launch(work, 'Working', self.pool)
                with patch.object(application.app.logger, 'error') as log:
                    self.pool.work()
                log.assert_not_called()
                state = application.tasks[job]
                self.assertEqual(state['status'], 'error')
                self.assertIn(expected, state['message'])
                self.assertNotIn('reference', state)


class LateCancelTests(JobTestCase):
    def cancel(self, job):
        return self.client.post('/api/tasks/' + job + '/cancel', json={}, headers=TOKEN)

    def test_a_cancel_after_the_last_checkpoint_reports_cancelled(self):
        def work(progress):
            progress(60, 'Last checkpoint')
            self.cancel(job)
            return {'id': 'saved anyway'}

        job = application.launch(work, 'Working', self.pool)
        self.pool.work()
        self.assertEqual(application.tasks[job]['status'], 'cancelled')
        self.assertNotIn('result', application.tasks[job])

    def test_work_that_ends_its_own_cancel_event_reports_complete(self):
        import threading

        event = threading.Event()

        def work(progress):
            progress(90, 'Retrieving')
            # Work such as a MusicBrainz retrieval sets its own event when it ends.
            event.set()
            return {'id': 'retrieved'}

        job = application.launch(work, 'Working', self.pool, cancel_event=event)
        self.pool.work()
        self.assertEqual(application.tasks[job]['status'], 'complete')
        self.assertEqual(application.tasks[job]['result'], {'id': 'retrieved'})

    def test_work_with_its_own_cancel_event_reports_what_it_kept_after_a_cancel(self):
        import threading

        event = threading.Event()

        def work(progress):
            progress(50, 'Deleting')
            self.cancel(job)
            # This work handles Stop itself and says what was done before it stopped.
            return {'deleted': True, 'reason': 'stopped'}

        job = application.launch(work, 'Working', self.pool, cancel_event=event)
        self.pool.work()
        self.assertTrue(application.tasks[job]['cancel_requested'])
        self.assertEqual(application.tasks[job]['status'], 'complete')
        self.assertEqual(application.tasks[job]['result'], {'deleted': True, 'reason': 'stopped'})

    def test_work_that_finished_before_the_cancel_reports_complete(self):
        job = application.launch(lambda progress: {'id': 'done'}, 'Working', self.pool)
        self.pool.work()
        response = self.client.post('/api/tasks/' + job + '/cancel', json={}, headers=TOKEN)
        self.assertEqual(response.json['status'], 'complete')
        self.assertEqual(application.tasks[job]['result'], {'id': 'done'})


class ActiveTaskListTests(JobTestCase):
    def test_running_jobs_are_listed_for_a_reloaded_page(self):
        running = application.launch(lambda progress: None, 'Running', self.pool)
        local = application.launch(lambda progress: None, 'Local only', QueuedPool(), local_only=True)
        finished_pool = QueuedPool()
        finished = application.launch(lambda progress: 'done', 'Finished', finished_pool)
        finished_pool.work()
        response = self.client.get('/api/tasks?active=1')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers['Cache-Control'], 'no-store')
        listed = {row['id']: row for row in response.json['tasks']}
        self.assertEqual(set(listed), {running, local})
        self.assertEqual(listed[running]['status'], 'running')
        self.assertNotIn(finished, listed)
        remote = self.client.get('/api/tasks?active=1', environ_overrides=REMOTE).json
        self.assertEqual([row['id'] for row in remote['tasks']], [running])
        # Titles may name private folders; the listing carries none.
        self.assertNotIn('Running', response.get_data(as_text=True))

    def test_running_jobs_are_listed_while_the_app_is_stopping(self):
        running = application.launch(lambda progress: None, 'Running', self.pool)
        application.shutdown.requested.set()
        try:
            response = self.client.get('/api/tasks?active=1')
        finally:
            application.shutdown.requested.clear()
        self.assertEqual(response.status_code, 200, response.json)
        self.assertEqual([row['id'] for row in response.json['tasks']], [running])


class Checkpoints:
    """A progress callback that requests Cancel at its first call accepted by ``arm`` and stops at the next one."""

    def __init__(self, arm=lambda *args: True):
        self.arm = arm
        self.calls = []
        self.requested = None
        self.stopped = None

    def __call__(self, *args):
        self.calls.append(args)
        if self.requested is None:
            if self.arm(*args):
                self.requested = time.monotonic()
            return
        self.stopped = time.monotonic()
        raise OperationCancelled('Operation cancelled; completed reports and decisions are kept')

    def assert_honoured(self, test, within=1.0):
        test.assertIsNotNone(self.stopped, 'Cancel was never honoured')
        test.assertLess(self.stopped - self.requested, within)


def invented_tracks(count):
    keys = ('8A', 'Am', '1B', '', 'unknown')
    return [
        {
            'id': str(index),
            'title': f'Invented title {index}',
            'artist': f'Invented Artist {index % 997}' + (' ' if index % 7 == 0 else ''),
            'album': f'Invented album {index % 311}',
            'genre': ('House', 'house', 'Techno')[index % 3],
            'year': 1990 + index % 40,
            'bpm': 120 + index % 20,
            'xml_bpm': 60 + index % 20,
            'grid_bpms': [120 + index % 20],
            'duration': 300,
            'rating': index % 6,
            'tonality': keys[index % len(keys)],
            'manual_cues': index % 3,
            'auto_cues': 1,
            'analysed': bool(index % 2),
            'play_count': index % 4,
            'format': 'MP3',
            'size': 1000 + index,
            'current_path': f'/invented/music/{index % 100}/Invented {index}.mp3',
            'raw_tags': {},
        }
        for index in range(count)
    ]


def invented_xml(path, count):
    with open(path, 'w', encoding='utf-8') as stream:
        stream.write(
            '<?xml version="1.0" encoding="UTF-8"?>\n<DJ_PLAYLISTS Version="1.0.0">'
            '<PRODUCT Name="rekordbox" Version="6.8.5"/>'
            f'<COLLECTION Entries="{count}">'
        )
        for index in range(count):
            stream.write(
                f'<TRACK TrackID="{index + 1}" Name="Invented title {index}" Artist="Invented Artist {index % 997}" '
                f'Album="Invented album" Genre="House" Size="{1000 + index}" TotalTime="300" AverageBpm="124.00" '
                f'Location="file://localhost/invented/music/Invented%20{index}.mp3">'
                '<TEMPO Inizio="0.000" Bpm="124.00" Metro="4/4" Battito="1"/>'
                '<POSITION_MARK Name="" Type="0" Start="1.000" Num="0"/></TRACK>'
            )
        stream.write('</COLLECTION><PLAYLISTS><NODE Type="0" Name="ROOT" Count="0"/></PLAYLISTS></DJ_PLAYLISTS>')


class LargeLibraryCancelTests(unittest.TestCase):
    """Each listed job type stops within about a second of Cancel on 100,000 invented tracks."""

    @classmethod
    def setUpClass(cls):
        cls.tracks = invented_tracks(100_000)
        cls.snapshot = {'tracks': cls.tracks}

    def run_check(self, check):
        checkpoints = Checkpoints()
        with self.assertRaises(OperationCancelled):
            check(checkpoints)
        checkpoints.assert_honoured(self)
        return checkpoints

    def test_library_lab_checks_stop_promptly(self):
        checks = {
            'consistency': lambda c: metadata_consistency(self.snapshot, c),
            'coverage': lambda c: collection_coverage(self.snapshot, checkpoint=c),
            'readiness': lambda c: export_readiness(self.snapshot, 'generic', 'fat32', c),
            'tempo': lambda c: tempo_key_review(self.snapshot, c),
        }
        for kind, check in checks.items():
            with self.subTest(kind=kind):
                self.run_check(check)

    def test_library_lab_checks_report_throughout_and_keep_their_results(self):
        checks = {
            'consistency': lambda c: metadata_consistency(self.snapshot, c),
            'coverage': lambda c: collection_coverage(self.snapshot, checkpoint=c),
            'readiness': lambda c: export_readiness(self.snapshot, 'generic', 'fat32', c),
            'tempo': lambda c: tempo_key_review(self.snapshot, c),
        }
        plain = {
            'consistency': metadata_consistency(self.snapshot),
            'coverage': collection_coverage(self.snapshot),
            'readiness': export_readiness(self.snapshot, 'generic', 'fat32'),
            'tempo': tempo_key_review(self.snapshot),
        }
        for kind, check in checks.items():
            with self.subTest(kind=kind):
                calls = []
                self.assertEqual(check(lambda done, total: calls.append((done, total))), plain[kind])
                # One report every 2,000 tracks of each pass over the library.
                self.assertGreaterEqual(len(calls), 50)
                self.assertTrue(all(0 <= done < total for done, total in calls))
                self.assertEqual([done for done, _ in calls], sorted(done for done, _ in calls))

    def test_xml_analysis_stops_promptly(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / 'invented.xml'
            invented_xml(source, 100_000)
            # Cancel requested while parsing, and again once the track records are being read.
            self.run_check(lambda c: analyze_xml(source, Path(folder) / 'out', c))
            checkpoints = Checkpoints(arm=lambda amount, text: amount >= 35)
            with self.assertRaises(OperationCancelled):
                analyze_xml(source, Path(folder) / 'out', checkpoints)
            checkpoints.assert_honoured(self)
            self.assertFalse((Path(folder) / 'out' / 'report.json').exists())
            # Cancel requested once the second pass is over, while the outputs are written.
            checkpoints = Checkpoints(arm=lambda amount, text: amount >= 75)
            with self.assertRaises(OperationCancelled):
                analyze_xml(source, Path(folder) / 'out', checkpoints)
            checkpoints.assert_honoured(self)
            self.assertFalse((Path(folder) / 'out' / 'report.json').exists())

    def test_xml_parsing_reports_every_two_megabytes(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / 'invented.xml'
            invented_xml(source, 20_000)
            size = source.stat().st_size
            self.assertGreater(size, 6 * 1024**2)
            calls = []
            parse_xml(source, lambda amount, text: calls.append(amount))
            self.assertGreaterEqual(len(calls), size // (2 * 1024**2))
            self.assertTrue(all(15 <= amount <= 35 for amount in calls))


class FolderWalkCancelTests(unittest.TestCase):
    """A walk over folders without audio still reaches Cancel checkpoints."""

    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        cls.root = Path(cls.folder.name) / 'invented-root'
        for directory in range(10):
            target = cls.root / f'folder {directory}'
            target.mkdir(parents=True)
            for index in range(600):
                (target / f'invented {index}.txt').touch()

    @classmethod
    def tearDownClass(cls):
        cls.folder.cleanup()

    def test_storage_comparison_counts_every_entry(self):
        calls = []
        result = scan_storage([{'root': str(self.root)}], lambda *args: calls.append(args))
        self.assertEqual(result['file_locations'], 0)
        # 6,000 files and 11 folders: a checkpoint per 1,000 entries, then the completion report.
        self.assertGreaterEqual(len(calls), 7)
        checkpoints = Checkpoints()
        with self.assertRaises(OperationCancelled):
            scan_storage([{'root': str(self.root)}], checkpoints)
        checkpoints.assert_honoured(self)

    def test_media_inventory_counts_every_entry(self):
        calls = []
        result = scan_media({}, [{'root': str(self.root)}], lambda *args: calls.append(args))
        self.assertEqual(result['file_count'], 0)
        self.assertGreaterEqual(len(calls), 12)
        checkpoints = Checkpoints()
        with self.assertRaises(OperationCancelled):
            scan_media({}, [{'root': str(self.root)}], checkpoints)
        checkpoints.assert_honoured(self)


class LabRouteCheckpointTests(unittest.TestCase):
    def setUp(self):
        from workbench_store import Store

        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        for name, value in (('DATA', root), ('sessions', {}), ('active', None)):
            patcher = patch.object(application, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.store = Store(root / 'workbench-sidecar.sqlite3')
        self.sid = self.store.save_snapshot(
            {'scope_key': 'invented:cancel', 'tracks': invented_tracks(6_000), 'playlists': []}, 'Invented'
        )['id']
        self.client = workspace_client(application)

    def test_checks_pass_their_progress_to_the_job(self):
        for kind in ('consistency', 'coverage', 'readiness', 'tempo'):
            with self.subTest(kind=kind):
                calls = []

                def launch(work, *_args, **_kwargs):
                    work(lambda *args: calls.append(args))
                    return 'invented-job'

                with patch.object(application, 'launch', side_effect=launch):
                    response = self.client.post(
                        '/api/lab/check', json={'kind': kind, 'snapshot': self.sid}, headers=TOKEN
                    )
                self.assertEqual(response.status_code, 200, response.json)
                self.assertGreaterEqual(len(calls), 3)
                self.assertTrue(all(text == lab_routes.LAB_CHECK_TITLES[kind] for _, text in calls), calls)


class LabRouteSaveCancelTests(unittest.TestCase):
    """Saving the findings of a check on 100,000 tracks also honours Cancel, and keeps no part of the report."""

    tracks = 100_000

    def setUp(self):
        from workbench_store import Store

        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        for name, value in (('DATA', root), ('sessions', {}), ('active', None)):
            patcher = patch.object(application, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.store = Store(root / 'workbench-sidecar.sqlite3')
        self.sid = self.store.save_snapshot(
            {'scope_key': 'invented:save', 'tracks': invented_tracks(self.tracks), 'playlists': []}, 'Invented'
        )['id']
        self.client = workspace_client(application)

    def test_a_cancel_while_the_report_is_saved_is_honoured_promptly(self):
        for kind in ('tempo', 'readiness', 'coverage'):
            with self.subTest(kind=kind):
                # Armed once the check is over and its findings are being saved (90% and above).
                checkpoints = Checkpoints(arm=lambda amount, text: amount >= 90)
                outcome = {}

                def launch(work, *_args, **_kwargs):
                    try:
                        work(checkpoints)
                    except OperationCancelled:
                        outcome['cancelled'] = True
                    return 'invented-job'

                with patch.object(application, 'launch', side_effect=launch):
                    response = self.client.post(
                        '/api/lab/check', json={'kind': kind, 'snapshot': self.sid}, headers=TOKEN
                    )
                self.assertEqual(response.status_code, 200, response.json)
                self.assertTrue(outcome.get('cancelled'))
                checkpoints.assert_honoured(self)
                self.assertEqual([report for report in self.store.reports() if report['kind'] == kind], [])


if __name__ == '__main__':
    unittest.main()

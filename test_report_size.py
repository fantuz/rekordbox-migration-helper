"""A findings limit people choose, the Recordbox source budget, and deleting one saved report. Invented data only."""

from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import analysis_audit
import app as application
import lab_routes
import report_limits
import stems_cache
from report_limits import REPORT_ROW_LIMIT
from report_pages import report_download
from stems_cache import RECORDBOX_SOURCE_LIMIT, recordbox_source_matches
from test_large_reports import expected_download, mixed_rows
from test_support import workspace_client
from workbench_store import Store

TOKEN = {'X-Workbench-Token': application.TOKEN}


class RecordboxSourceBudgetTests(unittest.TestCase):
    def matches(self, count):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            tracks = [
                {'id': str(i), 'current_path': str(root / f'd{i % 50}' / f'Invented {i}.wav')} for i in range(count)
            ]
            rows = [{'recordbox_key': 'a' * 24, 'validation': 'recognized', 'format': 'recordbox_stems_v1'}]
            # The budget counts selected source files; reading their metadata is not what this test measures.
            with patch.object(stems_cache, 'selected_source', return_value=('unavailable', None, None)) as read:
                summary = recordbox_source_matches(
                    {'tracks': tracks}, rows, [root], lambda *_: None, time.monotonic() + 60
                )
            return summary, read.call_count

    def test_the_source_check_reads_up_to_fifty_thousand_selected_files(self):
        self.assertEqual(RECORDBOX_SOURCE_LIMIT, 50_000)
        summary, read = self.matches(50_000)
        self.assertEqual((read, summary['source_paths_unavailable']), (50_000, 50_000))
        self.assertTrue(summary['source_check_complete'])
        summary, read = self.matches(50_001)
        self.assertEqual((read, summary['source_paths_unavailable']), (50_000, 50_000))
        self.assertFalse(summary['source_check_complete'])
        # A budget stop is not a deadline stop.
        self.assertFalse(summary['deadline_reached'])


class AppTestCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        for name, value in (('DATA', self.root), ('sessions', {}), ('active', None)):
            patcher = patch.object(application, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.store = Store(self.root / 'workbench-sidecar.sqlite3')
        self.client = workspace_client(application)

    def post(self, path, body, status=200):
        response = self.client.post(path, json=body, headers=TOKEN)
        self.assertEqual(response.status_code, status, response.json)
        return response.json


class ReportLimitSettingTests(AppTestCase):
    def setUp(self):
        super().setUp()
        evidence = {'artist_roles': {}, 'fields': {'ReleaseDate': {'captured': True, 'raw': '2020'}}, 'units': {}}
        tracks = [
            {'id': str(i), 'title': f'Invented {i}', 'current_path': '/invented/a.wav', 'native_evidence': evidence}
            for i in range(7)
        ]
        self.sid = self.store.save_snapshot(
            {'scope_key': 'invented:size', 'tracks': tracks, 'playlists': []}, 'Invented'
        )['id']

    def info(self):
        response = self.client.get('/api/lab')
        self.assertEqual(response.status_code, 200)
        return response.json

    def check(self, kind, **extra):
        """Run a check through the route; the job runs at once in this thread."""
        result = {}

        def launch(work, *_args, **_kwargs):
            result.update(work(lambda *_: None))
            return 'invented-job'

        with patch.object(application, 'launch', side_effect=launch):
            self.post('/api/lab/check', {'kind': kind, 'snapshot': self.sid, **extra})
        return self.store.report(result['id'], all_rows=True)

    def test_the_default_is_fifty_thousand_and_every_choice_states_its_cost(self):
        self.assertEqual(REPORT_ROW_LIMIT, 50_000)
        self.assertEqual(report_limits.REPORT_ROW_LIMITS[0], REPORT_ROW_LIMIT)
        info = self.info()
        self.assertEqual(info['report_row_limit'], 50_000)
        choices = info['report_row_limits']
        self.assertEqual([choice['limit'] for choice in choices], [50_000, 100_000, 250_000, 500_000])
        self.assertEqual([choice['default'] for choice in choices], [True] + [False] * (len(choices) - 1))
        for choice in choices:
            low, high = choice['disk_bytes']
            # Measured on invented reports: 1.4 to 2.3 KB of database per finding kept.
            self.assertTrue(1_400 * choice['limit'] <= low <= high <= 2_300 * choice['limit'], choice)
            # A check holds the findings it keeps until they are saved. Measured as resident memory on invented
            # libraries and caches: 490 bytes (STEMS eligibility) to 2,230 (provider manifest entries) per finding.
            low, high = choice['memory_bytes']
            self.assertTrue(450 * choice['limit'] <= low < high, choice)
            self.assertTrue(2_200 * choice['limit'] <= high <= 2_300 * choice['limit'], choice)
            self.assertGreater(choice['save_seconds'], 0)
            self.assertGreater(choice['view_seconds'], 0)
        # Folder checks keep their per-file findings whatever the limit; the setting names the inventory bound.
        import inspect

        default = inspect.signature(analysis_audit.audit_assets).parameters['max_files'].default
        self.assertEqual(info['inventory_file_limit'], default)
        self.assertEqual(default, 300_000)

    def test_only_an_offered_limit_is_kept(self):
        refused = [49_999, 50_000.0, 100_000.0, '100000', True, None, -1, 0, 10**9, 1_000_000, [100_000], {}]
        for value in refused:
            with self.subTest(value=value):
                answer = self.post('/api/lab/report-limit', {'limit': value}, status=400)
                self.assertEqual(answer['error'], 'Choose one of the offered findings limits')
                self.assertEqual(self.info()['report_row_limit'], 50_000)
        self.post('/api/lab/report-limit', {}, status=400)
        self.assertIsNone(self.store.setting('report_row_limit'))
        for value in (50_000, 100_000, 250_000, 500_000):
            with self.subTest(value=value):
                self.assertEqual(self.post('/api/lab/report-limit', {'limit': value}), {'report_row_limit': value})
                self.assertEqual(self.info()['report_row_limit'], value)
                self.assertEqual(self.store.setting('report_row_limit'), value)

    def test_a_stored_value_that_is_not_offered_reads_as_the_default(self):
        for stored in (123, '250000', 250_000.0, True, None, [1]):
            with self.subTest(stored=stored):
                self.store.set_setting('report_row_limit', stored)
                self.assertEqual(self.info()['report_row_limit'], 50_000)
                self.assertEqual(self.check('source_insights')['summary']['row_limit'], 50_000)

    def test_the_chosen_limit_reaches_every_capped_job(self):
        seen = {}

        def recorder(name, result):
            def run(*_args, max_rows, **_kwargs):
                seen[name] = max_rows
                return result

            return run

        audit = ({'scope_warnings': []}, [])
        self.post('/api/lab/report-limit', {'limit': 250_000})
        with (
            patch.object(lab_routes, 'source_insights', recorder('source_insights', ({}, []))),
            patch.object(lab_routes, 'stems_report', recorder('stems', ({}, []))),
            patch.object(lab_routes, 'audit_assets', recorder('audit', audit)),
        ):
            self.check('source_insights')
            self.check('stems', profile={'enabled': 'enabled'})
            self.check('formats', paths=[str(self.root)])
            seen['formats'] = seen.pop('audit')
            self.check('assets', paths=[str(self.root)])
        self.assertEqual(seen, {'source_insights': 250_000, 'stems': 250_000, 'formats': 250_000, 'audit': 250_000})

    def test_a_new_limit_applies_to_new_reports_only(self):
        self.post('/api/lab/report-limit', {'limit': 100_000})
        first = self.check('source_insights')
        self.assertEqual(first['summary']['row_limit'], 100_000)
        stems = self.check('stems', profile={'enabled': 'enabled', 'mode': 'performance'})
        self.assertEqual(stems['summary']['stems_eligibility']['row_limit'], 100_000)
        self.post('/api/lab/report-limit', {'limit': 50_000})
        self.assertEqual(self.store.report(first['id'])['summary']['row_limit'], 100_000)
        self.assertEqual(self.check('source_insights')['summary']['row_limit'], 50_000)

    def test_a_check_keeps_the_limit_it_started_with(self):
        jobs = []
        with patch.object(application, 'launch', side_effect=lambda work, *_a, **_k: jobs.append(work) or 'job'):
            self.post('/api/lab/check', {'kind': 'source_insights', 'snapshot': self.sid})
        self.post('/api/lab/report-limit', {'limit': 500_000})
        saved = jobs[0](lambda *_: None)
        self.assertEqual(saved['summary']['row_limit'], 50_000)


class ReportDeletionTests(AppTestCase):
    def setUp(self):
        super().setUp()
        import report_removal

        self.removal = report_removal
        self.keep = self.store.save_report('stems', ['invented-a'], {'name': 'kept'}, mixed_rows(300, True))['id']
        self.victim = self.store.save_report(
            'source_insights', ['invented-b'], {'name': 'deleted'}, mixed_rows(2_000, False)
        )['id']
        self.other = self.store.save_report('formats', ['invented-c'], {'name': 'kept too'}, mixed_rows(40, False))[
            'id'
        ]

    def tables(self):
        with closing(sqlite3.connect(self.store.path)) as db:
            return {
                table: dict(db.execute(f'SELECT {column},count(*) FROM {table} GROUP BY {column}').fetchall())
                for table, column in (('reports', 'id'), ('report_rows', 'report_id'), ('report_facets', 'report_id'))
            }

    def preview(self, identity=None):
        return self.post(f'/api/lab/reports/{identity or self.victim}/delete-preview', {})

    def delete(self, identity=None, status=200, **body):
        """Delete through the route; the job runs at once in this thread and its result is returned."""
        result = {}

        def launch(work, _message, *args, cancel_event=None, **_kwargs):
            result.update(work(lambda *_: None))
            return 'invented-job'

        with patch.object(application, 'launch', side_effect=launch):
            answer = self.post(f'/api/lab/reports/{identity or self.victim}/delete', body, status=status)
        return answer, result

    def test_the_preview_names_the_report_its_findings_and_its_size(self):
        preview = self.preview()
        self.assertEqual(
            {key: preview[key] for key in ('id', 'kind', 'rows')},
            {'id': self.victim, 'kind': 'source_insights', 'rows': 2_000},
        )
        with self.store.connection() as db:
            created = db.execute('SELECT created FROM reports WHERE id=?', (self.victim,)).fetchone()[0]
            text = db.execute(
                'SELECT sum(length(CAST(payload AS BLOB))+length(CAST(search_text AS BLOB))) FROM report_rows WHERE report_id=?',
                (self.victim,),
            ).fetchone()[0]
        self.assertEqual(preview['created'], created)
        self.assertGreaterEqual(preview['bytes'], text)
        self.assertEqual(len(preview['token']), 64)
        self.assertEqual(preview['file_bytes'], self.removal.database_bytes(self.store.path))
        self.assertGreater(preview['needed_bytes'], 0)
        self.assertIsInstance(preview['room'], bool)
        self.assertEqual(
            self.post('/api/lab/reports/' + 'f' * 32 + '/delete-preview', {}, status=400)['error'], 'Report not found'
        )

    def test_only_the_chosen_report_is_deleted(self):
        before = self.tables()
        kept_pages = {
            identity: expected_download(self.store, identity, {'sort': 'title'}) for identity in (self.keep, self.other)
        }
        snapshot = self.store.save_snapshot({'scope_key': 'invented:delete', 'tracks': [], 'playlists': []}, 'Kept')[
            'id'
        ]
        self.store.set_setting('report_row_limit', 100_000)
        answer, result = self.delete(token=self.preview()['token'], confirmed=True)
        self.assertEqual(answer, {'job': 'invented-job'})
        self.assertTrue(result['deleted'])
        self.assertEqual(result['rows'], 2_000)
        after = self.tables()
        for table in before:
            expected = {identity: count for identity, count in before[table].items() if identity != self.victim}
            self.assertEqual(after[table], expected, table)
        for identity, document in kept_pages.items():
            self.assertEqual(expected_download(self.store, identity, {'sort': 'title'}), document)
        self.assertEqual(self.store.snapshot(snapshot)['scope_key'], 'invented:delete')
        self.assertEqual(self.store.setting('report_row_limit'), 100_000)
        self.assertEqual(self.client.get('/api/lab/reports/' + self.victim).status_code, 400)
        self.assertNotIn(self.victim, [report['id'] for report in self.client.get('/api/lab').json['reports']])

    def test_nothing_is_deleted_without_the_confirmed_preview(self):
        before = self.tables()
        token = self.preview()['token']
        for body in (
            {},
            {'token': token},
            {'token': token, 'confirmed': 'yes'},
            {'token': 'é' * 64, 'confirmed': True},
            {'token': token.upper(), 'confirmed': True},
            {'token': [token], 'confirmed': True},
            {'token': 'f' * 64, 'confirmed': True},
            {'confirmed': True},
        ):
            with self.subTest(body=body):
                self.delete(status=400, **body)
                self.assertEqual(self.tables(), before)
        # A preview names one report; it does not delete another.
        self.delete(self.other, status=400, token=token, confirmed=True)
        self.delete('f' * 32, status=400, token=token, confirmed=True)
        self.assertEqual(self.tables(), before)

    def test_a_report_that_other_saved_work_uses_is_kept(self):
        before = self.tables()
        token = self.preview()['token']
        plans = {'p' * 32: {'kind': 'migration', 'updated': '2026-12-01', 'report': {'id': self.victim}}}
        # Plans that are not what a journey saves do not hide the one that uses this report.
        plans.update({'q' * 32: 'not a plan', 'r' * 32: {'kind': 'migration', 'report': 'x'}})
        self.store.set_setting('journey_plans', plans)
        answer, _ = self.delete(status=400, token=token, confirmed=True)
        self.assertIn('Saved investigations', answer['error'])
        # The kind of saved work and its English name; the page translates the name.
        self.assertEqual(self.preview()['used_by'], [{'journey': 'migration', 'title': 'Migrate a library'}])
        self.assertEqual(self.tables(), before)
        self.store.set_setting('journey_plans', {})
        lineage = {
            'scope_key': 'cleanup:invented',
            'tracks': [],
            'playlists': [],
            'cleanup_lineage': {'parent_snapshot_id': 'x', 'report_id': self.victim},
        }
        self.store.save_snapshot(lineage, 'Invented cleanup')
        preview = self.preview()
        self.assertEqual(preview['used_by'], [{'snapshot': 'Invented cleanup'}])
        self.assertIn('Saved investigations', preview['blocked'])
        self.delete(status=400, token=token, confirmed=True)
        self.assertEqual(self.tables(), before)

    def test_guided_journeys_are_named_by_their_template(self):
        from journey_templates import TEMPLATES

        kind = next(iter(TEMPLATES))
        self.store.set_setting('journey_plans', {'g' * 32: {'kind': kind, 'report': {'id': self.victim}}})
        self.assertEqual(self.preview()['used_by'], [{'journey': kind, 'title': TEMPLATES[kind]['title']}])

    def test_the_room_check_looks_where_sqlite_writes_its_temporary_copy(self):
        folder = self.removal.temporary_folder
        with tempfile.TemporaryDirectory() as first, tempfile.TemporaryDirectory() as second:
            # Unix and macOS: SQLITE_TMPDIR, then TMPDIR, then the first usable of /var/tmp, /usr/tmp and /tmp.
            self.assertEqual(folder('linux', {'SQLITE_TMPDIR': first, 'TMPDIR': second}), first)
            self.assertEqual(folder('darwin', {'TMPDIR': second}), second)
            with (
                patch.object(self.removal.os.path, 'isdir', return_value=True),
                patch.object(self.removal.os, 'access', return_value=True),
            ):
                self.assertEqual(folder('linux', {}), '/var/tmp')
            # Windows: TMP, then TEMP, then USERPROFILE, as GetTempPath reads them.
            self.assertEqual(folder('win32', {'TEMP': second, 'TMP': first}), first)
            self.assertEqual(folder('win32', {'TEMP': second, 'SQLITE_TMPDIR': first}), second)

    def test_a_cleanup_report_is_deleted_only_from_this_computer(self):
        cleanup = self.store.save_report('collection cleanup', [], {}, mixed_rows(5, False))['id']
        remote = {'REMOTE_ADDR': '192.0.2.10'}
        response = self.client.post(
            f'/api/lab/reports/{cleanup}/delete-preview', json={}, headers=TOKEN, environ_base=remote
        )
        self.assertEqual(response.status_code, 403)
        token = self.preview(cleanup)['token']
        response = self.client.post(
            f'/api/lab/reports/{cleanup}/delete',
            json={'token': token, 'confirmed': True},
            headers=TOKEN,
            environ_base=remote,
        )
        self.assertEqual(response.status_code, 403)
        self.assertIn(cleanup, self.tables()['reports'])

    def test_a_download_in_progress_ends_with_the_whole_report(self):
        expected = expected_download(self.store, self.victim, {})
        connection, pieces = report_download(self.store.path, self.victim, {})
        first = next(pieces)
        self.delete(token=self.preview()['token'], confirmed=True)
        self.assertNotIn(self.victim, self.tables()['reports'])
        self.assertEqual(first + b''.join(pieces), expected)

    def test_a_report_being_written_is_never_deleted_in_part(self):
        writing = threading.Event()
        go_on = threading.Event()

        class Rows(list):
            """Findings that pause halfway through being saved."""

            def __iter__(self):
                for n, row in enumerate(list.__iter__(self)):
                    if n == 250:
                        writing.set()
                        go_on.wait(10)
                    yield row

        saved = {}
        rows = Rows(mixed_rows(500, False))
        writer = threading.Thread(target=lambda: saved.update(self.store.save_report('stems', [], {}, rows)))
        identity = 'e' * 32
        with patch('workbench_store.uuid4') as new_id:
            new_id.return_value.hex = identity
            writer.start()
            self.assertTrue(writing.wait(10))
            # The report being written is not visible yet, so it cannot be named for deletion.
            self.post(f'/api/lab/reports/{identity}/delete-preview', {}, status=400)
            token = self.preview()['token']
            deleting = threading.Thread(target=lambda: self.delete(token=token, confirmed=True))
            deleting.start()
            time.sleep(0.2)
            self.assertTrue(deleting.is_alive())
            go_on.set()
            writer.join(10)
            deleting.join(30)
        self.assertEqual(saved['rows'], 500)
        tables = self.tables()
        self.assertEqual((tables['report_rows'][identity], identity in tables['report_facets']), (500, True))
        self.assertNotIn(self.victim, tables['reports'])

    def test_disk_space_is_given_back_when_the_disk_has_room(self):
        big = self.store.save_report('stems', [], {}, mixed_rows(20_000, False))['id']
        with closing(sqlite3.connect(self.store.path)) as db:
            db.execute('PRAGMA wal_checkpoint(TRUNCATE)')
        before = self.removal.database_bytes(self.store.path)
        _, result = self.delete(big, token=self.preview(big)['token'], confirmed=True)
        self.assertEqual((result['compacted'], result['reason']), (True, 'compacted'))
        self.assertEqual(result['file_bytes_before'], before)
        self.assertEqual(result['file_bytes_after'], self.removal.database_bytes(self.store.path))
        self.assertLess(result['file_bytes_after'], before - 10_000_000)
        self.assertGreater(result['freed_bytes'], 10_000_000)

    def test_without_room_the_space_stays_free_inside_the_file(self):
        big = self.store.save_report('stems', [], {}, mixed_rows(20_000, False))['id']
        with closing(sqlite3.connect(self.store.path)) as db:
            db.execute('PRAGMA wal_checkpoint(TRUNCATE)')
        before = self.removal.database_bytes(self.store.path)
        tiny = type('usage', (), {'free': 1024})()
        with patch.object(self.removal.shutil, 'disk_usage', return_value=tiny):
            _, result = self.delete(big, token=self.preview(big)['token'], confirmed=True)
        self.assertEqual((result['deleted'], result['compacted'], result['reason']), (True, False, 'no_room'))
        self.assertGreater(result['freed_bytes'], 10_000_000)
        self.assertGreaterEqual(self.removal.database_bytes(self.store.path), before - 1_000_000)
        with self.store.connection() as db:
            self.assertIsNone(db.execute('SELECT 1 FROM reports WHERE id=?', (big,)).fetchone())

    def test_a_stop_during_compaction_keeps_the_deletion_and_the_file(self):
        big = self.store.save_report('stems', [], {}, mixed_rows(20_000, False))['id']
        token = self.preview(big)['token']
        with closing(sqlite3.connect(self.store.path)) as db:
            db.execute('PRAGMA wal_checkpoint(TRUNCATE)')
        before = self.removal.database_bytes(self.store.path)

        class LateStop:
            """Asked to stop after the compaction has started."""

            calls = 0

            def is_set(self):
                self.calls += 1
                return self.calls > 3

        stop = LateStop()
        with patch.object(self.removal, "COMPACT_CHECK_STEPS", 1):
            result = self.removal.delete_report(self.store.path, big, token, lambda *_: None, stop, lambda: False)
        self.assertEqual((result['deleted'], result['compacted'], result['reason']), (True, False, 'stopped'))
        self.assertGreater(stop.calls, 3)
        self.assertGreaterEqual(self.removal.database_bytes(self.store.path), before - 1_000_000)
        with closing(sqlite3.connect(self.store.path)) as db:
            self.assertEqual(db.execute('PRAGMA integrity_check').fetchone()[0], 'ok')
            self.assertIsNone(db.execute('SELECT 1 FROM reports WHERE id=?', (big,)).fetchone())
            self.assertEqual(
                db.execute('SELECT count(*) FROM report_rows WHERE report_id=?', (self.keep,)).fetchone()[0], 300
            )

    def test_a_stop_after_the_deletion_reports_the_deletion_through_the_job_framework(self):
        from contextlib import nullcontext

        class Queued:
            def submit(self, work):
                self.work = work

        for patcher in (
            patch.object(application, 'tasks', {}),
            patch.object(application, 'task_controls', {}),
            patch.object(application, 'pool_jobs', {}),
            patch.object(application.TEMPORARY, 'operation', side_effect=lambda: nullcontext()),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        pool = Queued()
        real = application.launch

        def launch(work, message, *args, **kwargs):
            kwargs.pop('pool', None)
            return real(work, message, pool, **kwargs)

        with patch.object(application, 'launch', side_effect=launch):
            job = self.post(
                f'/api/lab/reports/{self.victim}/delete', {'token': self.preview()['token'], 'confirmed': True}
            )['job']

        def busy():
            # The person selects Stop once the report itself is deleted, while the file would be compacted.
            self.client.post('/api/tasks/' + job + '/cancel', json={}, headers=TOKEN)
            return False

        with patch.object(application, 'lab_jobs_active', busy, create=True):
            pool.work()
        state = application.tasks[job]
        self.assertTrue(state['cancel_requested'])
        self.assertEqual(state['status'], 'complete', state.get('message'))
        self.assertEqual((state['result']['deleted'], state['result']['reason']), (True, 'stopped'))
        with closing(sqlite3.connect(self.store.path)) as db:
            self.assertIsNone(db.execute('SELECT 1 FROM reports WHERE id=?', (self.victim,)).fetchone())

    def test_compaction_is_skipped_while_lookups_write_to_the_database(self):
        big = self.store.save_report('stems', [], {}, mixed_rows(5_000, False))['id']
        token = self.preview(big)['token']
        with patch.object(application, 'lab_jobs_active', return_value=True, create=True):
            _, result = self.delete(big, token=token, confirmed=True)
        self.assertEqual((result['deleted'], result['compacted'], result['reason']), (True, False, 'busy'))

    def test_the_delete_is_kept_with_the_database_schema_an_earlier_version_reads(self):
        self.delete(token=self.preview()['token'], confirmed=True)
        with closing(sqlite3.connect(self.store.path)) as db:
            tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            self.assertEqual(db.execute('PRAGMA auto_vacuum').fetchone()[0], 0)
        self.assertLessEqual({'reports', 'report_rows', 'report_facets', 'settings', 'snapshots'}, tables)


class ChartExportTests(AppTestCase):
    def test_a_report_that_is_not_a_chart_draft_is_refused_before_its_rows_are_read(self):
        identity = self.store.save_report('source_insights', ['invented'], {'name': 'lab'}, mixed_rows(500, False))[
            'id'
        ]
        with patch.object(Store, 'report', side_effect=AssertionError('rows read')) as read:
            answer = self.post('/api/intelligence/chart/export', {'report_id': identity, 'reviewed': True}, status=400)
        self.assertEqual(answer['error'], 'Choose a chart draft')
        read.assert_not_called()
        answer = self.post('/api/intelligence/chart/export', {'report_id': 'missing', 'reviewed': True}, status=400)
        self.assertEqual(answer['error'], 'Report not found')


if __name__ == '__main__':
    unittest.main()

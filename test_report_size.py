"""A findings limit people choose and the Recordbox source budget. Invented data only."""

from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

import app as application
import lab_routes
import report_limits
import stems_cache
from report_limits import REPORT_ROW_LIMIT
from stems_cache import RECORDBOX_SOURCE_LIMIT, recordbox_source_matches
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
            self.assertGreater(choice['save_seconds'], 0)
            self.assertGreater(choice['view_seconds'], 0)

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


if __name__ == '__main__':
    unittest.main()

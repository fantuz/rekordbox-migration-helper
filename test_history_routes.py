"""Library history routes (design 2026-12-13, "Routes")."""

from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import unittest

import app as application
import history_fixture
from analyzer import analyze_folder
from test_support import workspace_client

REPORT = 'c' * 32


class HistoryRouteTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / 'rekordbox'
        self.expected = history_fixture.thirteenth_december(self.source)
        self.data = self.root / 'data'
        report = analyze_folder(
            str(self.source),
            self.data / 'analyzers' / REPORT,
            lambda *_: None,
            snapshot_root=self.root / 'temporary',
            history_store_path=self.data / 'workbench-sidecar.sqlite3',
        )
        self.assertTrue(report['history_available'])
        patcher = patch.object(application, 'DATA', self.data)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.client = workspace_client(application)
        self.token = {'X-Workbench-Token': application.TOKEN}

    def test_unknown_filters_are_parameters_not_message_keys(self):
        response = self.client.get('/api/history?source=capture:' + REPORT + '&kinds=wrong,other')
        self.assertEqual(response.status_code, 400, response.json)
        self.assertEqual(response.json['error_key'], 'Unknown filter: {filters}')
        self.assertEqual(response.json['error_params'], {'filters': 'wrong, other'})
        self.assertEqual(response.json['error'], 'Unknown filter: wrong, other')

    def test_history_summary_for_fixture_capture(self):
        response = self.client.get('/api/history?source=capture:' + REPORT + '&range=all')
        self.assertEqual(response.status_code, 200, response.json)
        body = response.json
        self.assertEqual(body['library']['dbid'], history_fixture.DBID)
        self.assertEqual(
            [row['name'] for row in body['backups']], ['master.backup.20261212.db', 'master.backup.20261213.db']
        )
        labels = self.expected['labels']
        removals = [batch for batch in body['batches'] if batch['kind'].startswith('removed_')]
        self.assertTrue(removals)
        for batch in removals:
            self.assertEqual({labels[identity][0] for identity in batch['entry_ids']}, {batch['label']}, batch)
        self.assertEqual(
            sum(batch['count'] for batch in removals), sum(1 for _l in labels if _l not in ('local', 'keep_raw'))
        )
        counted = {}
        for point in body['timeline']:
            counted[point['label']] = counted.get(point['label'], 0) + point['count']
        self.assertEqual(sum(counted.values()), sum(batch['count'] for batch in body['batches']))
        self.assertEqual(body['sessions'][-1]['start_source'], 'startup_file')
        # The series ends on the capture's own day (UTC), whichever day the test runs.
        self.assertEqual(body['size_series']['days'][-1], body['captured_at'][:10])
        here = self.client.get(
            '/api/history?source=capture:' + REPORT + '&range=all&where=here&kinds=removed_cloud'
        ).json
        self.assertTrue(here['batches'])
        self.assertTrue(all(batch['label'] == 'here' and batch['kind'] == 'removed_cloud' for batch in here['batches']))
        batch = here['batches'][0]
        entries = self.client.get('/api/history/batch/' + batch['id'] + '?source=capture:' + REPORT).json
        self.assertEqual(entries['total'], batch['count'])
        self.assertEqual({entry['label'] for entry in entries['entries']}, {'here'})
        self.assertTrue(all('copies' in entry and 'title' in entry for entry in entries['entries']))
        self.assertEqual(self.client.get('/api/history?source=capture:nope').status_code, 400)

    def test_track_history_for_removed_cloud_entry(self):
        response = self.client.get('/api/history/track/raw?source=capture:' + REPORT)
        self.assertEqual(response.status_code, 200, response.json)
        body = response.json
        self.assertEqual(body['removal']['label'], 'here')
        self.assertEqual(body['removal']['service'], 'dropbox')
        self.assertIn('keep_raw', [copy['id'] for copy in body['copies']])
        self.assertEqual(body['entry']['title'], 'Wrong File')
        self.assertEqual(body['journal'], [])
        active = self.client.get('/api/history/track/keep_raw?source=capture:' + REPORT).json
        self.assertIsNone(active['removal'])
        self.assertEqual(active['entry']['title'], 'Wrong File')

    def test_plan_upload_compares_by_id(self):
        plan = json.dumps({'REMOVE': ['raw', 'never-removed']}).encode()
        response = self.client.post(
            '/api/history/plan',
            data={'source': 'capture:' + REPORT, 'file': (BytesIO(plan), 'plan.json')},
            headers=self.token,
            content_type='multipart/form-data',
        )
        self.assertEqual(response.status_code, 200, response.json)
        body = response.json
        self.assertIn('raw', body['done_as_planned'])
        self.assertEqual(body['planned_not_done'], ['never-removed'])
        self.assertIn('burst1', body['done_not_planned'])
        self.assertNotIn('raw', body['without_copy'])

    def test_plan_check_guards_xml_paths_and_offers_the_playlist(self):
        plan = json.dumps(['local', 'raw']).encode()
        body = self.client.post(
            '/api/history/plan',
            data={'source': 'capture:' + REPORT, 'file': (BytesIO(plan), 'plan.json')},
            headers=self.token,
            content_type='multipart/form-data',
        ).json
        self.assertEqual([row['id'] for row in body['guard']['listable']], ['local'])
        self.assertEqual(body['guard']['not_active'], ['raw'])
        response = self.client.post(
            '/api/history/plan/xml',
            data={'source': 'capture:' + REPORT, 'file': (BytesIO(plan), 'plan.json')},
            headers=self.token,
            content_type='multipart/form-data',
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn('attachment', response.headers['Content-Disposition'])
        self.assertIn(b'file://localhost/C:/Users/here/Music/edited.mp3', response.data)

    def test_settings_validate_folder_and_require_token(self):
        self.assertEqual(self.client.get('/api/history/settings').json, {'auto_capture': True, 'library_folder': ''})
        refused = self.client.post('/api/history/settings', json={'auto_capture': False})
        self.assertEqual(refused.status_code, 403)
        wrong = self.client.post('/api/history/settings', json={'library_folder': str(self.root)}, headers=self.token)
        self.assertEqual(wrong.status_code, 400)
        self.assertEqual(wrong.json['error'], 'Choose the folder of a saved source capture.')
        # A folder that holds master.db but was never captured is refused too: only captured folders are watched.
        other = self.root / 'other'
        other.mkdir()
        (other / 'master.db').write_bytes((self.source / 'master.db').read_bytes())
        uncaptured = self.client.post('/api/history/settings', json={'library_folder': str(other)}, headers=self.token)
        self.assertEqual(uncaptured.status_code, 400)
        # Captures record the resolved folder (on macOS /var is /private/var).
        (folder,) = self.client.get('/api/history/sources').json['folders']
        self.assertEqual(Path(folder), self.source.resolve())
        saved = self.client.post(
            '/api/history/settings',
            json={'auto_capture': False, 'library_folder': folder},
            headers=self.token,
        )
        self.assertEqual(saved.status_code, 200, saved.json)
        self.assertEqual(saved.json, {'auto_capture': False, 'library_folder': folder})
        self.assertEqual(self.client.get('/api/history/settings').json['auto_capture'], False)
        sources = self.client.get('/api/history/sources').json['sources']
        self.assertEqual([row['source'] for row in sources], ['capture:' + REPORT])

    def test_dropbox_check_runs_as_a_job_and_reports_not_checked_without_attachment(self):
        import time

        response = self.client.post('/api/history/dropbox', json={'source': 'capture:' + REPORT}, headers=self.token)
        self.assertEqual(response.status_code, 200, response.json)
        job = response.json['job']
        for _attempt in range(200):
            if application.tasks[job]['status'] != 'running':
                break
            time.sleep(0.02)
        self.assertEqual(application.tasks[job]['status'], 'complete')
        states = application.tasks[job]['result']['states']
        self.assertEqual(set(states.values()), {'not_checked'})
        self.assertIn('raw', states)

    def test_summary_reports_paused_automatic_captures(self):
        from types import SimpleNamespace

        self.assertIsNone(self.client.get('/api/history?source=capture:' + REPORT).json['paused'])
        largest = [{'kind': 'analyzers', 'name': REPORT, 'bytes': 900, 'path': None}]
        watcher = SimpleNamespace(
            space={'state': 'low', 'free_ratio': 0.05, 'largest_user_items': largest, 'steps': []}
        )
        with patch.object(application, 'HISTORY_WATCHER', watcher):
            paused = self.client.get('/api/history?source=capture:' + REPORT).json['paused']
        self.assertEqual(paused, {'state': 'low', 'free_ratio': 0.05, 'largest_user_items': largest})


if __name__ == '__main__':
    unittest.main()

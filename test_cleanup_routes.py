"""Exercise the application’s existing task, authorization and saved-report interfaces together."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import app as application
from test_cleanup_review import Inspector, collection, track
from workbench_store import Store


class CleanupRouteTests(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        data = Path(folder)
        for name, value in [('DATA', data), ('sessions', {}), ('tasks', {}), ('task_controls', {}), ('active', None),
                            ('executor', SimpleNamespace(submit=lambda callback: callback()))]:
            self.enterContext(patch.object(application, name, value))
        self.store = Store(data / 'workbench-sidecar.sqlite3')
        self.source = self.snapshot('Original')
        self.client = application.app.test_client()
        self.token = {'X-Workbench-Token': application.TOKEN}
        self.remote = {'REMOTE_ADDR': '192.0.2.3'}

    def snapshot(self, label):
        paths = ['C:/Users/dj/Dropbox/Library/song.wav', '/Volumes/DJ/Audio/two.wav', '/Volumes/DJ/Audio/three.wav']
        tracks = [dict(id=str(i), current_path=p, title='Title ' + str(i), size=42) for i, p in enumerate(paths)]
        payload = dict(schema=1, scope_key='fixture:' + label, tracks=tracks, playlists=[], capabilities={})
        return 'snapshot:' + self.store.save_snapshot(payload, label)['id']

    def test_authorized_scan_scoped_filters_and_local_tasks(self):
        base = '/api/collection-cleanup'
        body = {'source': self.source}
        self.assertEqual(self.client.post(base + '/scan', json=body).status_code, 403)
        self.assertEqual(self.client.post(base + '/scan', headers=self.token, json=body,
                                          environ_overrides=self.remote).status_code, 403)
        created = self.client.post(base + '/scan', headers=self.token, json=body)
        self.assertEqual(created.status_code, 200, created.json)
        url = '/api/tasks/' + created.json['job']
        self.assertEqual(self.client.get(url, environ_overrides=self.remote).status_code, 403)
        self.assertEqual(self.client.post(url + '/cancel', headers=self.token, environ_overrides=self.remote).status_code, 403)
        job = self.client.get(url).json
        self.assertEqual(job['status'], 'complete', job)
        report = job['result']['id']
        scoped_url = base + '/' + report
        listed = self.client.get(base, query_string=body).json['reports']
        self.assertEqual([r['id'] for r in listed], [report])
        self.assertIn('incomplete_capture', listed[0]['summary']['gates'])
        filtered = self.client.get(scoped_url, query_string={**body, 'candidate':'protected', 'volume':'/Volumes/DJ',
                                                             'os':'macOS', 'offset':1, 'limit':1}).json
        self.assertEqual(filtered['total'], 2)
        self.assertEqual([r['id'] for r in filtered['rows']], ['2'])
        cloud = self.client.get(scoped_url, query_string={**body, 'status':'cloud', 'q':'TITLE 0'}).json
        self.assertEqual([r['id'] for r in cloud['rows']], ['0'])
        self.assertEqual(self.client.get(scoped_url, query_string={**body, 'limit':101}).status_code, 400)
        other = {'source': self.snapshot('Other')}
        self.assertEqual(self.client.get(base, query_string=other).json['reports'], [])
        self.assertEqual(self.client.get(scoped_url, query_string=other).status_code, 404)
        self.assertEqual(self.client.get(scoped_url, query_string=body, environ_overrides=self.remote).status_code, 403)

    def test_saved_report_filters_combine_evidence_and_recorded_size(self):
        rows = [
            dict(id='proof', section='duplicate', reasons=[], signals=['same_name_size'],
                 proof='sha256', recorded_size=1048576, observed_size=1048576),
            dict(id='conflict', section='protected', reasons=['size_conflict'], signals=['same_name_size'],
                 proof=None, recorded_size=1048576, observed_size=2097152),
            dict(id='unknown', section='protected', reasons=['unknown_metadata'], signals=['same_name_size']),
        ]
        report = self.store.save_report('collection cleanup', [self.source[9:]], {},
                                        [{**row, 'track_id':row['id']} for row in rows])
        url = '/api/collection-cleanup/' + report['id']

        def matches(**filters):
            response = self.client.get(url, query_string={'source':self.source, **filters})
            self.assertEqual(response.status_code, 200, response.json)
            return [row['id'] for row in response.json['rows']]

        self.assertEqual(matches(signal='same_name_size'), ['proof', 'conflict', 'unknown'])
        self.assertEqual(matches(signal='same_name_size', size_min='0'), ['proof', 'conflict'])
        self.assertEqual(matches(reason='size_conflict', candidate='protected', size_min='1048576',
                                 size_max='1048576'), ['conflict'])
        self.assertEqual(matches(proof='sha256', candidate='duplicate'), ['proof'])
        self.assertEqual(matches(reason='size_conflict', candidate='eligible'), [])
        self.assertEqual(matches(reason='size'), [])
        self.assertEqual(matches(size_max='1048575'), [])
        self.assertEqual(matches(size_min='1048577'), [])
        for direction in ('asc', 'desc'):
            self.assertEqual(matches(sort='recorded_size', direction=direction, signal='same_name_size', limit=1), ['proof'])
            self.assertEqual(matches(sort='recorded_size', direction=direction, offset=2, limit=1), ['unknown'])
        self.assertEqual(matches(sort='evidence', direction='desc', offset=1, limit=1), ['conflict'])
        for invalid in ({'size_min':'2','size_max':'1'}, {'size_min':'-1'}, {'size_max':'9223372036854775808'},
                        {'sort':'unknown'}, {'sort':'recorded_size','direction':'invalid'},
                        {'size_min':'5.5'}):
            response = self.client.get(url, query_string={'source':self.source, **invalid})
            self.assertEqual(response.status_code, 400, response.json)


class CleanupRouteRefusalTests(CleanupRouteTests):
    """#252: the requests the clean-up refuses, which decide what is safe to remove."""

    def scan(self, body):
        return self.client.post('/api/collection-cleanup/scan', headers=self.token, json=body)

    def job(self, response):
        self.assertEqual(response.status_code, 200, response.json)
        return self.client.get('/api/tasks/' + response.json['job']).json

    def test_damaged_snapshot_and_oversized_collection_leave_no_saved_report(self):
        query = {'source': self.source}
        with patch('cleanup_routes.MAX_TRACKS', 2):
            job = self.job(self.scan(query))
            self.assertEqual(job['status'], 'error')
            self.assertIn('cleanup review limit', job['message'])
        with self.store.connection() as db:
            db.execute('UPDATE snapshots SET payload=? WHERE id=?', ('z1:damaged', self.source[9:]))
        job = self.job(self.scan(query))
        self.assertEqual(job['status'], 'error')
        self.assertIn('unavailable or has changed', job['message'])
        self.assertEqual(self.client.get('/api/collection-cleanup', query_string=query).json['reports'], [])

    def test_workspace_and_capture_reports_stay_separate_and_review_only(self):
        base = '/api/collection-cleanup'
        session = {'id': 'first'}
        application.active = session['id']
        application.sessions[application.active] = session
        capture = 'capture:' + 'c' * 32
        snapshot = self.store.snapshot(self.source[9:])
        with patch.object(application, 'current', return_value=session), patch('cleanup_routes.resolve', return_value=snapshot):
            for source in ('workspace', capture):
                query = {'source': source}
                self.assertEqual(self.client.get(base, query_string=query).json['reports'], [])
                job = self.job(self.scan(query))
                self.assertEqual(job['status'], 'complete', job)
                url = base + '/' + job['result']['id']
                page = self.client.get(url, query_string=query).json
                self.assertIn('save_snapshot', page['summary']['gates'])
                self.assertFalse(page['summary']['can_apply'])
                self.assertEqual(self.client.get(url, query_string={'source': self.source}).status_code, 404)
                refused = self.client.post(base + '/preview', headers=self.token, json=query)
                self.assertEqual(refused.status_code, 400)
            self.assertEqual(self.client.get(base).json['reports'], [])
            # The work was queued for the old session, but a new one is active by the time the job runs.
            application.sessions[application.active] = dict(session)
            stale = self.job(self.scan({'source': 'workspace'}))
            self.assertEqual(stale['status'], 'error')
            self.assertIn('Workspace changed', stale['message'])

    def test_a_reconnected_file_stops_publication_then_a_fresh_review_can_copy(self):
        # Replay Windows observations on every CI host. The native workflow also
        # probes generated files on Windows and macOS.
        missing, keeper = track('one'), track('two')
        captured = collection(missing, keeper)
        captured.update(scope_key='fixture:local', playlists=[], histories=[])
        parent = self.store.save_snapshot(captured, 'Always local')['id']
        original = self.store.snapshot(parent)
        inspector = Inspector()
        inspector.facts[keeper['current_path']] = ('present', 2, 1024)
        inspector.facts[missing['current_path']] = ('missing', None, None)
        self.enterContext(patch('cleanup_operation.sys', SimpleNamespace(platform='win32')))
        self.enterContext(patch('cleanup_routes.PathInspector.current', return_value=inspector))

        def run(operation, **fields):
            body = {'source': 'snapshot:' + parent, **fields}
            return self.job(self.client.post('/api/collection-cleanup/' + operation, headers=self.token, json=body))

        def review():
            report = run('scan', compare_bytes=True, local_only=True)
            self.assertEqual(report['status'], 'complete', report)
            selection = dict(report_id=report['result']['id'], selected_ids=['one'])
            preview = run('preview', **selection)
            self.assertEqual(preview['status'], 'complete', preview)
            self.assertEqual(preview['result']['confirmation'], 'COPY 1')
            return dict(**selection, token=preview['result']['token'], confirmation='COPY 1',
                        original_computer=True, local_only=True)

        approved = review()
        before = self.store.snapshots()
        inspector.facts[missing['current_path']] = ('present', 1, 1024)
        self.assertEqual(run('apply', **approved)['status'], 'error')
        self.assertEqual(self.store.snapshots(), before)
        inspector.facts[missing['current_path']] = ('missing', None, None)
        result = run('apply', **review())
        self.assertEqual(result['status'], 'complete', result)
        self.assertFalse(result['result']['source_writes'])
        child = self.store.snapshot(result['result']['snapshot_id'])
        self.assertEqual([row['id'] for row in child['tracks']], ['two'])
        self.assertEqual(self.store.snapshot(parent), original)

    def test_a_request_without_a_body_or_a_valid_report_is_refused(self):
        self.assertEqual(
            self.client.post(
                '/api/collection-cleanup/scan', headers=self.token, data='[]', content_type='application/json'
            ).json['error'],
            'Provide a collection cleanup request.',
        )
        base = '/api/collection-cleanup/'
        for identity in ('short', 'g' * 32, '../' + 'a' * 29):
            with self.subTest(identity=identity):
                answer = self.client.get(base + identity, query_string={'source': self.source})
                self.assertIn(answer.status_code, (400, 404))

    def test_comparing_audio_needs_a_local_music_folder_and_a_saved_snapshot(self):
        refused = 'Confirm an always-local Music folder and select a saved snapshot to compare audio.'
        self.assertEqual(self.scan({'source': self.source, 'compare_bytes': 'yes'}).json['error'], refused)
        self.assertEqual(self.scan({'source': self.source, 'compare_bytes': True}).json['error'], refused)
        with patch('cleanup_routes.PathInspector.current', return_value=SimpleNamespace(can_apply=False)):
            answer = self.scan({'source': self.source, 'compare_bytes': True, 'local_only': True})
        self.assertEqual(answer.json['error'], 'Audio comparison requires the original Windows or macOS computer.')

    def test_a_changed_snapshot_is_not_reviewed(self):
        identity = self.source[len('snapshot:') :]
        with self.store.connection() as db:
            db.execute("UPDATE snapshots SET digest='0' WHERE id=?", (identity,))
        created = self.scan({'source': self.source})
        job = self.client.get('/api/tasks/' + created.json['job']).json
        self.assertEqual(job['status'], 'error', job)
        self.assertIn('unavailable or has changed', job['message'])

    def test_report_pages_refuse_bad_paging_sorting_and_filters(self):
        created = self.scan({'source': self.source})
        report = self.client.get('/api/tasks/' + created.json['job']).json['result']['id']
        url = '/api/collection-cleanup/' + report
        for query, message in (
            ({'offset': 'x'}, 'Choose a valid cleanup report page.'),
            ({'offset': -1}, 'Choose a valid cleanup report page.'),
            ({'sort': 'nonsense'}, 'Choose a supported collection sort'),
            ({'direction': 'sideways'}, 'Choose a supported collection sort'),
            ({'candidate': 'everything'}, 'Choose a supported cleanup filter.'),
            ({'q': 'x' * 513}, 'Choose a shorter cleanup filter.'),
        ):
            with self.subTest(query=query):
                answer = self.client.get(url, query_string={'source': self.source, **query})
                self.assertEqual((answer.status_code, answer.json['error']), (400, message))
        ordered = self.client.get(url, query_string={'source': self.source, 'sort': 'title', 'direction': 'desc'}).json
        self.assertEqual([row['id'] for row in ordered['rows']], ['2', '1', '0'])

    def test_selection_needs_a_saved_snapshot_a_host_that_can_apply_and_a_report(self):
        for path in ('/api/collection-cleanup/preview', '/api/collection-cleanup/apply'):
            with self.subTest(path=path):
                answer = self.client.post(path, headers=self.token, json={'source': 'workspace'})
                self.assertEqual(answer.status_code, 400)
                with patch('cleanup_routes.PathInspector.current', return_value=SimpleNamespace(can_apply=False)):
                    refused = self.client.post(
                        path, headers=self.token, json={'source': self.source, 'report_id': 'a' * 32}
                    )
                self.assertEqual(refused.status_code, 403)
                with patch('cleanup_routes.PathInspector.current', return_value=SimpleNamespace(can_apply=True)):
                    unknown = self.client.post(
                        path, headers=self.token, json={'source': self.source, 'report_id': 'nope'}
                    )
                self.assertEqual(
                    (unknown.status_code, unknown.json['error']), (400, 'Choose a saved collection cleanup report.')
                )

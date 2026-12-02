"""Synthetic checks for journey counts and their saved evidence boundaries."""

from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from flask import Flask, jsonify

from audio_paths import signature
from collection_storage import capture_revision
from journeys_routes import register
from metadata_export import track
from workbench_store import Store


class GuidedIntegrityTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        app = Flask(__name__)

        @app.errorhandler(ValueError)
        def invalid(error):
            return jsonify(error=str(error)), 400

        self.owner = SimpleNamespace(app=app, DATA=root, launch=self.fail, active=None, sessions={})
        self.saved = Store(root / 'workbench-sidecar.sqlite3')
        register(self.owner)
        self.client = app.test_client()
        common = {'title': 'Track A', 'current_path': 'D:/Music/track.wav', 'isrc': 'USABC2300001'}
        self.first = self.snapshot('First', [
            {**common, 'id': '1', 'original_path': '/Music/track.wav', 'genre': 'House', 'year': 2022,
             'artist': 'Artist', 'size': 500},
            {**common, 'id': '2', 'genre': 'Unknown genre', 'artist': '', 'size': 250},
            {'id': '3', 'title': 'Track B', 'artist': 'Artist', 'genre': 'House', 'year': 2022},
        ], analysis_folder_bytes={'usbanlz/a': 20, 'usbanlz/b': None},
           capabilities={'analysis_references': True},
           asset_references=['/PIONEER/USBANLZ/A/ANLZ.DAT'])
        self.second = self.snapshot('Second', [
            {'id': '1', 'title': 'Other record', 'artist': 'Artist', 'genre': 'House', 'year': 2018},
        ])

    def snapshot(self, label, tracks, **fields):
        record = self.saved.save_snapshot({
            'scope_key': 'synthetic:shared', 'captured': '2026-01-01T09:00:00+00:00',
            'tracks': [dict(track(values), isrc=values.get('isrc')) for values in tracks],
            'playlists': [], **fields,
        }, label)
        return 'snapshot:' + record['id']

    def checklist(self, source, **query):
        response = self.client.get('/api/journeys/integrity-checklist',
                                   query_string={'source': source, **query})
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        self.assertEqual(response.headers['Cache-Control'], 'no-store')
        return response.json

    def test_switching_snapshots_changes_counts_and_never_starts_a_scan(self):
        with patch('journeys_routes.audit_assets', side_effect=AssertionError('unexpected file scan')):
            first = self.checklist(self.first)
            second = self.checklist(self.second)
        self.assertEqual(first['context']['label'], 'First')
        self.assertEqual(first['references'], {'cross_platform': 1, 'missing_path': 1})
        self.assertEqual((first['duplicates']['path'], first['duplicates']['isrc'], first['duplicates']['stale_path']),
                         (1, 1, 1))
        self.assertEqual(first['metadata'], {'missing_artist': 1, 'missing_genre': 1, 'missing_year': 1})
        self.assertEqual(first['unlinked_analysis_folders'], 1)
        self.assertEqual(first['files']['unchecked'], 3)
        self.assertIsNone(first['files']['checked_at'])
        self.assertTrue(first['checked_at'])
        self.assertEqual(second['metadata'], dict.fromkeys(first['metadata'], 0))
        self.assertEqual(second['duplicates'], dict.fromkeys(first['duplicates'], 0))
        self.assertIsNone(second['unlinked_analysis_folders'])
        self.assertEqual(second['files']['unchecked'], 1)

    def test_reports_and_backup_confirmation_are_exact_within_a_shared_scope(self):
        report = self.saved.save_report('readiness', [self.first[9:]], {
            'profile': 'CDJ-2000NXS2', 'filesystem': 'fat32', 'tracks_with_findings': 2,
        }, [])
        backup = self.saved.save_report('backup', [self.first[9:]], {'members': 2}, [])
        plan = self.client.post('/api/journeys', json={'kind': 'migration', 'source': self.first}).json
        self.client.post('/api/journeys/' + plan['id'], json={'step': 'backup', 'status': 'confirmed'})
        first = self.checklist(self.first)
        second = self.checklist(self.second)
        self.assertEqual(first['readiness']['id'], report['id'])
        self.assertEqual(first['readiness']['summary']['filesystem'], 'fat32')
        self.assertEqual(first['backup']['report']['id'], backup['id'])
        self.assertTrue(first['backup']['confirmed_at'])
        self.assertIsNone(second['readiness'])
        self.assertEqual(second['backup'], {'confirmed_at': None, 'report': None})

    def test_unavailable_native_database_keeps_folder_count_unknown(self):
        capture = 'a' * 32
        folder = self.owner.DATA / 'analyzers' / capture
        folder.mkdir(parents=True)
        (folder / 'report.json').write_text('{"database": null}', encoding='utf-8')
        snapshot = self.snapshot('Non-native source', [], source_capture=capture)
        self.assertIsNone(self.checklist(snapshot)['unlinked_analysis_folders'])

    def test_new_file_evidence_updates_and_changed_mapping_retires_it(self):
        before = self.checklist(self.first)
        revision = capture_revision(self.owner, self.first)
        with self.saved.connection() as db:
            db.execute('INSERT INTO file_health_scans '
                       '(source,total,done,checked_at,state,mapping_revision,source_revision) VALUES (?,?,?,?,?,?,?)',
                       (self.first, 3, 2, 1000, 'partial', signature([]), revision))
            db.executemany('INSERT INTO file_health_records '
                           '(source,track_id,title,artist,genre,status,checked_at,search_text) VALUES (?,?,?,?,?,?,?,?)',
                           [(self.first, '1', 'A', 'A', 'House', 'missing', 1000, ''),
                            (self.first, '2', 'B', 'B', '', 'unverified', 1000, '')])
        after = self.checklist(self.first)
        self.assertEqual(after['checked_at'], before['checked_at'])
        self.assertEqual(after['files'], {
            'unchecked': 1, 'unverified': 1, 'missing': 1, 'inaccessible': 0, 'checked_at': 1000,
        })
        self.saved.set_setting('audio_paths:synthetic:shared',[{'recorded_root': 'D:/Music', 'local_root': '/music'}])
        self.assertEqual(self.checklist(self.first)['files'], before['files'])


if __name__ == '__main__':
    unittest.main()

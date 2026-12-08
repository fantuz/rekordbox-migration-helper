"""Reproduce the archive size boundary with a small synthetic SQLite store."""

from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import RLock
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4
import sqlite3

from flask import Flask, jsonify

from investigations import register
from stored_json import unpack
from workbench_store import Store, encoded, insert_snapshot, now, snapshot_record


SQLITE_ROW_LIMIT = 8192
TABLES = ('snapshots', 'reports', 'report_rows', 'mb_batches', 'mb_results', 'overrides', 'override_history')


class InvestigationArchiveScaleTests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.store = Store(self.root / 'workbench-sidecar.sqlite3')
        app = Flask(__name__)

        @app.errorhandler(ValueError)
        def bad_request(error):
            return jsonify(error=str(error)), 400

        owner = SimpleNamespace(app=app, DATA=self.root, lock=RLock(), tasks={}, sessions={}, active=None)
        register(owner)
        self.client = app.test_client()

    def post(self, path, body=None):
        return self.client.post('/api/investigations/' + path, json=body or {})

    def listed(self):
        response = self.client.get('/api/investigations')
        self.assertEqual(response.status_code, 200, response.json)
        return response.json

    def archive(self):
        preview = self.post('preview', {'fresh': True})
        self.assertEqual(preview.status_code, 200, preview.json)
        self.assertEqual(preview.json['blockers'], [])
        return self.post('archive', {'fresh': True, 'token': preview.json['token']})

    def records(self):
        with self.store.connection() as db:
            return {table: [dict(row) for row in db.execute('SELECT * FROM ' + table + ' ORDER BY 1,2')]
                    for table in TABLES}

    def new_snapshot(self, label, extra=''):
        return self.store.save_snapshot({
            'scope_key': 'test:' + label,
            'tracks': [{'id': 'track', 'title': label, 'comment': extra}],
            'playlists': [],
        }, label)['id']

    def earlier_snapshot(self, label, extra=''):
        """A snapshot stored as plain JSON text, as versions before compression stored it."""
        record = snapshot_record({'scope_key': 'test:' + label, 'playlists': [],
                                  'tracks': [{'id': 'track', 'title': label, 'comment': extra}]}, label)
        record['payload'] = unpack(record['payload'])
        with self.store.connection() as db:
            insert_snapshot(db, record)
        return record['id']

    def test_truncated_legacy_analysis_can_be_listed_and_archived(self):
        identity = uuid4().hex
        folder = self.root / 'analyzers' / identity
        folder.mkdir(parents=True)
        report = folder / 'report.json'
        report.write_bytes(b'{"id":')
        (folder / 'metadata.json.gz').write_bytes(b'private synthetic metadata')
        items = {item['key']: item for item in self.listed()['items']}
        key = 'captures:' + identity
        self.assertEqual(items[key]['label'], 'Incomplete source analysis')
        self.assertGreater(items[key]['bytes'], report.stat().st_size)
        preview = self.post('preview', {'keys': [key]})
        self.assertEqual(preview.status_code, 200, preview.json)
        self.assertEqual(preview.json['blockers'], [])
        result = self.post('archive', {'keys': [key], 'token': preview.json['token']})
        self.assertEqual(result.status_code, 200, result.json)
        self.assertFalse(folder.exists())

    def test_archive_larger_than_sqlite_row_limit_round_trips_and_can_be_purged(self):
        # The source rows fit comfortably. Encoding all into one SQLite value exceeds
        # this test connection's limit and used to fail during POST /archive.
        sample = 'Café "édition" 漢字 🎧\n' + ''.join(sha256(str(n).encode()).hexdigest() for n in range(48))
        escape_heavy = ('\\' + '"\n') * 1050
        snapshots = [self.earlier_snapshot('Synthetic 0', escape_heavy)]
        snapshots += [self.new_snapshot(f'Synthetic {index}', sample) for index in range(1, 5)]
        source = 'snapshot:' + snapshots[0]
        report = self.store.save_report('synthetic', [source], {'copies': 2}, [
            {'track_id': 'track', 'detail': 'Unicode © and a line break\n'},
            {'track_id': 'track', 'detail': None},
        ])
        journey_id = uuid4().hex
        batch = uuid4().hex
        by_snapshot = 'duplicate_reviews:' + source
        journey_plans = {journey_id: {'kind': 'synthetic', 'source': source, 'report': {'id': report['id']}}}
        self.store.set_setting('journey_plans', journey_plans)
        self.store.set_setting(by_snapshot, {'fixture': ['keeper', 'review']})
        self.store.set_setting('theme', 'dark')
        with self.store.connection() as db:
            db.execute('INSERT INTO mb_batches VALUES (?,?,?,?,?,?)',
                       (batch, snapshots[0], now(), 'completed', encoded({'matched': 1}), encoded(['track'])))
            db.execute('INSERT INTO mb_results VALUES (?,?,?,?)',
                       (batch, 'track', 'matched', encoded({'tag': 'exakt 🎧', 'number': 3})))
            override = ('test:Synthetic 0', 'track', 'comment', encoded('échantillon'))
            db.execute('INSERT INTO overrides VALUES (?,?,?,?,?,?,?)', (*override, None, 'manual', now()))
            db.execute('INSERT INTO override_history VALUES (?,?,?,?,?,?,?)', (uuid4().hex, *override[:3], None, override[3], now()))
            largest, combined = db.execute(
                'SELECT MAX(length(CAST(payload AS BLOB))), SUM(length(CAST(payload AS BLOB))) FROM snapshots').fetchone()
        self.assertLess(largest + 512, SQLITE_ROW_LIMIT)
        self.assertGreater(combined, SQLITE_ROW_LIMIT)
        before = self.records()
        # Re-encoding an individual is enough to hit the limit too, so the
        # archive needs bounded fragments even for a row that fits in the live DB.
        self.assertGreater(max(len(encoded(row).encode()) for row in before['snapshots']), SQLITE_ROW_LIMIT)
        connection = Store.connection

        @contextmanager
        def limited_connection(instance, **kwargs):
            with connection(instance, **kwargs) as db:
                db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, SQLITE_ROW_LIMIT)
                yield db

        with patch.object(Store, 'connection', limited_connection):
            archived = self.archive()
            self.assertEqual(archived.status_code, 200, archived.json)
            identity, count = archived.json['id'], archived.json['archived']
            self.assertEqual(count, 8)
            self.assertEqual(self.listed()['items'], [])
            self.assertEqual([(row['id'], row['items']) for row in self.listed()['archives']], [(identity, count)])
            self.assertFalse(any(self.records().values()))
            self.assertEqual(self.store.setting(by_snapshot), None)

            restored = self.post(identity + '/restore')
            self.assertEqual(restored.status_code, 200, restored.json)
            self.assertEqual(restored.json['restored'], count)
            self.assertEqual(self.records(), before)
            self.assertEqual(self.store.setting('journey_plans'), journey_plans)
            self.assertEqual(self.store.setting(by_snapshot), {'fixture': ['keeper', 'review']})
            self.assertEqual(self.store.setting('theme'), 'dark')
            self.assertEqual(self.listed()['archives'], [])

            archived = self.archive()
            self.assertEqual(archived.status_code, 200, archived.json)
            identity = archived.json['id']
            purge = self.post('purge-preview', {'ids': [identity]})
            self.assertEqual(purge.status_code, 200, purge.json)
            self.assertEqual(purge.json['archives'][0]['items'], count)
            deleted = self.post('purge', {'ids': [identity], 'confirmed': True, 'token': purge.json['token']})
            self.assertEqual(deleted.status_code, 200, deleted.json)
            self.assertEqual(self.listed()['archives'], [])
            self.assertEqual(self.post(identity + '/restore').status_code, 400)
            with self.store.connection() as db:
                self.assertEqual(db.execute('SELECT count(*) FROM investigation_archive_entries').fetchone()[0], 0)

    def test_preview_accepts_more_than_ten_thousand_saved_investigations(self):
        identities = [f'{index:032x}' for index in range(10001)]
        created = now()
        payload = encoded({'tracks': []})
        with self.store.connection() as db:
            db.executemany('INSERT INTO snapshots VALUES (?,?,?,?,?,?,?)',
                           ((identity, 'Scale fixture', created, 'Synthetic', 'test', '', payload)
                            for identity in identities))
        preview = self.post('preview', {'keys': ['snapshots:' + identity for identity in identities]})
        self.assertEqual(preview.status_code, 200, preview.json)
        self.assertEqual(len(preview.json['items']), len(identities))
        self.assertFalse(preview.json['blockers'])

    def test_legacy_single_value_archives_can_be_listed_restored_and_purged(self):
        snapshot = self.new_snapshot('Saved by older Workbench')
        record = self.records()['snapshots'][0]
        identity = uuid4().hex
        disposable = uuid4().hex
        created = now()
        content = encoded(record).encode()
        payload = {
            'items': [{'kind': 'snapshots', 'id': snapshot, 'key': 'snapshots:' + snapshot,
                       'label': record['label'], 'created': record['created'], 'bytes': len(content),
                       'stamp': sha256(content).hexdigest(), 'refs': [], 'blocked': ''}],
            'tables': {'snapshots': [record]}, 'files': [], 'plans': {}, 'settings': {},
        }
        with self.store.connection() as db:
            db.execute('CREATE TABLE investigation_archives(id TEXT PRIMARY KEY,created TEXT,payload TEXT)')
            db.executemany('INSERT INTO investigation_archives VALUES (?,?,?)',
                           [(archive, created, encoded(payload)) for archive in (identity, disposable)])
            db.execute('DELETE FROM snapshots WHERE id=?', (snapshot,))

        self.assertCountEqual(self.listed()['archives'],
                              [{'id': archive, 'created': created, 'items': 1} for archive in (identity, disposable)])
        restored = self.post(identity + '/restore')
        self.assertEqual(restored.status_code, 200, restored.json)
        self.assertEqual(self.records()['snapshots'], [record])
        preview = self.post('purge-preview', {'ids': [disposable]})
        self.assertEqual(preview.status_code, 200, preview.json)
        purged = self.post('purge', {'ids': [disposable], 'confirmed': True, 'token': preview.json['token']})
        self.assertEqual(purged.status_code, 200, purged.json)
        self.assertEqual(self.records()['snapshots'], [record])
        self.assertEqual(self.listed()['archives'], [])

    def test_archive_and_restore_failures_roll_back_rows_and_moved_files(self):
        self.new_snapshot('Keep on failure')
        before = self.records()
        discovery = self.root / 'discovery' / (uuid4().hex + '.json')
        discovery.parent.mkdir()
        contents = encoded({'created': now(), 'note': 'Original bytes'})
        discovery.write_text(contents, encoding='utf-8')
        self.listed()  # Create the archive ledger before installing the failure trigger.

        with self.store.connection() as db:
            db.execute("""
                CREATE TRIGGER block_archive BEFORE INSERT ON investigation_archives
                BEGIN SELECT RAISE(ABORT, 'Synthetic archive interruption'); END
            """)
        with patch.object(self.client.application, 'logger'):
            failed = self.archive()
        self.assertGreaterEqual(failed.status_code, 400, failed.json)
        self.assertEqual(self.records(), before)
        self.assertEqual(discovery.read_text(encoding='utf-8'), contents)
        self.assertEqual(self.listed()['archives'], [])
        with self.store.connection() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM investigation_archive_entries').fetchone()[0], 0)

        with self.store.connection() as db:
            db.execute('DROP TRIGGER block_archive')
        archived = self.archive()
        self.assertEqual(archived.status_code, 200, archived.json)
        identity = archived.json['id']
        archived_file = self.root / 'archived-investigations' / identity / 'discovery' / discovery.stem
        self.assertFalse(discovery.exists())
        self.assertEqual(archived_file.read_text(encoding='utf-8'), contents)
        with self.store.connection() as db:
            db.execute("""
                CREATE TRIGGER block_restore BEFORE INSERT ON snapshots
                BEGIN SELECT RAISE(ABORT, 'Synthetic restore interruption'); END
            """)
        with patch.object(self.client.application, 'logger'):
            failed = self.post(identity + '/restore')
        self.assertGreaterEqual(failed.status_code, 400, failed.json)
        self.assertFalse(discovery.exists())
        self.assertEqual(archived_file.read_text(encoding='utf-8'), contents)
        self.assertEqual(self.records()['snapshots'], [])
        self.assertEqual([row['id'] for row in self.listed()['archives']], [identity])

        with self.store.connection() as db:
            db.execute('DROP TRIGGER block_restore')
        restored = self.post(identity + '/restore')
        self.assertEqual(restored.status_code, 200, restored.json)
        self.assertEqual(self.records(), before)
        self.assertEqual(discovery.read_text(encoding='utf-8'), contents)

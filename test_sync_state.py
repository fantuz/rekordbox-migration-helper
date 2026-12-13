"""Cloud Library Sync state read from agentRegistry by an allow-list (#269)."""

from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from analyzer import analyze_folder
from sync_state import cloud_sync_state, service_label
from test_analyzer import add_track, schema

# A stand-in for the sync credential row. It must never leave the private database copy.
SECRET = 'fixture-sync-credential-0123456789'


def registry(db, last_update=10, local_update=30, synced='2026-12-12 15:25:17.599 +00:00'):
    db.executescript('''CREATE TABLE agentRegistry(registry_id TEXT PRIMARY KEY,id_1 TEXT,int_1 INTEGER,
                        str_1 TEXT,date_1 TEXT,text_1 TEXT,updated_at TEXT);''')
    db.executemany(
        'INSERT INTO agentRegistry(registry_id,int_1,date_1,str_1,text_1) VALUES (?,?,?,?,?)',
        [
            ('lastUpdateCount', last_update, None, None, None),
            ('localUpdateCount', local_update, None, None, None),
            ('lastSyncTime', None, synced, None, None),
            ('agentCredentials', 7, SECRET, SECRET, SECRET),
        ],
    )


def synced_tables(db):
    db.executescript('''CREATE TABLE djmdContent(ID TEXT,ServiceID INTEGER,usn INTEGER,rb_local_usn INTEGER,
                          rb_local_deleted INTEGER DEFAULT 0);
                        CREATE TABLE djmdCue(ID TEXT,ContentID TEXT,usn INTEGER,rb_local_deleted INTEGER DEFAULT 0);''')
    db.executemany(
        'INSERT INTO djmdContent VALUES (?,?,?,?,?)',
        [
            ('local', 0, 4, 20, 0),
            ('cloud', 2, 9, 25, 0),
            ('cloud-2', 2, 10, 29, 0),
            ('changed-here', 7, 12, 30, 0),
            ('removed-here', 2, 11, 28, 1),
        ],
    )
    db.execute("INSERT INTO djmdCue VALUES ('cue','local',3,0)")


class CloudSyncStateTests(unittest.TestCase):
    def database(self):
        db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        return db

    def columns(self, db):
        tables = [row[0] for row in db.execute("SELECT name FROM sqlite_schema WHERE type='table'")]
        return {name: {row[1] for row in db.execute('PRAGMA table_info("' + name + '")')} for name in tables}

    def test_counters_and_rows_not_yet_uploaded_are_reported(self):
        db = self.database()
        registry(db)
        synced_tables(db)
        state = cloud_sync_state(db, self.columns(db))
        self.assertEqual(state['last_sync_time'], '2026-12-12 15:25:17.599 +00:00')
        self.assertEqual(state['last_update_count'], 10)
        self.assertEqual(state['local_update_count'], 30)
        self.assertEqual(state['max_usn'], 12)
        # Removed rows are changes too: a tombstone above lastUpdateCount has not been uploaded either.
        self.assertEqual(state['pending_rows'], 2)
        self.assertEqual(state['pending_by_table'], {'djmdContent': 2})
        self.assertIs(state['complete'], False)

    def test_a_finished_sync_has_nothing_pending(self):
        db = self.database()
        registry(db, last_update=12)
        synced_tables(db)
        state = cloud_sync_state(db, self.columns(db))
        self.assertEqual((state['pending_rows'], state['pending_by_table'], state['complete']), (0, {}, True))

    def test_the_credential_row_is_never_read(self):
        db = self.database()
        registry(db)
        synced_tables(db)
        columns = self.columns(db)
        statements = []
        db.set_trace_callback(statements.append)
        state = cloud_sync_state(db, columns)
        self.assertNotIn(SECRET, json.dumps(state))
        registry_reads = [sql for sql in statements if 'agentregistry' in sql.casefold()]
        self.assertTrue(registry_reads)
        for sql in registry_reads:
            self.assertIn('lastUpdateCount', sql)
            self.assertNotIn('agentCredentials', sql)

    def test_service_identifiers_are_counted_with_verified_labels_only(self):
        db = self.database()
        registry(db)
        synced_tables(db)
        state = cloud_sync_state(db, self.columns(db))
        self.assertEqual(
            state['services'],
            [
                {'service_id': 2, 'label': 'dropbox', 'tracks': 2},
                {'service_id': 0, 'label': 'local', 'tracks': 1},
                {'service_id': 7, 'label': None, 'tracks': 1},
            ],
        )
        self.assertEqual(
            (service_label(0), service_label(2), service_label('2'), service_label(1)),
            ('local', 'dropbox', 'dropbox', None),
        )

    def test_a_library_without_sync_bookkeeping_reports_nothing(self):
        db = self.database()
        synced_tables(db)
        self.assertIsNone(cloud_sync_state(db, self.columns(db)))
        db.execute('CREATE TABLE agentRegistry(registry_id TEXT,int_1 INTEGER)')
        self.assertIsNone(cloud_sync_state(db, self.columns(db)))


class AnalyzerSyncTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / 'source'
        self.source.mkdir()
        self.output = self.root / 'workbench' / 'report-id'
        with closing(sqlite3.connect(self.source / 'master.db')) as db:
            schema(db)
            add_track(db)
            db.execute('ALTER TABLE djmdContent ADD COLUMN ServiceID INTEGER')
            db.execute('ALTER TABLE djmdContent ADD COLUMN usn INTEGER')
            db.execute("UPDATE djmdContent SET ServiceID=2,usn=15")
            registry(db)
            db.commit()

    def test_source_analyzer_reports_sync_state_and_keeps_the_credential_out_of_every_saved_file(self):
        report = analyze_folder(str(self.source), self.output, lambda *_: None)
        state = report['database']['cloud_sync']
        self.assertEqual((state['last_update_count'], state['pending_rows']), (10, 1))
        self.assertTrue(any('not reached Cloud Library Sync' in note for note in report['database']['notes']))
        private_copy = self.output / 'snapshot'
        for path in self.output.rglob('*'):
            if path.is_file() and not path.is_relative_to(private_copy):
                self.assertNotIn(SECRET.encode(), path.read_bytes(), path)


if __name__ == '__main__':
    unittest.main()


class ServiceEvidenceTests(unittest.TestCase):
    def test_captured_tracks_name_the_verified_dropbox_service_only(self):
        from metadata_export import capture_database

        db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        db.execute('CREATE TABLE djmdContent(ID TEXT,Title TEXT,ServiceID INTEGER,FolderPath TEXT)')
        db.executemany(
            'INSERT INTO djmdContent VALUES (?,?,?,?)',
            [
                ('cloud', 'Invented', 2, '/contents_1/a/b/invented.mp3'),
                ('local', 'Invented', 0, 'C:/Music/invented.mp3'),
                ('other', 'Invented', 5, '/elsewhere/invented.mp3'),
            ],
        )
        captured = capture_database(db, {'djmdContent': {'ID', 'Title', 'ServiceID', 'FolderPath'}})
        evidence = {track['id']: track['source_evidence'] for track in captured['tracks']}
        self.assertEqual(
            {key: value['service'] for key, value in evidence.items()},
            {'cloud': 'dropbox', 'local': 'local', 'other': None},
        )
        self.assertIn('unverified', evidence['other']['basis'])
        self.assertNotIn('unverified', evidence['cloud']['basis'])
        self.assertEqual(evidence['cloud']['service_id'], 2)

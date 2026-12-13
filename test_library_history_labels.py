"""Sessions and here / elsewhere / unknown labels (design 2026-12-13, "Sessions")."""

from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
import sqlite3
import unittest

import history_fixture
import library_history


def when(text):
    return datetime.fromisoformat(text)


class LabelTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name) / 'rekordbox'

    def labels(self, expected, starts):
        db = sqlite3.connect(self.folder / 'master.db')
        self.addCleanup(db.close)
        sessions = library_history.sessions(expected['backups'], starts, when(expected['captured_at']))
        return {
            identity: (label, reason)
            for table, identity, _n, _updated, label, reason in library_history.label_writes(db, sessions)
            if table == 'djmdContent'
        }

    def test_thirteenth_december_labels(self):
        expected = history_fixture.thirteenth_december(self.folder)
        found = self.labels(expected, [{'started_at': expected['startup'], 'source': 'startup_file'}])
        for identity, label in expected['labels'].items():
            self.assertEqual(found[identity], label, identity)

    def test_with_a_watched_start_morning_removals_are_here(self):
        expected = history_fixture.thirteenth_december(self.folder)
        starts = [
            {'started_at': '2026-12-13T09:00:00+00:00', 'source': 'watcher'},
            {'started_at': expected['startup'], 'source': 'startup_file'},
        ]
        found = self.labels(expected, starts)
        for identity in ('morning1', 'morning2', 'morning3'):
            self.assertEqual(found[identity], ('here', None), identity)
        self.assertEqual(found['r1211'], ('elsewhere', None))

    def test_library_without_sync_tables_labels_unknown_before_backups(self):
        expected = history_fixture.thirteenth_december(self.folder, with_backups=False, with_sync=False)
        found = self.labels(expected, [])
        removed = [identity for identity in expected['labels']]
        self.assertTrue(removed)
        for identity in removed:
            self.assertEqual(found[identity], ('unknown', 'before_backups'), identity)

    def test_counters_never_select_agent_credentials(self):
        history_fixture.thirteenth_december(self.folder)
        db = sqlite3.connect(self.folder / 'master.db')
        self.addCleanup(db.close)
        statements = []
        db.set_trace_callback(statements.append)
        counters = library_history.counters(db)
        dbid = library_history.read_dbid(db)
        self.assertEqual(counters['local_update_count'], 1130400)
        self.assertEqual(counters['last_update_count'], 769046)
        self.assertEqual(dbid, history_fixture.DBID)
        self.assertNotIn('SECRET', repr(counters))
        self.assertFalse([sql for sql in statements if 'agentCredentials' in sql])

    def test_start_is_the_earliest_start_up_file_newer_than_the_last_close(self):
        # Measured on 13 December: networkAnalyze6.db kept the 16:35:24 start while
        # automixPlaylist6.xml was rewritten later (at 18:40:21, just before the close).
        import os
        from datetime import datetime
        from tempfile import TemporaryDirectory

        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            stamps = {
                'automixPlaylist6.xml': '2026-12-13T16:10:00+00:00',
                'networkAnalyze6.db': '2026-12-13T15:35:24+00:00',
            }
            for name, stamp in stamps.items():
                (root / name).write_bytes(b'')
                moment = datetime.fromisoformat(stamp).timestamp()
                os.utime(root / name, (moment, moment))
            started = library_history.startup_evidence(root, '2026-12-13T11:39:44+00:00')
            self.assertEqual(started.isoformat(), '2026-12-13T15:35:24+00:00')
            # A file rewritten at or before the last close is no evidence of a later start.
            self.assertEqual(
                library_history.startup_evidence(root, '2026-12-13T15:50:00+00:00').isoformat(),
                '2026-12-13T16:10:00+00:00',
            )
            self.assertIsNone(library_history.startup_evidence(root, '2026-12-13T17:40:33+00:00'))


if __name__ == '__main__':
    unittest.main()

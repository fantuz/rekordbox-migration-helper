"""Journal between captures of the same library (design 2026-12-13, approach B)."""

import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

import history_journal
import history_store
from workbench_store import Store

KEY = 'abcdef0123456789'


def track(identity, **values):
    base = {
        'id': identity,
        'title': 'Title ' + identity,
        'artist': 'Artist',
        'rating': 0,
        'play_count': 0,
        'bpm': 124.0,
        'tonality': '8A',
        'current_path': '/contents_1/' + identity + '.mp3',
        'original_path': '/contents_1/' + identity + '.mp3',
        'size': 1000,
        'manual_cues': 0,
        'auto_cues': 0,
        'playlists': [],
        'source_evidence': {'service': 'dropbox'},
    }
    base.update(values)
    return base


class JournalTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.owner = SimpleNamespace(DATA=self.root / 'data')
        self.owner.DATA.mkdir()
        self.store = Store(self.owner.DATA / 'workbench-sidecar.sqlite3')

    def tearDown(self):
        self.temporary.cleanup()

    def capture(self, name, captured_at, tracks, *, removed=(), updated=None):
        folder = self.owner.DATA / 'analyzers' / name
        folder.mkdir(parents=True)
        history = {
            'library': {'dbid': '1', 'folder': 'C:/rekordbox', 'key': KEY},
            'captured_at': captured_at,
            'removed': [{'id': identity, 'title': 'Gone', 'label': 'here', 'reason': None} for identity in removed],
            'active_updated': updated or {},
        }
        (folder / 'history.json').write_text(json.dumps(history), encoding='utf-8')
        (folder / 'metadata.json').write_text(json.dumps({'tracks': tracks}), encoding='utf-8')
        return folder

    def test_first_capture_records_no_events(self):
        folder = self.capture('one', '2026-12-13T10:00:00+00:00', [track('1')])
        self.assertEqual(history_journal.after_capture(self.owner, folder), 0)
        self.assertEqual(history_store.events(self.store, KEY), [])
        captures = history_store.captures(self.store, KEY)
        self.assertEqual(
            [(row['capture_id'], row['trigger'], row['automatic']) for row in captures], [('one', 'manual', 0)]
        )

    def test_rating_path_and_cue_changes_become_events_with_time_range(self):
        self.capture_first = self.capture('one', '2026-12-13T10:00:00+00:00', [track('1'), track('2')])
        history_journal.after_capture(self.owner, self.capture_first)
        second = self.capture(
            'two',
            '2026-12-13T11:00:00+00:00',
            [track('1', rating=255, manual_cues=3), track('2', current_path='/contents_1/moved.mp3'), track('3')],
            updated={'1': '2026-12-13T10:20:00+00:00', '2': '2025-01-01T00:00:00+00:00'},
        )
        self.assertEqual(history_journal.after_capture(self.owner, second, trigger='automatic', automatic=True), 4)
        found = {(row['kind'], row['entry_id'], row['field']): row for row in history_store.events(self.store, KEY)}
        self.assertEqual(
            sorted(found),
            [
                ('added', '3', None),
                ('changed', '1', 'manual_cues'),
                ('changed', '1', 'rating'),
                ('changed', '2', 'current_path'),
            ],
        )
        rating = found[('changed', '1', 'rating')]
        self.assertEqual((rating['before'], rating['after']), (0, 255))
        self.assertEqual(
            (rating['start_at'], rating['end_at']), ('2026-12-13T10:20:00+00:00', '2026-12-13T10:20:00+00:00')
        )
        moved = found[('changed', '2', 'current_path')]
        self.assertEqual(
            (moved['start_at'], moved['end_at']), ('2026-12-13T10:00:00+00:00', '2026-12-13T11:00:00+00:00')
        )
        self.assertEqual(found[('added', '3', None)]['after'], {'title': 'Title 3', 'artist': 'Artist'})
        self.assertEqual(history_store.captures(self.store, KEY)[-1]['automatic'], 1)

    def test_playlist_membership_change_is_one_event_per_entry(self):
        history_journal.after_capture(
            self.owner,
            self.capture(
                'one', '2026-12-13T10:00:00+00:00', [track('1', playlists=['A']), track('2', playlists=['B', 'A'])]
            ),
        )
        second = self.capture(
            'two',
            '2026-12-13T11:00:00+00:00',
            [track('1', playlists=['A', 'Berlino', 'techno']), track('2', playlists=['A', 'B'])],
        )
        self.assertEqual(history_journal.after_capture(self.owner, second), 1)
        (event,) = history_store.events(self.store, KEY)
        self.assertEqual((event['entry_id'], event['field']), ('1', 'playlists'))
        self.assertEqual((event['before'], event['after']), (['A'], ['A', 'Berlino', 'techno']))

    def test_removals_already_in_history_json_are_not_duplicated(self):
        history_journal.after_capture(
            self.owner, self.capture('one', '2026-12-13T10:00:00+00:00', [track('1'), track('2'), track('3')])
        )
        second = self.capture('two', '2026-12-13T11:00:00+00:00', [track('3')], removed=['1'])
        self.assertEqual(history_journal.after_capture(self.owner, second), 1)
        (event,) = history_store.events(self.store, KEY)
        self.assertEqual(
            (event['kind'], event['entry_id'], event['before']),
            ('removed', '2', {'title': 'Title 2', 'artist': 'Artist'}),
        )

    def test_journal_state_survives_the_previous_capture_folder_being_replaced(self):
        first = self.capture('one', '2026-12-13T10:00:00+00:00', [track('1')])
        history_journal.after_capture(self.owner, first, automatic=True)
        for path in sorted(first.iterdir()):
            path.unlink()
        first.rmdir()
        second = self.capture('two', '2026-12-13T11:00:00+00:00', [track('1', rating=51)])
        self.assertEqual(history_journal.after_capture(self.owner, second, automatic=True), 1)

    def test_capture_without_history_json_is_ignored(self):
        folder = self.owner.DATA / 'analyzers' / 'xml'
        folder.mkdir(parents=True)
        self.assertEqual(history_journal.after_capture(self.owner, folder), 0)
        self.assertEqual(history_store.captures(self.store, KEY), [])

    def test_capture_route_journals_only_completed_captures(self):
        from unittest.mock import patch

        import app as application
        from test_support import workspace_client

        started = {}

        def fake_launch(work, message, pool=None, on_finished=None, **kwargs):
            started['on_finished'] = on_finished
            return 'job'

        with patch.object(application, 'DATA', self.owner.DATA), patch.object(application, 'launch', fake_launch):
            response = workspace_client(application).post(
                '/api/analyzer', json={'path': str(self.root)}, headers={'X-Workbench-Token': application.TOKEN}
            )
            report_id = response.json['report_id']
            self.capture(report_id, '2026-12-13T10:00:00+00:00', [track('1')])
            started['on_finished']('error')
            self.assertEqual(history_store.captures(self.store, KEY), [])
            started['on_finished']('complete')
        self.assertEqual([row['capture_id'] for row in history_store.captures(self.store, KEY)], [report_id])


if __name__ == '__main__':
    unittest.main()

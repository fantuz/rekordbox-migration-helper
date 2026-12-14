"""The watcher's automatic captures (design 2026-12-13, "Automatic captures")."""

from collections import namedtuple
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import time
import unittest

import history_fixture
import history_store
from history_watch import Watcher
from workbench_store import Store

Usage = namedtuple('Usage', 'total used free')


def disk(ratio):
    return lambda path: Usage(1000, int(1000 * (1 - ratio)), int(1000 * ratio))


class WatcherTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / 'rekordbox'
        history_fixture.thirteenth_december(self.source)
        self.data = self.root / 'data'
        self.data.mkdir()
        self.owner = SimpleNamespace(DATA=self.data, TEMPORARY=None, tasks={})
        self.store = Store(self.data / 'workbench-sidecar.sqlite3')
        self.store.set_setting('history_library_folder', str(self.source))
        self.now = 0.0

    def watcher(self, ratio=0.5):
        return Watcher(self.owner, clock=lambda: self.now, disk_usage=disk(ratio))

    def at(self, seconds, watcher):
        self.now = float(seconds)
        return watcher.tick()

    def automatic(self):
        return sorted(self.data.glob('history/*/auto-*'))

    def touch(self, name, offset=0):
        path = self.source / name
        if not path.exists():
            path.write_bytes(b'')
        # A new modification time is a change; the content stays a valid database (an empty WAL is valid).
        moment = time.time() + offset + 1
        os.utime(path, (moment, moment))
        return moment

    def new_backup(self, name='master.backup.20261214.db', offset=0):
        shutil.copyfile(self.source / 'master.backup.20261213.db', self.source / name)
        moment = time.time() + offset
        os.utime(self.source / name, (moment, moment))
        return moment

    def test_start_capture_waits_for_five_quiet_minutes(self):
        watcher = self.watcher()
        self.assertIsNone(self.at(0, watcher))
        self.touch('master.db-wal')
        self.assertIsNone(self.at(200, watcher))
        self.assertIsNone(self.at(300, watcher))
        self.assertIsNone(self.at(499, watcher))
        self.assertEqual(self.at(500, watcher), 'start')
        (folder,) = self.automatic()
        self.assertTrue((folder / 'history.json').is_file())
        (row,) = history_store.captures(self.store, folder.parent.name)
        self.assertEqual((row['trigger'], row['automatic']), ('start', 1))
        self.assertIsNone(self.at(900, watcher))

    def test_new_backup_triggers_after_close_and_replaces_previous_automatic_capture(self):
        watcher = self.watcher()
        self.at(0, watcher)
        self.assertEqual(self.at(300, watcher), 'start')
        (first,) = self.automatic()
        self.new_backup()
        self.assertIsNone(self.at(400, watcher))
        self.assertIsNone(self.at(650, watcher))
        self.assertEqual(self.at(700, watcher), 'after_close')
        (second,) = self.automatic()
        self.assertNotEqual(first, second)
        triggers = [row['trigger'] for row in history_store.captures(self.store, second.parent.name)]
        self.assertEqual(triggers, ['start', 'after_close'])

    def test_session_start_recorded_on_first_change_after_close(self):
        watcher = self.watcher()
        self.at(0, watcher)
        self.assertEqual(self.at(300, watcher), 'start')
        key = self.automatic()[0].parent.name
        self.touch('master.db', offset=5)
        self.at(310, watcher)
        self.assertEqual(history_store.sessions(self.store, key), [])
        closed = self.new_backup(offset=10)
        self.at(320, watcher)
        self.assertEqual(history_store.sessions(self.store, key), [])
        started = self.touch('master.db', offset=20)
        self.at(330, watcher)
        self.touch('master.db-wal', offset=30)
        self.at(340, watcher)
        (session,) = history_store.sessions(self.store, key)
        self.assertEqual(session['source'], 'watcher')
        self.assertAlmostEqual(
            __import__('library_history').parse_time(session['started_at']).timestamp(), started, delta=0.01
        )
        self.assertGreater(started, closed)

    def test_session_start_found_when_the_folder_is_reached_through_a_link(self):
        # macOS reaches temporary folders as /var/… while captures record /private/var/….
        link = self.root / 'linked'
        link.mkdir()
        (link / 'parent').symlink_to(self.root, target_is_directory=True)
        self.store.set_setting('history_library_folder', str(link / 'parent' / 'rekordbox'))
        watcher = self.watcher()
        self.at(0, watcher)
        self.assertEqual(self.at(300, watcher), 'start')
        key = self.automatic()[0].parent.name
        self.new_backup(offset=10)
        self.at(320, watcher)
        self.touch('master.db', offset=20)
        self.at(330, watcher)
        self.assertEqual(len(history_store.sessions(self.store, key)), 1)

    def test_each_automatic_capture_is_logged_with_its_trigger_duration_and_size(self):
        # #282: the log says when a capture ran, so a later problem can be placed next to it.
        watcher = self.watcher()
        self.at(0, watcher)
        with self.assertLogs('history_watch', 'INFO') as logged:
            self.assertEqual(self.at(300, watcher), 'start')
        text = '\n'.join(logged.output)
        self.assertRegex(text, r'Automatic Library history capture started \(start\)')
        self.assertRegex(text, r'Automatic Library history capture finished \(start\) in [0-9.]+ s: [0-9]+ tracks')

    def test_a_capture_held_for_low_disk_space_is_logged_once(self):
        low = self.watcher(ratio=0.05)
        self.at(0, low)
        with self.assertLogs('history_watch', 'INFO') as logged:
            self.at(400, low)
            self.at(800, low)
        held = [line for line in logged.output if 'held' in line]
        self.assertEqual(len(held), 1, logged.output)
        self.assertIn('less than 20% free', held[0])

    def test_no_capture_when_disabled_or_disk_low(self):
        self.store.set_setting('history_auto_capture', False)
        watcher = self.watcher()
        self.assertIsNone(self.at(0, watcher))
        self.assertIsNone(self.at(400, watcher))
        self.store.set_setting('history_auto_capture', True)
        low = self.watcher(ratio=0.05)
        self.assertIsNone(self.at(1000, low))
        self.assertIsNone(self.at(1400, low))
        self.assertEqual(self.automatic(), [])
        self.assertEqual(low.state, 'low')

    def test_one_capture_per_library_at_a_time(self):
        watcher = self.watcher()
        key = watcher.lock_key(self.source)
        self.assertTrue(history_store.acquire(self.store, key, 'manual'))
        self.at(0, watcher)
        self.assertIsNone(self.at(400, watcher))
        self.assertEqual(self.automatic(), [])
        history_store.release(self.store, key, 'manual')
        self.assertEqual(self.at(460, watcher), 'start')

    def test_no_capture_while_a_manual_capture_job_runs(self):
        self.owner.tasks['job'] = {'status': 'running', '_title': 'Capturing a read-only source-folder snapshot'}
        watcher = self.watcher()
        self.at(0, watcher)
        self.assertIsNone(self.at(400, watcher))
        self.owner.tasks['job']['status'] = 'complete'
        self.assertEqual(self.at(460, watcher), 'start')

    def test_server_start_runs_the_watcher_hook_and_import_does_not(self):
        from unittest.mock import patch

        import app as application
        import desktop_launcher

        self.assertIsNone(application.HISTORY_WATCHER)
        self.assertIs(application.app.config['START_BACKGROUND'], application.start_history_watcher)
        calls = []

        class FakeServer:
            def serve_forever(self):
                calls.append('serve')

            def server_close(self):
                pass

            def shutdown(self):
                pass

        class FakeSocket:
            def getsockname(self):
                return ('127.0.0.1', 8765)

            def fileno(self):
                return 0

            def close(self):
                pass

        fake = SimpleNamespace(config={'START_BACKGROUND': lambda: calls.append('watcher')})
        with (
            patch.object(desktop_launcher, 'bind_first_available', return_value=FakeSocket()),
            patch('werkzeug.serving.make_server', return_value=FakeServer()),
            patch('builtins.print'),
        ):
            desktop_launcher.serve_application(fake, 8765, True)
        self.assertEqual(calls, ['watcher', 'serve'])


if __name__ == '__main__':
    unittest.main()

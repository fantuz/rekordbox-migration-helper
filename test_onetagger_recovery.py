"""Recover OneTagger write-backs that a stopped application left unfinished (#185)."""

import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from textwrap import dedent
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

import app
import onetagger_writeback
from onetagger_writeback import STAGED_RECORD, discard_staged, replace_audio
import test_onetagger_cli as cli_fixtures
from test_onetagger_cli import ENRICHED_TAGS, ORIGINAL_TAGS
from onetagger_bridge import read_tags
from workbench_store import Store

ROOT = Path(__file__).resolve().parent
STAGED = '.workbench-onetagger-*.tmp'


class Crash(BaseException):
    """Stands in for the process stopping: nothing after it runs."""


def stamp(path):
    info = path.stat()
    return [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns]


class StagedCopyCleanupTests(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.music = self.root / 'music'
        self.music.mkdir()
        self.operation = self.root / 'backups' / uuid4().hex
        self.operation.mkdir(parents=True)
        self.original = self.music / 'track.mp3'
        self.original.write_bytes(b'original audio ' * 4096)
        self.tagged = self.root / 'tagged.mp3'
        self.tagged.write_bytes(b'tagged audio ' * 8192)

    def crash_mid_copy(self):
        # A separate process stops for real while the staged copy is half written.
        script = dedent("""
            import os, sys
            from pathlib import Path
            import onetagger_writeback
            onetagger_writeback.CHUNK_SIZE = 4096
            original, tagged, backup = map(Path, sys.argv[1:4])
            def stamp(path):
                info = path.stat()
                return [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns]
            def checkpoint():
                if any(original.parent.glob('.workbench-onetagger-*.tmp')):
                    staged = next(original.parent.glob('.workbench-onetagger-*.tmp'))
                    if staged.stat().st_size >= 3 * 4096:
                        os._exit(9)
            onetagger_writeback.replace_audio(original, tagged, stamp(original), stamp(tagged), backup,
                                              checkpoint=checkpoint)
            os._exit(0)
        """)
        backup = self.operation / 'audio-1.mp3'
        result = subprocess.run(
            [sys.executable, '-c', script, str(self.original), str(self.tagged), str(backup)],
            cwd=ROOT,
            capture_output=True,
            timeout=60,
            check=False,
        )
        self.assertEqual(result.returncode, 9, result.stderr.decode(errors='replace'))
        return backup

    def test_a_stopped_write_back_leaves_a_recorded_staged_copy_that_is_removed(self):
        before = self.original.read_bytes()
        backup = self.crash_mid_copy()
        staged = list(self.music.glob(STAGED))
        self.assertEqual(len(staged), 1)
        self.assertGreater(staged[0].stat().st_size, 0)
        self.assertLess(staged[0].stat().st_size, self.tagged.stat().st_size)
        note = backup.with_name(backup.name + STAGED_RECORD)
        self.assertEqual(json.loads(note.read_text())['staged'], str(staged[0]))

        self.assertEqual(discard_staged(self.operation), 1)
        self.assertEqual(list(self.music.glob(STAGED)), [])
        self.assertFalse(note.exists())
        self.assertEqual(self.original.read_bytes(), before)
        self.assertEqual(backup.read_bytes(), before)
        self.assertEqual(discard_staged(self.operation), 0)

    def test_only_recorded_staged_copies_that_are_still_ours_are_removed(self):
        backup = self.crash_mid_copy()
        staged = next(self.music.glob(STAGED))
        note = backup.with_name(backup.name + STAGED_RECORD)
        unrecorded = self.music / ('.workbench-onetagger-' + 'f' * 32 + '.tmp')
        unrecorded.write_bytes(b'not ours')
        # A file that grew past the tagged copy is not a partial copy of it.
        staged.write_bytes(self.tagged.read_bytes() + b'more')
        self.assertEqual(discard_staged(self.operation), 0)
        self.assertTrue(staged.exists())
        self.assertTrue(note.exists())
        # A second name for the file means somebody else uses it.
        staged.write_bytes(b'partial')
        link = self.root / 'other-name'
        os.link(staged, link)
        self.assertEqual(discard_staged(self.operation), 0)
        self.assertTrue(staged.exists())
        link.unlink()
        # A note that names a file outside the original's folder is ignored.
        forged = self.operation / ('audio-2.mp3' + STAGED_RECORD)
        details = json.loads(note.read_text())
        forged.write_text(json.dumps({**details, 'staged': str(self.root / unrecorded.name)}))
        (self.root / unrecorded.name).write_bytes(b'x')
        self.assertEqual(discard_staged(self.operation), 1)
        self.assertFalse(staged.exists())
        self.assertTrue(unrecorded.exists())
        self.assertTrue((self.root / unrecorded.name).exists())
        self.assertTrue(forged.exists())

    def test_a_finished_or_failed_write_back_leaves_no_note(self):
        backup = self.operation / 'audio-1.mp3'
        replace_audio(self.original, self.tagged, stamp(self.original), stamp(self.tagged), backup)
        self.assertEqual(self.original.read_bytes(), self.tagged.read_bytes())
        self.assertEqual(sorted(p.name for p in self.operation.iterdir()), ['audio-1.mp3'])
        self.assertEqual(list(self.music.glob(STAGED)), [])

        def stop():
            if any(self.music.glob(STAGED)):
                raise RuntimeError('stop')

        failed = self.operation / 'audio-2.mp3'
        source = self.root / 'second.mp3'
        source.write_bytes(b'second tagged ' * 4096)
        with patch.object(onetagger_writeback, 'CHUNK_SIZE', 4096), self.assertRaises(RuntimeError):
            replace_audio(self.original, source, stamp(self.original), stamp(source), failed, checkpoint=stop)
        self.assertEqual(sorted(p.name for p in self.operation.iterdir()), ['audio-1.mp3'])
        self.assertEqual(list(self.music.glob(STAGED)), [])


class WritebackRecoveryTests(TestCase):
    for name in ('setUp', 'export', 'launch', 'offline_tagger', 'enrich', 'review', 'review_response', 'request_run'):
        locals()[name] = getattr(cli_fixtures.OneTaggerCliBridgeTests, name)
    del name

    def crash_while_staging(self, *_):
        if any(self.audio.parent.glob(STAGED)):
            raise Crash()

    def stopped_write(self, scan, crash):
        """Write back, but stop the way a closed application would: no clean-up runs."""

        def launch(work, *args, **kwargs):
            try:
                work(crash)
            except Crash:
                pass
            finally:
                # Releases the write gate; the persisted record stays as the crash left it.
                kwargs['on_finished'](None)
            return 'offline-job'

        with (
            patch.object(app, 'launch', side_effect=launch),
            patch.object(onetagger_writeback._Entry, 'discard', lambda *_: None),
            patch.object(onetagger_writeback, 'CHUNK_SIZE', 16),
        ):
            response = self.client.post(
                self.base + '/write',
                headers=self.headers,
                json={'track_ids': ['one'], 'review_revision': scan['review_revision'], 'confirmed': True},
            )
        self.assertEqual(response.status_code, 200, response.json)
        writeback = self.review_response()['writeback']
        self.assertEqual(writeback['status'], 'running')
        return writeback

    def test_restart_after_a_stop_mid_copy_removes_the_staged_copy_and_marks_it_interrupted(self):
        scan = self.enrich()

        writeback = self.stopped_write(scan, self.crash_while_staging)
        operation = Path(writeback['backup_directory'])
        self.assertEqual(len(list(self.audio.parent.glob(STAGED))), 1)

        self.assertTrue(app.recover_onetagger_writebacks())
        self.assertEqual(list(self.audio.parent.glob(STAGED)), [])
        self.assertEqual([p for p in operation.iterdir() if p.name.endswith(STAGED_RECORD)], [])
        review = self.review_response()
        self.assertEqual(review['writeback']['status'], 'interrupted')
        self.assertEqual(review['writeback']['rows'], [])
        self.assertEqual(self.audio.read_bytes(), self.bytes)
        self.assertFalse(review['scan']['rows'][0].get('written_to_source'))

    def test_an_original_replaced_just_before_the_stop_is_listed_with_its_backup(self):
        scan = self.enrich()
        replace = os.replace

        def stop_after_replace(source, target, **kwargs):
            replace(source, target, **kwargs)
            if Path(source).name.startswith('.workbench-onetagger-'):
                raise Crash()

        with patch('onetagger_writeback.os.replace', side_effect=stop_after_replace):
            writeback = self.stopped_write(scan, lambda *_: None)
        self.assertEqual(read_tags(self.audio)[0], ENRICHED_TAGS)

        self.assertTrue(app.recover_onetagger_writebacks())
        review = self.review_response()['writeback']
        self.assertEqual(review['status'], 'interrupted')
        self.assertEqual(
            [(r['track_id'], r['status'], r['backup']) for r in review['rows']], [('one', 'interrupted', 'audio-1.mp3')]
        )
        backup = Path(writeback['backup_directory']) / 'audio-1.mp3'
        self.assertEqual(backup.read_bytes(), self.bytes)
        self.assertEqual(read_tags(backup)[0], ORIGINAL_TAGS)

    def test_a_live_write_back_is_not_interrupted(self):
        scan = self.enrich()
        writeback = self.stopped_write(scan, self.crash_while_staging)
        self.assertEqual(writeback['status'], 'running')
        gate = next(
            cell.cell_contents
            for cell in app.app.view_functions['onetagger_write_copies'].__closure__
            if type(cell.cell_contents).__name__ == 'lock'
        )
        with gate:
            self.assertFalse(app.recover_onetagger_writebacks())
        self.assertEqual(self.review_response()['writeback']['status'], 'running')
        self.assertTrue(app.recover_onetagger_writebacks())
        self.assertEqual(self.review_response()['writeback']['status'], 'interrupted')


class StartupRecoveryTests(TestCase):
    def test_starting_the_application_recovers_a_stopped_write_back(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name).resolve()
        data, music = root / 'data', root / 'music'
        music.mkdir()
        original = music / 'track.mp3'
        original.write_bytes(b'original audio')
        operation = data / 'exports' / 'onetagger-backups' / uuid4().hex
        operation.mkdir(parents=True)
        (operation / 'audio-1.mp3').write_bytes(b'original audio')
        (operation / 'original-paths.json').write_text(
            json.dumps([{'backup': 'audio-1.mp3', 'original_path': str(original), 'track_id': 'one'}])
        )
        staged = music / ('.workbench-onetagger-' + 'a' * 32 + '.tmp')
        staged.write_bytes(b'tagged')
        (operation / ('audio-1.mp3' + STAGED_RECORD)).write_text(
            json.dumps(
                {'staged': str(staged), 'original': str(original), 'device': original.stat().st_dev, 'size': 100}
            )
        )
        identity = uuid4().hex
        writeback = {
            'operation': operation.name,
            'generation': 'g',
            'status': 'running',
            'backup_directory': str(operation),
            'rows': [],
            'written': 0,
            'failed': 0,
        }
        Store(data / 'workbench-sidecar.sqlite3').set_setting(
            'onetagger:' + identity,
            {
                'id': identity,
                'tracks': [],
                'snapshot': 's',
                'scope_key': 'k',
                'created': 'c',
                'scan_generation': 'g',
                'scan': {'rows': [{'track_id': 'one', 'file_stamp': stamp(original)}]},
                'writeback': writeback,
            },
        )

        environment = {**os.environ, 'LIBRARY_WORKBENCH_DATA_DIR': str(data)}
        result = subprocess.run(
            [sys.executable, '-c', 'import app'],
            cwd=ROOT,
            env=environment,
            capture_output=True,
            timeout=120,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr.decode(errors='replace'))
        self.assertFalse(staged.exists())
        self.assertEqual(original.read_bytes(), b'original audio')
        self.assertTrue((operation / 'audio-1.mp3').exists())
        record = Store(data / 'workbench-sidecar.sqlite3').setting('onetagger:' + identity)
        self.assertEqual(record['writeback']['status'], 'interrupted')
        self.assertEqual(record['writeback']['rows'], [])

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

from werkzeug.exceptions import Conflict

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
        self.backup = self.operation / 'audio-1.mp3'

    def replace(self, **options):
        return replace_audio(
            self.original, self.tagged, stamp(self.original), stamp(self.tagged), self.backup, **options
        )

    def assert_unpublished(self, before):
        self.assertEqual(self.original.read_bytes(), before)
        self.assertEqual(list(self.music.glob(STAGED)), [])
        self.assertEqual(list(self.operation.iterdir()), [])

    def test_refusals_leave_the_original_untouched_and_do_not_start_a_backup(self):
        before = self.original.read_bytes()
        source, copy = stamp(self.original), stamp(self.tagged)
        for original, reviewed, target in (
            ('relative.mp3', source, self.backup),
            (self.music / '..' / 'track.mp3', source, self.backup),
            (self.original, source, self.original),
            (self.original, source, self.tagged / 'backup'),
            (self.original, source[:-1], self.backup),
            (self.original, [*source[:2], 0, *source[3:]], self.backup),
            (self.original, [*source[:2], True, *source[3:]], self.backup),
            (self.original, copy, self.backup),
        ):
            with self.subTest(original=original, reviewed=reviewed, target=target), self.assertRaises(ValueError):
                replace_audio(original, self.tagged, reviewed, copy, target)
        with (
            patch('onetagger_writeback.os.access', return_value=False),
            self.assertRaisesRegex(ValueError, 'read-only'),
        ):
            self.replace()
        with self.assertRaises(Conflict):
            replace_audio(self.music, self.tagged, source, copy, self.backup)
        if os.name == 'nt':
            with self.assertRaisesRegex(ValueError, 'ordinary Windows file names'):
                replace_audio(self.original, self.tagged, source, copy, self.operation / 'NUL.mp3')
        self.assert_unpublished(before)
        self.backup.write_bytes(b'already backed up')
        with self.assertRaises(FileExistsError):
            self.replace()
        self.assertEqual(self.backup.read_bytes(), b'already backed up')
        self.assertEqual(self.original.read_bytes(), before)

    def test_a_journal_flush_failure_removes_the_partial_note_and_allows_a_retry(self):
        before = self.original.read_bytes()
        fsync = os.fsync

        def fail_journal(fd):
            if any(self.operation.glob('*' + STAGED_RECORD)):
                raise OSError('journal full')
            fsync(fd)

        with (
            patch('onetagger_writeback.os.fsync', side_effect=fail_journal),
            self.assertRaisesRegex(OSError, 'journal full'),
        ):
            self.replace()
        self.assert_unpublished(before)
        self.replace()
        self.assertEqual(self.backup.read_bytes(), before)
        self.assertEqual(self.original.read_bytes(), self.tagged.read_bytes())

    def test_publication_requires_one_commit_and_keeps_a_completed_backup(self):
        before = self.original.read_bytes()
        with self.assertRaisesRegex(RuntimeError, 'did not publish'):
            self.replace(publish=lambda commit: None)
        self.assert_unpublished(before)

        def publish_twice(commit):
            commit()
            commit()

        with self.assertRaisesRegex(RuntimeError, 'already published'):
            self.replace(publish=publish_twice)
        self.assertEqual(self.backup.read_bytes(), before)
        self.assertEqual(self.original.read_bytes(), self.tagged.read_bytes())
        self.assertEqual(list(self.music.glob(STAGED)), [])

    def test_a_changed_backup_is_not_removed_when_commit_is_refused(self):
        before = self.original.read_bytes()
        replacement = self.root / 'other'
        replacement.write_bytes(b'not the backup')

        def switch_backup(commit):
            replacement.replace(self.backup)
            commit()

        with self.assertRaises(Conflict):
            self.replace(publish=switch_backup)
        self.assertEqual(self.original.read_bytes(), before)
        self.assertEqual(self.backup.read_bytes(), b'not the backup')
        self.assertEqual(list(self.music.glob(STAGED)), [])

    def test_interruption_just_after_the_rename_does_not_discard_the_only_original(self):
        before = self.original.read_bytes()
        replace = os.replace

        def stop_after_rename(*args, **kwargs):
            replace(*args, **kwargs)
            raise Crash()

        with patch('onetagger_writeback.os.replace', side_effect=stop_after_rename), self.assertRaises(Crash):
            self.replace()
        self.assertEqual(self.original.read_bytes(), self.tagged.read_bytes())
        self.assertEqual(self.backup.read_bytes(), before)

    def test_a_refused_rename_leaves_no_partial_files_and_can_be_retried(self):
        before = self.original.read_bytes()
        with patch('onetagger_writeback.os.replace', side_effect=PermissionError), self.assertRaises(PermissionError):
            self.replace()
        self.assert_unpublished(before)
        self.replace()
        self.assertEqual(self.backup.read_bytes(), before)

    def test_a_rename_error_after_the_file_moved_keeps_the_original_backup(self):
        before = self.original.read_bytes()
        replace = os.replace

        for changed in (False, True):
            self.original.write_bytes(before)

            def lost_response(*args, **kwargs):
                replace(*args, **kwargs)
                if changed:
                    self.original.write_bytes(b'new contents')
                else:
                    raise OSError('rename result unavailable')

            with (
                self.subTest(changed=changed),
                patch('onetagger_writeback.os.replace', side_effect=lost_response),
                self.assertRaises(onetagger_writeback.UnconfirmedReplacement),
            ):
                self.replace()
            self.assertEqual(self.original.read_bytes(), b'new contents' if changed else self.tagged.read_bytes())
            self.assertEqual(self.backup.read_bytes(), before)
            self.backup.rename(self.operation / f'kept-{changed}.mp3')

    def test_changed_or_short_outputs_are_never_published(self):
        before = self.original.read_bytes()
        transfer = onetagger_writeback._transfer
        for truncate_backup in (True, False):

            def incomplete(source, target, *args, **kwargs):
                identity = transfer(source, target, *args, **kwargs)
                if (target.path == self.backup) == truncate_backup:
                    target.path.write_bytes(b'incomplete')
                return identity

            with self.subTest(backup=truncate_backup), patch('onetagger_writeback._transfer', side_effect=incomplete):
                with self.assertRaises(Conflict):
                    self.replace()
                self.assert_unpublished(before)

    def test_a_folder_changed_after_staging_prevents_publication(self):
        before = self.original.read_bytes()

        def folder_changed(commit):
            with patch('onetagger_writeback._directories', return_value=()):
                commit()

        with self.assertRaisesRegex(Conflict, 'folder changed'):
            self.replace(publish=folder_changed)
        self.assert_unpublished(before)

    def test_a_different_copy_opened_after_the_path_check_is_refused(self):
        before = self.original.read_bytes()
        other = self.root / 'different.mp3'
        other.write_bytes(b'not reviewed')
        open_entry = onetagger_writeback._Entry.open

        def changed_before_open(entry, *args, **kwargs):
            if entry.path == self.tagged:
                other.replace(self.tagged)
            return open_entry(entry, *args, **kwargs)

        with patch.object(onetagger_writeback._Entry, 'open', changed_before_open), self.assertRaises(Conflict):
            self.replace()
        self.assert_unpublished(before)
        self.assertEqual(self.tagged.read_bytes(), b'not reviewed')

    def test_an_output_identity_change_at_creation_stops_the_transfer(self):
        before = self.original.read_bytes()
        stat = onetagger_writeback._Entry.stat
        changed = False

        def other_output(entry):
            nonlocal changed
            if not changed and entry.path == self.backup:
                changed = True
                return self.tagged.stat()
            return stat(entry)

        with patch.object(onetagger_writeback._Entry, 'stat', other_output), self.assertRaises(Conflict):
            self.replace()
        self.assert_unpublished(before)

    def test_a_short_read_or_growth_while_copying_aborts_without_publishing(self):
        before = self.original.read_bytes()
        for mode in ('wb', 'ab'):
            self.tagged.write_bytes(b'approved bytes')

            def change_copy():
                if any(self.music.glob(STAGED)):
                    with self.tagged.open(mode) as stream:
                        if mode == 'ab':
                            stream.write(b'late bytes')

            with self.subTest(mode=mode), self.assertRaises(Conflict):
                self.replace(checkpoint=change_copy)
            self.assert_unpublished(before)

    def test_temporarily_unavailable_staging_directory_retains_the_note_until_recovery(self):
        before = self.original.read_bytes()
        stat = onetagger_writeback._Entry.stat
        published = False

        def publish(commit):
            nonlocal published
            result = commit()
            published = True
            return result

        def unavailable(entry):
            if published and entry.path.match(STAGED):
                raise PermissionError
            return stat(entry)

        with patch.object(onetagger_writeback._Entry, 'stat', unavailable):
            self.replace(publish=publish)
        self.assertEqual(len(list(self.operation.glob('*' + STAGED_RECORD))), 1)
        self.assertEqual(discard_staged(self.operation), 0)
        self.assertEqual(list(self.operation.iterdir()), [self.backup])
        self.assertEqual(self.backup.read_bytes(), before)
        self.assertEqual(self.original.read_bytes(), self.tagged.read_bytes())

    def test_recovery_ignores_damaged_or_incomplete_notes_and_retries_unavailable_files(self):
        staged = self.music / ('.workbench-onetagger-' + 'a' * 32 + '.tmp')
        staged.write_bytes(b'partial')
        note = self.operation / ('audio-1.mp3' + STAGED_RECORD)
        valid = dict(staged=str(staged), original=str(self.original), device=self.original.stat().st_dev, size=100)
        for invalid in (
            b'{',
            b'x' * 65537,
            b'[]',
            json.dumps({**valid, 'device': True}).encode(),
            json.dumps({**valid, 'original': 'relative'}).encode(),
            json.dumps({**valid, 'staged': str(self.original)}).encode(),
        ):
            with self.subTest(length=len(invalid)):
                note.write_bytes(invalid)
                self.assertEqual(discard_staged(self.operation), 0)
                self.assertEqual(note.read_bytes(), invalid)
                self.assertEqual(staged.read_bytes(), b'partial')
        note.write_text(json.dumps(valid))
        self.assertEqual(discard_staged(self.root / 'not mounted'), 0)
        with patch('onetagger_writeback._entry', side_effect=PermissionError):
            self.assertEqual(discard_staged(self.operation), 0)
        with patch.object(onetagger_writeback._Entry, 'discard', return_value=None):
            self.assertEqual(discard_staged(self.operation), 0)
        self.assertTrue(staged.exists())
        self.assertTrue(note.exists())
        with patch.object(Path, 'unlink', side_effect=PermissionError):
            discard_staged(self.operation)
        self.assertTrue(note.exists())
        discard_staged(self.operation)
        self.assertFalse(staged.exists())
        self.assertFalse(note.exists())

    def crash_mid_copy(self):
        # A separate process stops for real while the staged copy is partly written.
        script = dedent("""
            import os, sys
            from functools import partial
            from pathlib import Path
            import onetagger_writeback
            onetagger_writeback.CHUNK_SIZE = 4096
            # A Mac's default buffer can hold this entire fixture. Limit buffering
            # in the child so stat sees the staged prefix before the final flush.
            os.fdopen = partial(os.fdopen, buffering=onetagger_writeback.CHUNK_SIZE)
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
        partial_copy = staged[0].read_bytes()
        self.assertEqual(len(partial_copy), 3 * 4096)
        self.assertLess(len(partial_copy), self.tagged.stat().st_size)
        self.assertEqual(partial_copy, self.tagged.read_bytes()[: len(partial_copy)])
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

    def test_an_unverified_replacement_is_reported_with_its_backup(self):
        scan = self.enrich()
        entry = onetagger_writeback._Entry
        original = self.audio.resolve()
        stat = entry.stat
        replace = os.replace
        renamed = False

        def remember_rename(source, target, **kwargs):
            nonlocal renamed
            replace(source, target, **kwargs)
            if Path(source).name.startswith('.workbench-onetagger-'):
                renamed = True

        def unavailable_after_rename(item):
            if renamed and item.path == original:
                raise PermissionError
            return stat(item)

        with (
            patch('onetagger_writeback.os.replace', side_effect=remember_rename),
            patch.object(entry, 'stat', unavailable_after_rename),
        ):
            response = cli_fixtures.OneTaggerCliBridgeTests.write(self, scan)
        self.assertEqual(response.status_code, 200, response.json)
        self.assertEqual(read_tags(self.audio)[0], ENRICHED_TAGS)
        result = self.review_response()['writeback']
        self.assertEqual(result['status'], 'interrupted')
        self.assertEqual((result['written'], result['failed']), (0, 1))
        self.assertEqual(result['rows'][0]['status'], 'interrupted')
        self.assertTrue(result['rows'][0]['verification_failed'])
        self.assertEqual(result['rows'][0]['backup'], 'audio-1.mp3')
        self.assertEqual((Path(result['backup_directory']) / 'audio-1.mp3').read_bytes(), self.bytes)
        # A restart between persisting the row and closing the batch must not list its backup twice.
        key = 'onetagger:' + self.identity
        saved = self.store.setting(key)
        saved['writeback']['status'] = 'running'
        self.store.set_setting(key, saved)
        self.assertTrue(app.recover_onetagger_writebacks())
        self.assertEqual(self.review_response()['writeback']['rows'], result['rows'])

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

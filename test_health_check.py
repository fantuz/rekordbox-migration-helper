"""The headless health check on synthetic sources: exit statuses, privacy and clean-up."""

from contextlib import closing, redirect_stderr, redirect_stdout
from datetime import datetime
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import health_check
from native_export import mutable_copy
from platform_paths import default_data_directory
from temporary_files import OWNER, TemporaryWorkspace

ROOT = Path(__file__).resolve().parent
# Every synthetic title, artist, album, playlist and recorded path carries one of these words.
PRIVATE = ('Synthetic', 'Fixture')
STATUSES = {'clear', 'issue', 'review', 'unknown', 'not_checked'}


def xml_track(identity, **changes):
    values = {
        'TrackID': identity,
        'Name': 'Synthetic title ' + identity,
        'Artist': 'Fixture Artist',
        'Album': 'Fixture Album',
        'Genre': 'House',
        'Year': '2020',
        'AverageBpm': '124',
        'TotalTime': '300',
        'Location': 'file://localhost/C:/Fixture%20Music/' + identity + '.mp3',
    }
    values.update(changes)
    return '<TRACK ' + ' '.join(key + '="' + value + '"' for key, value in values.items() if value is not None) + '/>'


def write_xml(path, tracks, playlist=('1',)):
    """A small collection export; a playlist key without a track is an unresolved reference."""
    members = ''.join('<TRACK Key="' + key + '"/>' for key in playlist)
    path.write_text(
        '<DJ_PLAYLISTS><PRODUCT Version="6.8.5"/><COLLECTION>'
        + ''.join(tracks)
        + '</COLLECTION><PLAYLISTS><NODE Name="ROOT" Type="0"><NODE Name="Fixture set" Type="1" KeyType="0">'
        + members
        + '</NODE></NODE></PLAYLISTS></DJ_PLAYLISTS>',
        encoding='utf-8',
    )
    return path


def library_folder(root, *, broken=False, title_column=True, untagged=0, repeated=False):
    """A synthetic desktop library folder with an unencrypted ``master.db``."""
    root.mkdir()
    with closing(sqlite3.connect(root / 'master.db')) as db:
        db.executescript(
            'CREATE TABLE djmdContent(ID TEXT,'
            + ('Title TEXT,' if title_column else '')
            + '''FolderPath TEXT,ArtistID TEXT,AlbumID TEXT,GenreID TEXT,ReleaseYear INTEGER,BPM INTEGER,
                Length INTEGER,Rating INTEGER,rb_local_deleted INTEGER DEFAULT 0);
            CREATE TABLE djmdArtist(ID TEXT,Name TEXT,rb_local_deleted INTEGER DEFAULT 0);
            CREATE TABLE djmdAlbum(ID TEXT,Name TEXT,rb_local_deleted INTEGER DEFAULT 0);
            CREATE TABLE djmdGenre(ID TEXT,Name TEXT,rb_local_deleted INTEGER DEFAULT 0);
            CREATE TABLE djmdCue(ID TEXT,ContentID TEXT,Comment TEXT,rb_local_deleted INTEGER DEFAULT 0);
            INSERT INTO djmdArtist VALUES('artist','Fixture Artist',0);
            INSERT INTO djmdAlbum VALUES('album','Fixture Album',0);
            INSERT INTO djmdGenre VALUES('genre','House',0);'''
        )
        if title_column:
            rows = [
                ('a', 'Synthetic opener', 'C:/Fixture Music/opener.mp3', 'genre'),
                ('b', 'Synthetic closer', 'C:/Fixture Music/closer.mp3', 'genre'),
            ]
            rows += [
                ('u' + str(n), 'Synthetic untagged ' + str(n), 'C:/Fixture Music/untagged-' + str(n) + '.mp3', None)
                for n in range(untagged)
            ]
            if repeated:
                rows.append(('c', 'Synthetic repeat', 'C:/Fixture Music/OPENER.mp3', 'genre'))
            db.executemany("INSERT INTO djmdContent VALUES(?,?,?,'artist','album',?,2020,12400,300,3,0)", rows)
        if broken:
            db.execute("INSERT INTO djmdCue VALUES('cue','not-a-track','Fixture cue',0)")
        db.commit()
    return root


def fingerprint(path):
    """Names, bytes and modification times of a file or of everything in a folder."""
    files = [path] if path.is_file() else sorted(p for p in path.rglob('*') if p.is_file())
    return [(str(p.relative_to(path.parent)), sha256(p.read_bytes()).hexdigest(), p.stat().st_mtime_ns) for p in files]


def entries(folder):
    return sorted(str(p.relative_to(folder)) for p in folder.rglob('*'))


# A run for the stop tests: it captures the source, leaves a mark and waits for the stop request.
# The removal of the working folder leaves a mark too and can be slowed, to be asked to stop again.
# With "ending", the process waits after the command has returned, as the interpreter takes a
# moment to end after a large library, until the test has asked it to stop once more.
STOPPABLE = '''
import pathlib, signal, sys, time
import health_check
from temporary_files import TemporaryWorkspace

marks, again = pathlib.Path(sys.argv[1]), sys.argv[2]
pause = 1 if again == 'removing' else 0
capture, remove = health_check.analyze_folder, TemporaryWorkspace.cleanup
# A job as a scheduler starts it: no stop request is ignored, however the test run itself was started.
signal.signal(signal.SIGINT, signal.default_int_handler)
signal.signal(signal.SIGTERM, signal.SIG_DFL)
signal.signal(signal.SIGHUP, signal.SIG_DFL)


def slow_capture(*arguments, **options):
    result = capture(*arguments, **options)
    (marks / 'captured').touch()
    time.sleep(60)
    return result


def slow_removal(workspace):
    if not workspace.cleaned:
        (marks / 'removing').touch()
        try:
            time.sleep(pause)
        except BaseException:
            (marks / 'interrupted').touch()
            raise
    remove(workspace)


health_check.analyze_folder = slow_capture
TemporaryWorkspace.cleanup = slow_removal
status = health_check.main(sys.argv[3:])
if again == 'ending':
    (marks / 'ending').touch()
    deadline = time.monotonic() + 30
    while not (marks / 'sent').exists() and time.monotonic() < deadline:
        time.sleep(0.01)
sys.exit(status)
'''


def refusing_stat(closed):
    """``os.stat`` as the system answers for everything in a folder that the account may not enter."""
    real = os.stat

    def stat(path, *arguments, **options):
        if not isinstance(path, int) and closed in Path(os.fsdecode(path)).parents:
            raise PermissionError(13, 'Permission denied', os.fsdecode(path))
        return real(path, *arguments, **options)

    return patch('os.stat', stat)


class HealthCheckTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.data = self.root / 'data'
        self.report = self.root / 'out' / 'health.json'

    def run_command(self, *arguments):
        """Run the command in this process; return its exit status, standard output and standard error."""
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            try:
                status = health_check.main([str(value) for value in arguments])
            except SystemExit as stop:
                status = stop.code
        return status, out.getvalue(), err.getvalue()

    def run_check(self, source, *options, report=None):
        return self.run_command(source, '--report', report or self.report, '--data-dir', self.data, *options)

    def run_process(self, *arguments, interpreter=(), **options):
        """Run the command as a scheduler does, in its own process: what any library writes to standard error counts."""
        result = subprocess.run(
            [sys.executable, *interpreter, ROOT / 'health_check.py', *arguments],
            cwd=self.root,
            env=options.pop('env', {**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'}),
            stdout=options.pop('stdout', subprocess.PIPE),
            stderr=subprocess.PIPE,
            text=True,
        )
        return result.returncode, result.stdout or '', result.stderr

    def saved(self, path=None):
        return json.loads((path or self.report).read_text(encoding='utf-8'))

    def checks(self, path=None):
        return {row['id']: (row['status'], row['count']) for row in self.saved(path)['checks']}

    def assert_nothing_kept(self):
        """The data folder keeps the empty parent of the private working folders and nothing else."""
        self.assertEqual(entries(self.data), ['.temporary'])

    def test_a_clean_collection_xml_exits_zero_and_records_version_time_kind_and_checks(self):
        source = write_xml(self.root / 'collection.xml', [xml_track('1'), xml_track('2')])
        status, out, err = self.run_check(source)
        self.assertEqual((status, err), (0, ''))
        report = self.saved()
        self.assertEqual(report['report'], 'Library Workbench health check')
        self.assertEqual(report['tool_version'], (ROOT / 'VERSION').read_text(encoding='utf-8').strip())
        self.assertIsNotNone(datetime.fromisoformat(report['created']).tzinfo)
        self.assertEqual(report['depth'], 'quick')
        self.assertEqual(report['source'], {'kind': 'collection XML', 'tracks': 2})
        self.assertEqual((report['issues'], report['exit_status'], report['baseline']), (0, 0, None))
        for row in report['checks']:
            self.assertEqual(set(row), {'id', 'title', 'status', 'count'})
            self.assertIn(row['status'], STATUSES)
        # XML cannot establish database integrity, and unchecked evidence is never reported as clear.
        self.assertEqual(
            self.checks(),
            {
                'database': ('not_checked', None),
                'schema': ('not_checked', None),
                'relationships': ('clear', 0),
                'duplicate_paths': ('not_checked', None),
                'metadata': ('clear', 0),
                'audio': ('not_checked', None),
                'assets': ('not_checked', None),
                'cloud': ('unknown', None),
            },
        )
        self.assertIn('Library Workbench ' + report['tool_version'] + ' health check: collection XML, 2 tracks', out)
        self.assertIn('Database integrity: not checked', out)
        self.assertIn('Metadata consistency: clear (0)', out)
        self.assertIn('Result: no check reports an issue.', out)

    def test_a_clean_library_folder_exits_zero_and_leaves_the_source_and_data_folder_alone(self):
        source = library_folder(self.root / 'rekordbox')
        before = fingerprint(source)
        status, out, err = self.run_check(source)
        self.assertEqual((status, err), (0, ''))
        self.assertEqual(self.saved()['source'], {'kind': 'library folder', 'tracks': 2})
        checks = self.checks()
        self.assertEqual(
            [checks[key] for key in ('database', 'schema', 'relationships', 'duplicate_paths')],
            [('clear', None), ('clear', 0), ('clear', 0), ('clear', 0)],
        )
        self.assertIn('library folder, 2 tracks', out)
        # No database journal, lock or report appears in the source; the private copy is gone.
        self.assertEqual(fingerprint(source), before)
        self.assertEqual(entries(source), ['master.db'])
        self.assert_nothing_kept()
        self.assertEqual(entries(self.report.parent), ['health.json'])

    def test_subfolders_of_the_library_folder_are_not_walked(self):
        # As on the Source analyzer page without its optional inventory: analysis and artwork folders can be huge.
        source = library_folder(self.root / 'rekordbox')
        (source / 'share' / 'PIONEER' / 'USBANLZ').mkdir(parents=True)
        (source / 'share' / 'PIONEER' / 'USBANLZ' / 'ANLZ0000.DAT').write_bytes(b'fixture')
        listed, scan = [], os.scandir

        def noting(path='.'):
            # The removal of the working folder lists by file descriptor; the analyzer lists by path.
            if not isinstance(path, int):
                listed.append(Path(os.fsdecode(path)).resolve())
            return scan(path)

        with patch('os.scandir', noting):
            status, _, err = self.run_check(source)
        self.assertEqual((status, err), (0, ''))
        self.assertIn(source, listed)
        self.assertEqual([path for path in listed if source in path.parents], [])

    def test_a_selected_master_db_is_checked_like_its_folder(self):
        source = library_folder(self.root / 'rekordbox')
        status, _, err = self.run_check(source / 'master.db')
        self.assertEqual((status, err), (0, ''))
        self.assertEqual(self.saved()['source'], {'kind': 'library folder', 'tracks': 2})

    def test_an_encrypted_library_with_an_open_journal_is_checked_from_the_private_copy(self):
        source = self.root / 'rekordbox'
        source.mkdir()
        db = mutable_copy(source / 'master.db')
        self.addCleanup(db.close)
        db.execute('PRAGMA journal_mode=WAL')
        db.execute('PRAGMA wal_autocheckpoint=0')
        db.executescript(
            '''CREATE TABLE djmdContent(ID TEXT,Title TEXT,FolderPath TEXT,rb_local_deleted INTEGER DEFAULT 0);
            INSERT INTO djmdContent VALUES('a','Synthetic opener','C:/Fixture Music/opener.mp3',0);'''
        )
        db.commit()
        self.assertGreater((source / 'master.db-wal').stat().st_size, 0)
        before = fingerprint(source)
        status, out, err = self.run_check(source)
        self.assertEqual((status, err), (0, ''))
        # The track exists only in the journal; one track shows that the private copy was read with it.
        self.assertIn('library folder, 1 track\n', out)
        self.assertEqual(self.checks()['database'], ('clear', None))
        self.assertEqual(fingerprint(source), before)
        self.assert_nothing_kept()

    def test_a_check_that_reports_an_issue_exits_one(self):
        folder = library_folder(self.root / 'rekordbox', broken=True)
        before = fingerprint(folder)
        status, out, err = self.run_check(folder)
        self.assertEqual((status, err), (1, ''))
        report = self.saved()
        self.assertEqual((report['issues'], report['exit_status']), (1, 1))
        self.assertIn(
            {'id': 'relationships', 'title': 'Broken record references', 'status': 'issue', 'count': 1},
            report['checks'],
        )
        self.assertIn('Broken record references: issue (1)', out)
        self.assertIn('Result: 1 check reports an issue.', out)
        self.assertEqual(fingerprint(folder), before)
        self.assert_nothing_kept()

        xml = write_xml(self.root / 'collection.xml', [xml_track('1')], playlist=('1', '404'))
        before = fingerprint(xml)
        status, _, err = self.run_check(xml)
        self.assertEqual((status, err), (1, ''))
        self.assertEqual(self.checks()['relationships'], ('issue', 1))
        self.assertEqual(fingerprint(xml), before)
        self.assert_nothing_kept()

    def test_findings_that_need_review_do_not_fail_the_run(self):
        source = library_folder(self.root / 'rekordbox', untagged=2, repeated=True)
        status, out, _ = self.run_check(source)
        self.assertEqual(status, 0)
        self.assertEqual(self.checks()['metadata'], ('review', 2))
        self.assertEqual(self.checks()['duplicate_paths'], ('review', 1))
        self.assertIn('Repeated recorded paths: review (1)', out)

    def test_a_database_without_readable_tracks_reports_its_issue_and_no_metadata_result(self):
        source = library_folder(self.root / 'rekordbox', title_column=False)
        status, out, err = self.run_check(source)
        self.assertEqual((status, err), (1, ''))
        self.assertEqual(self.checks()['schema'], ('issue', 1))
        # No track was read, so metadata consistency is unchecked rather than clear.
        self.assertEqual(self.checks()['metadata'], ('not_checked', None))
        self.assertEqual(self.saved()['source'], {'kind': 'library folder', 'tracks': None})
        self.assertIn('library folder, tracks not read', out)
        self.assert_nothing_kept()

    def test_a_database_that_fails_the_sqlite_integrity_check_exits_one(self):
        source = library_folder(self.root / 'rekordbox')
        database = source / 'master.db'
        with closing(sqlite3.connect(database)) as db:
            db.execute('CREATE TABLE fixtureIndexed(k TEXT)')
            db.execute('CREATE INDEX fixtureIndex ON fixtureIndexed(k)')
            db.execute("INSERT INTO fixtureIndexed VALUES('indexed-key-one')")
            db.commit()
            page_size = db.execute('PRAGMA page_size').fetchone()[0]
            page = db.execute("SELECT rootpage FROM sqlite_schema WHERE name='fixtureIndex'").fetchone()[0]
        # Change the key in the index page only: the table stays readable and no longer matches its index.
        content = bytearray(database.read_bytes())
        start = page_size * (page - 1)
        at = content.index(b'indexed-key-one', start, start + page_size)
        content[at : at + 15] = b'indexed-key-two'
        database.write_bytes(content)
        before = fingerprint(source)
        status, out, err = self.run_check(source)
        self.assertEqual((status, err), (1, ''))
        self.assertEqual(self.checks()['database'], ('issue', None))
        # The analyzer saves no track metadata from a database that failed the check; it still counted the tracks.
        self.assertEqual(self.checks()['metadata'], ('not_checked', None))
        self.assertEqual(self.saved()['source'], {'kind': 'library folder', 'tracks': 2})
        self.assertIn('Database integrity: issue', out)
        self.assertEqual(fingerprint(source), before)
        self.assert_nothing_kept()

    def test_a_count_that_rose_above_the_baseline_exits_one(self):
        source = self.root / 'collection.xml'
        baseline = self.root / 'baseline.json'
        write_xml(source, [xml_track('1'), xml_track('2', Genre=None)])
        self.assertEqual(self.run_check(source, report=baseline)[0], 0)
        self.assertEqual(self.checks(baseline)['metadata'], ('review', 1))

        write_xml(source, [xml_track('1'), xml_track('2', Genre=None), xml_track('3', Genre=None)])
        status, out, err = self.run_check(source, '--baseline', baseline)
        self.assertEqual((status, err), (1, ''))
        report = self.saved()
        self.assertEqual((report['issues'], report['exit_status']), (0, 1))
        self.assertEqual(report['baseline']['created'], self.saved(baseline)['created'])
        self.assertEqual(report['baseline']['tool_version'], self.saved(baseline)['tool_version'])
        self.assertEqual(
            report['baseline']['regressions'],
            [{'check': 'metadata', 'title': 'Metadata consistency', 'baseline': 1, 'current': 2}],
        )
        self.assertIn('Metadata consistency rose from 1 to 2', out)
        self.assertIn('Result: no check reports an issue; 1 count is worse than in the baseline.', out)
        self.assert_nothing_kept()

    def test_equal_or_lower_counts_than_the_baseline_exit_zero(self):
        source = self.root / 'collection.xml'
        worse = self.root / 'worse.json'
        write_xml(source, [xml_track('1'), xml_track('2', Genre=None), xml_track('3', Genre=None)])
        self.assertEqual(self.run_check(source, report=worse)[0], 0)
        status, out, _ = self.run_check(source, '--baseline', worse)
        self.assertEqual(status, 0)
        self.assertEqual(self.saved()['baseline']['regressions'], [])
        self.assertIn('Result: no check reports an issue; no count is worse than in the baseline.', out)

        write_xml(source, [xml_track('1'), xml_track('2', Genre=None)])
        # The baseline may be the file the new report replaces: it is read first.
        status, _, _ = self.run_check(source, '--baseline', worse, report=worse)
        self.assertEqual(status, 0)
        self.assertEqual(self.checks(worse)['metadata'], ('review', 1))
        self.assertEqual(self.saved(worse)['baseline']['regressions'], [])

    def test_an_issue_still_exits_one_when_the_baseline_had_it(self):
        source = write_xml(self.root / 'collection.xml', [xml_track('1')], playlist=('1', '404'))
        baseline = self.root / 'baseline.json'
        self.assertEqual(self.run_check(source, report=baseline)[0], 1)
        status, out, _ = self.run_check(source, '--baseline', baseline)
        self.assertEqual(status, 1)
        self.assertEqual(self.saved()['baseline']['regressions'], [])
        self.assertIn('Result: 1 check reports an issue; no count is worse than in the baseline.', out)

    def test_a_library_that_lost_all_its_tracks_is_worse_than_its_baseline(self):
        source = library_folder(self.root / 'rekordbox')
        baseline = self.root / 'baseline.json'
        self.assertEqual(self.run_check(source, report=baseline)[0], 0)
        with closing(sqlite3.connect(source / 'master.db')) as db:
            db.execute("DELETE FROM djmdContent WHERE ID='b'")
            db.commit()
        # A smaller library is not judged: tracks are removed on purpose too.
        status, _, _ = self.run_check(source, '--baseline', baseline)
        self.assertEqual((status, self.saved()['source']['tracks']), (0, 1))
        self.assertEqual(self.saved()['baseline']['regressions'], [])

        with closing(sqlite3.connect(source / 'master.db')) as db:
            db.execute('DELETE FROM djmdContent')
            db.commit()
        status, out, err = self.run_check(source, '--baseline', baseline)
        self.assertEqual((status, err), (1, ''))
        report = self.saved()
        self.assertEqual((report['source']['tracks'], report['issues'], report['exit_status']), (0, 0, 1))
        self.assertEqual(
            report['baseline']['regressions'],
            [{'check': 'tracks', 'title': 'Tracks', 'baseline': 2, 'current': 0}],
        )
        self.assertIn('Baseline: Tracks fell from 2 to 0', out)
        self.assertIn('Result: no check reports an issue; 1 count is worse than in the baseline.', out)
        # Compared with a report of the empty library, nothing got worse.
        self.assertEqual(self.run_check(source, '--baseline', self.report)[0], 0)
        self.assertEqual(self.saved()['baseline']['regressions'], [])
        self.assertEqual(self.run_check(source)[0], 0)

    def test_a_baseline_that_records_another_source_stops_the_run(self):
        first = library_folder(self.root / 'Fixture first', untagged=3)
        second = library_folder(self.root / 'Fixture second')
        located = self.root / 'located.json'
        self.assertEqual(self.run_check(first, '--include-paths', report=located)[0], 0)
        shutil.rmtree(self.data)
        # The source of this run is known also when its path is not written into the new report.
        for options in ((), ('--include-paths',)):
            with self.subTest(options=options):
                status, out, err = self.run_check(second, '--baseline', located, *options)
                self.assertEqual((status, out), (2, ''))
                self.assertEqual(
                    err,
                    'health_check: The baseline was written for another source. '
                    'Give the baseline of this source, or create a new one without --baseline.\n',
                )
                self.assertFalse(self.report.exists())
                self.assertFalse(self.data.exists())
        # The same library is accepted, also when its database is named in place of its folder.
        for source in (first, first / 'master.db'):
            with self.subTest(source=source.name):
                self.assertEqual(self.run_check(source, '--baseline', located)[0], 0)
        by_database = self.root / 'by-database.json'
        self.assertEqual(self.run_check(first / 'master.db', '--include-paths', report=by_database)[0], 0)
        self.assertEqual(self.run_check(first, '--baseline', by_database)[0], 0)

        one = write_xml(self.root / 'one.xml', [xml_track('1')])
        other = write_xml(self.root / 'other.xml', [xml_track('1')])
        self.assertEqual(self.run_check(one, '--include-paths', report=located)[0], 0)
        self.assertEqual(self.run_check(other, '--baseline', located)[0], 2)
        self.assertEqual(self.run_check(one, '--baseline', located)[0], 0)
        # A report without a path says nothing about where its source was: it is compared as before.
        unlocated = self.root / 'unlocated.json'
        self.assertEqual(self.run_check(one, report=unlocated)[0], 0)
        self.assertEqual(self.run_check(other, '--baseline', unlocated, '--include-paths')[0], 0)

    def test_an_unusable_baseline_stops_the_run_before_anything_is_created(self):
        source = write_xml(self.root / 'collection.xml', [xml_track('1')])
        folder_report = self.root / 'folder.json'
        self.assertEqual(self.run_check(library_folder(self.root / 'rekordbox'), report=folder_report)[0], 0)
        usable = self.root / 'usable.json'
        self.assertEqual(self.run_check(source, report=usable)[0], 0)
        shutil.rmtree(self.data)
        not_json = self.root / 'not-json.json'
        not_json.write_text('not JSON', encoding='utf-8')
        other = self.root / 'other.json'
        other.write_text('{"checks": []}', encoding='utf-8')
        array = self.root / 'array.json'
        array.write_text('[]', encoding='utf-8')
        # Complete reports of this command for this source, except for one field each.
        changed = []
        for field, value in (('report', 'Another health check'), ('schema', 2), ('checks', {})):
            changed.append(self.root / (field + '.json'))
            changed[-1].write_text(json.dumps({**self.saved(usable), field: value}), encoding='utf-8')
        for baseline, reason in (
            (self.root / 'absent.json', 'was not found'),
            (Path('~no-such-account-fixture') / 'baseline.json', 'was not found'),
            (self.root, 'could not be read'),
            (not_json, 'could not be read'),
            (other, 'is not a health check report'),
            (array, 'is not a health check report'),
            *((path, 'is not a health check report') for path in changed),
            (folder_report, 'library folder'),
        ):
            with self.subTest(baseline=baseline.name):
                status, out, err = self.run_check(source, '--baseline', baseline)
                self.assertEqual((status, out), (2, ''))
                self.assertIn(reason, err)
                self.assertEqual(len(err.splitlines()), 1)
                self.assertFalse(self.report.exists())
                self.assertFalse(self.data.exists())
        # The unchanged report is accepted, so each refusal above is due to its one changed field.
        self.assertEqual(self.run_check(source, '--baseline', usable)[0], 0)
        shutil.rmtree(self.data)
        self.report.unlink()
        with patch.object(Path, 'read_text', side_effect=PermissionError(13, 'Permission denied', str(usable))):
            status, out, err = self.run_check(source, '--baseline', usable)
        self.assertEqual((status, out), (2, ''))
        self.assertEqual(err, 'health_check: The baseline report could not be read: Permission denied\n')
        self.assertFalse(self.report.exists() or self.data.exists())

    def test_the_default_report_and_summary_hold_no_titles_artists_or_paths(self):
        sources = (
            library_folder(self.root / 'Fixture rekordbox', untagged=1, repeated=True, broken=True),
            write_xml(self.root / 'Fixture collection.xml', [xml_track('1'), xml_track('2', Genre=None)]),
        )
        for source in sources:
            with self.subTest(source=source.name):
                status, out, err = self.run_check(source)
                self.assertIn(status, (0, 1))
                text = self.report.read_text(encoding='utf-8')
                for word in (*PRIVATE, str(self.root), self.root.name, 'opener', '.mp3', 'findings'):
                    self.assertNotIn(word, text)
                    self.assertNotIn(word, out + err)
                self.assertEqual(set(self.saved()['source']), {'kind', 'tracks'})

    def test_include_paths_adds_the_source_path_and_findings_with_titles_artists_and_paths(self):
        folder = library_folder(self.root / 'Fixture rekordbox', untagged=1, repeated=True)
        status, out, _ = self.run_check(folder, '--include-paths')
        self.assertEqual(status, 0)
        report = self.saved()
        self.assertEqual(report['source'], {'kind': 'library folder', 'tracks': 4, 'path': str(folder)})
        missing = [row for row in report['findings'] if row['check'] == 'metadata']
        self.assertEqual(len(missing), self.checks()['metadata'][1])
        self.assertEqual(
            {key: missing[0][key] for key in ('section', 'track_id', 'title', 'artist', 'path', 'fields')},
            {
                'section': 'missing',
                'track_id': 'u0',
                'title': 'Synthetic untagged 0',
                'artist': 'Fixture Artist',
                'path': 'C:/Fixture Music/untagged-0.mp3',
                'fields': ['genre'],
            },
        )
        repeated = [row for row in report['findings'] if row['check'] == 'duplicate_paths']
        self.assertEqual(len(repeated), self.checks()['duplicate_paths'][1])
        self.assertEqual(
            sorted((row['track_id'], row['title'], row['artist'], row['path']) for row in repeated[0]['tracks']),
            [
                ('a', 'Synthetic opener', 'Fixture Artist', 'C:/Fixture Music/opener.mp3'),
                ('c', 'Synthetic repeat', 'Fixture Artist', 'C:/Fixture Music/OPENER.mp3'),
            ],
        )
        self.assertEqual(len(report['findings']), len(missing) + len(repeated))
        # The printed summary stays a summary.
        for word in (*PRIVATE, str(self.root)):
            self.assertNotIn(word, out)

        xml = write_xml(self.root / 'collection.xml', [xml_track('1'), xml_track('2', Genre=None)])
        self.assertEqual(self.run_check(xml, '--include-paths')[0], 0)
        report = self.saved()
        self.assertEqual(report['source']['path'], str(xml))
        # A collection XML records each location as a file URL; it is reported as recorded.
        self.assertEqual(
            [(row['check'], row['title'], row['path']) for row in report['findings']],
            [('metadata', 'Synthetic title 2', 'file://localhost/C:/Fixture%20Music/2.mp3')],
        )

    def test_include_paths_reports_a_value_that_json_cannot_hold_as_text(self):
        source = library_folder(self.root / 'rekordbox')
        with closing(sqlite3.connect(source / 'master.db')) as db:
            db.execute("UPDATE djmdContent SET BPM=? WHERE ID='a'", (float('inf'),))
            db.commit()
        status, _, err = self.run_check(source, '--include-paths')
        self.assertEqual((status, err), (0, ''))
        unusual = [row for row in self.saved()['findings'] if row['section'] == 'implausible']
        self.assertEqual([(row['track_id'], row['field'], row['value']) for row in unusual], [('a', 'bpm', 'Infinity')])
        # The report is strict JSON: no NaN or Infinity token.
        json.loads(self.report.read_text(encoding='utf-8'), parse_constant=self.fail)

    def test_a_source_that_is_missing_unsupported_or_unreadable_exits_two_without_a_traceback(self):
        notes = self.root / 'notes.txt'
        notes.write_text('not a library', encoding='utf-8')
        empty = self.root / 'empty'
        empty.mkdir()
        legacy = self.root / 'legacy'
        legacy.mkdir()
        (legacy / 'datafile.edb').write_bytes(b'legacy')
        damaged = self.root / 'damaged'
        damaged.mkdir()
        (damaged / 'master.db').write_bytes(b'not a database' * 400)
        truncated = self.root / 'truncated.xml'
        truncated.write_text('<DJ_PLAYLISTS><COLLECTION>', encoding='utf-8')
        for source, reason in (
            (self.root / 'absent', 'was not found'),
            # A home folder prefix for an account that does not exist is not expanded.
            (Path('~no-such-account-fixture') / 'absent', 'was not found'),
            (notes / 'absent', 'was not found'),
            (notes, 'library folder'),
            (empty, 'No master.db'),
            (legacy, 'collection as XML'),
            (damaged, 'could not be read'),
            (truncated, 'Invalid XML'),
        ):
            with self.subTest(source=str(source.relative_to(self.root) if source.is_absolute() else source)):
                before = fingerprint(source) if source.exists() else None
                # In a process of its own, so that the lines the database library writes itself are counted.
                status, out, err = self.run_process(source, '--report', self.report, '--data-dir', self.data)
                self.assertEqual((status, out), (2, ''))
                self.assertIn(reason, err)
                self.assertTrue(err.startswith('health_check: '))
                self.assertEqual(len(err.splitlines()), 1)
                self.assertFalse(self.report.exists())
                if self.data.exists():
                    self.assert_nothing_kept()
                if before is not None:
                    self.assertEqual(fingerprint(source), before)

    def test_a_stored_text_value_that_is_not_utf8_is_not_repeated_on_standard_error(self):
        plain = library_folder(self.root / 'plain')
        encrypted = self.root / 'encrypted'
        encrypted.mkdir()
        with closing(mutable_copy(encrypted / 'master.db')) as db:
            db.executescript(
                '''CREATE TABLE djmdContent(ID TEXT,Title TEXT,FolderPath TEXT,rb_local_deleted INTEGER DEFAULT 0);
                INSERT INTO djmdContent VALUES('a','Synthetic opener','C:/Fixture Music/opener.mp3',0);'''
            )
            db.commit()
        for source, connect in ((plain, sqlite3.connect), (encrypted, mutable_copy)):
            with self.subTest(source=source.name):
                with closing(connect(source / 'master.db')) as db:
                    # A Latin-1 "é" stored as text: the database reader quotes the value it cannot decode.
                    db.execute("UPDATE djmdContent SET Title=CAST(? AS TEXT) WHERE ID='a'", (b'Synthetic caf\xe9',))
                    db.commit()
                before = fingerprint(source)
                status, out, err = self.run_process(source, '--report', self.report, '--data-dir', self.data)
                self.assertEqual((status, out), (2, ''))
                self.assertEqual(
                    err,
                    'health_check: The private database copy could not be read: '
                    'a stored text value is not valid UTF-8.\n',
                )
                self.assertFalse(self.report.exists())
                self.assert_nothing_kept()
                self.assertEqual(fingerprint(source), before)

    def test_a_database_the_reader_refuses_is_named_by_the_kind_of_error_only(self):
        source = library_folder(self.root / 'rekordbox')
        refusal = sqlite3.OperationalError("could not convert 'Synthetic opener' at C:/Fixture Music/opener.mp3")
        with patch('analyzer.inspect_database', side_effect=refusal):
            status, out, err = self.run_check(source)
        self.assertEqual((status, out), (2, ''))
        self.assertEqual(
            err,
            'health_check: The private database copy could not be read with the available database reader '
            '(OperationalError).\n',
        )
        self.assert_nothing_kept()

    def test_a_python_without_the_required_packages_exits_two_with_one_line(self):
        # Without site-packages, as a system Python without requirements.txt or a half-installed virtual environment.
        source = write_xml(self.root / 'collection.xml', [xml_track('1')], playlist=('1', '404'))
        status, out, err = self.run_process(
            source, '--report', self.report, '--data-dir', self.data, interpreter=('-E', '-S')
        )
        self.assertEqual((status, out), (2, ''))
        self.assertRegex(
            err,
            r'\Ahealth_check: The command could not start: the module [\w.]+ could not be imported\. '
            r'Install the packages in requirements\.txt for this Python\.\n\Z',
        )
        self.assertFalse(self.report.exists() or self.data.exists())

    def test_an_internal_error_while_the_command_starts_prints_a_traceback_and_exits_two(self):
        # A module of the checkout that fails as it is imported, as in a half-updated checkout.
        probe = '''
import sys


class Broken:
    def find_spec(self, name, path=None, target=None):
        if name == 'analyzer':
            raise RuntimeError('synthetic defect')


sys.meta_path.insert(0, Broken())
import health_check
sys.exit(health_check.main(sys.argv[1:]))
'''
        source = write_xml(self.root / 'collection.xml', [xml_track('1')])
        result = subprocess.run(
            [sys.executable, '-c', probe, source, '--report', self.report, '--data-dir', self.data],
            cwd=ROOT,
            env={**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'},
            capture_output=True,
            text=True,
        )
        self.assertEqual((result.returncode, result.stdout), (2, ''))
        self.assertIn('RuntimeError: synthetic defect', result.stderr)
        self.assertFalse(self.report.exists() or self.data.exists())

    def test_a_source_the_account_may_not_read_exits_two(self):
        source = library_folder(self.root / 'rekordbox')
        refusal = PermissionError(13, 'Permission denied', str(source / 'master.db'))
        with patch('health_check.analyze_folder', side_effect=refusal):
            status, out, err = self.run_check(source)
        self.assertEqual((status, out), (2, ''))
        self.assertEqual(err, 'health_check: The source could not be captured: Permission denied\n')
        self.assertFalse(self.report.exists())
        self.assert_nothing_kept()

    def closed_folder(self):
        """A folder with a library folder and a collection XML in it, for a test to close to the account."""
        closed = self.root / 'closed'
        closed.mkdir()
        library_folder(closed / 'rekordbox')
        write_xml(closed / 'collection.xml', [xml_track('1')])
        return closed

    def assert_a_closed_folder_is_explained(self, closed, *, creating_refused=False):
        """Each path the command looks at before it starts may lie in a folder the account may not enter."""
        folder = library_folder(self.root / 'rekordbox')
        xml = write_xml(self.root / 'collection.xml', [xml_track('1')])
        cases = [
            ('library folder', closed / 'rekordbox', self.report, self.data, 'The source could not be read'),
            ('master.db', closed / 'rekordbox' / 'master.db', self.report, self.data, 'The source could not be read'),
            ('collection XML', closed / 'collection.xml', self.report, self.data, 'The source could not be read'),
            ('report', xml, closed / 'health.json', self.data, 'The report location could not be used'),
            ('report of a folder', folder, closed / 'health.json', self.data, 'The report location could not be used'),
            ('data folder', folder, self.report, closed / 'data', 'The data folder could not be used'),
        ]
        extra = {}
        if creating_refused:
            # No path of an XML run is compared with the data folder: the refusal comes when it is created.
            cases.append(
                ('data folder of an XML', xml, self.report, closed / 'data', 'The data folder could not be used')
            )
            cases.append(('baseline', xml, self.report, self.data, 'The baseline report could not be read'))
            extra['baseline'] = ['--baseline', str(closed / 'baseline.json')]
        for name, source, report, data, reason in cases:
            with self.subTest(closed=name):
                options = ['--report', report, '--data-dir', data, *extra.get(name, [])]
                status, out, err = self.run_command(source, *options)
                self.assertEqual((status, out), (2, ''))
                self.assertEqual(err, 'health_check: ' + reason + ': Permission denied\n')
                self.assertFalse(self.report.exists())
                self.assertFalse(self.data.exists())

    def test_a_path_in_a_folder_the_account_may_not_enter_exits_two_with_one_line(self):
        closed = self.closed_folder()
        with refusing_stat(closed):
            self.assert_a_closed_folder_is_explained(closed)

    def test_a_path_in_a_folder_with_mode_000_exits_two_with_one_line(self):
        closed = self.closed_folder()
        closed.chmod(0)
        self.addCleanup(closed.chmod, 0o700)
        try:
            os.stat(closed / 'collection.xml')
        except PermissionError:
            pass
        else:
            self.skipTest('this account enters a folder with mode 000 (administrator, or a system without file modes)')
        self.assert_a_closed_folder_is_explained(closed, creating_refused=True)
        self.assertEqual(entries(self.root / 'rekordbox'), ['master.db'])

    def test_a_file_operation_refused_at_any_other_point_is_one_line(self):
        source = write_xml(self.root / 'collection.xml', [xml_track('1')])
        refusal = OSError(28, 'No space left on device', str(self.root / 'Fixture path'))
        with patch('health_check.integrity', side_effect=refusal):
            status, out, err = self.run_check(source)
        self.assertEqual((status, out), (2, ''))
        self.assertEqual(err, 'health_check: The check could not run: No space left on device\n')
        self.assertFalse(self.report.exists())
        self.assert_nothing_kept()

    def test_an_unexpected_error_exits_two_so_that_one_always_means_a_finding(self):
        source = write_xml(self.root / 'collection.xml', [xml_track('1')])
        with patch('health_check.integrity', side_effect=RuntimeError('synthetic defect')):
            status, out, err = self.run_check(source)
        self.assertEqual((status, out), (2, ''))
        self.assertIn('RuntimeError: synthetic defect', err)
        self.assertFalse(self.report.exists())
        self.assert_nothing_kept()

    def test_a_report_that_cannot_be_written_exits_two(self):
        source = write_xml(self.root / 'collection.xml', [xml_track('1')])
        occupied = self.root / 'occupied'
        occupied.write_text('a file where the report folder would be', encoding='utf-8')
        status, out, err = self.run_check(source, report=occupied / 'health.json')
        self.assertEqual((status, out), (2, ''))
        self.assertTrue(err.startswith('health_check: The report could not be written: '))
        self.assertEqual(len(err.splitlines()), 1)
        self.assertNotIn(str(self.root), err)
        self.assert_nothing_kept()

    def test_missing_arguments_exit_two(self):
        status, out, err = self.run_command()
        self.assertEqual((status, out), (2, ''))
        self.assertIn('usage:', err)

    def test_nothing_is_written_into_the_source(self):
        folder = library_folder(self.root / 'rekordbox')
        xml = write_xml(self.root / 'collection.xml', [xml_track('1')])
        before = fingerprint(folder), fingerprint(xml)
        inside = 'outside the library folder'
        for source, report, data, reason in (
            (folder, folder / 'health.json', self.data, inside),
            (folder / 'master.db', folder / 'reports' / 'health.json', self.data, inside),
            (folder, self.report, folder / 'data', inside),
            (xml, xml, self.data, 'replace the collection XML'),
            (xml, self.root, self.data, 'file name'),
        ):
            with self.subTest(report=report.name, data=data.name):
                status, out, err = self.run_command(source, '--report', report, '--data-dir', data)
                self.assertEqual((status, out), (2, ''))
                self.assertIn(reason, err)
                self.assertEqual((fingerprint(folder), fingerprint(xml)), before)
                self.assertEqual(entries(folder), ['master.db'])
                self.assertFalse(self.data.exists())
                self.assertFalse(self.report.exists())

    def test_a_report_named_through_a_link_in_the_library_folder_is_refused(self):
        folder = library_folder(self.root / 'rekordbox')
        outside = self.root / 'outside.json'
        outside.write_text('{"earlier": true}', encoding='utf-8')
        links = {'health.json': outside, 'dangling.json': self.root / 'absent.json'}
        for name, target in links.items():
            try:
                (folder / name).symlink_to(target)
            except OSError:
                self.skipTest('this account may not create symbolic links')
        # As read back: on Windows a link target reads back with a \\?\ prefix.
        made = {path.name: path.readlink() for path in folder.iterdir() if path.is_symlink()}
        self.assertEqual(set(made), set(links))
        for name in links:
            with self.subTest(report=name):
                status, out, err = self.run_command(folder, '--report', folder / name, '--data-dir', self.data)
                self.assertEqual((status, out), (2, ''))
                self.assertIn('outside the library folder', err)
                # The link in the library folder stays a link, and nothing else appears there.
                self.assertEqual({path.name: path.readlink() for path in folder.iterdir() if path.is_symlink()}, made)
                self.assertEqual(entries(folder), sorted(['master.db', *links]))
                self.assertEqual(outside.read_text(encoding='utf-8'), '{"earlier": true}')
                self.assertFalse(self.data.exists())

    @unittest.skipUnless(os.path.exists('/dev/full'), 'needs a device that refuses every write')
    def test_a_summary_that_cannot_be_printed_keeps_the_status_of_the_written_report(self):
        # A job log on a full disk. The report is written before the summary, so its status stands.
        source = write_xml(self.root / 'collection.xml', [xml_track('1')], playlist=('1', '404'))
        for unbuffered in ('', '1'):
            with self.subTest(PYTHONUNBUFFERED=unbuffered), open('/dev/full', 'w') as full:
                status, out, err = self.run_process(
                    source,
                    '--report',
                    self.report,
                    '--data-dir',
                    self.data,
                    stdout=full,
                    env={**os.environ, 'PYTHONDONTWRITEBYTECODE': '1', 'PYTHONUNBUFFERED': unbuffered},
                )
                self.assertEqual((status, self.saved()['exit_status']), (1, 1))
                self.assertEqual(
                    err,
                    'health_check: The summary could not be printed: No space left on device. The report was written.\n',
                )
                self.assert_nothing_kept()

    def test_a_private_copy_left_by_a_killed_run_is_removed_by_the_next_run(self):
        stale = self.data / '.temporary' / ('0' * 32)
        (stale / 'analyzers' / 'run' / 'snapshot').mkdir(parents=True)
        (stale / 'analyzers' / 'run' / 'snapshot' / 'master.db').write_bytes(b'left behind')
        (stale / 'owner.json').write_text(json.dumps({'owner': OWNER, 'id': stale.name}), encoding='utf-8')
        (stale / '.lock').write_bytes(b'0')
        source = write_xml(self.root / 'collection.xml', [xml_track('1')])
        self.assertEqual(self.run_check(source)[0], 0)
        self.assert_nothing_kept()

    def stopped_run(self, source, request, again=None, when='removing'):
        """Start a run, ask it to stop once its private copy exists and, with ``again``, once more at the mark ``when``:
        during the removal (``removing``) or after the command returned, while the process ends (``ending``).

        Returns the exit status, both outputs and the marks the run left.
        """
        marks = Path(tempfile.mkdtemp(dir=self.root, prefix='marks-'))

        def wait_for(mark):
            deadline = time.monotonic() + 30
            while not (marks / mark).exists():
                if process.poll() is not None:
                    self.fail('the run ended before "' + mark + '": ' + process.stderr.read())
                if time.monotonic() > deadline:
                    self.fail('the run did not reach "' + mark + '" in 30 seconds')
                time.sleep(0.01)

        process = subprocess.Popen(
            [sys.executable, '-c', STOPPABLE, marks, when if again else '', source]
            + ['--report', self.report, '--data-dir', self.data],
            cwd=ROOT,
            env={**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'},
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            wait_for('captured')
            self.assertEqual(len(list(self.data.rglob('snapshot/master.db'))), 1)
            process.send_signal(request)
            if again:
                wait_for(when)
                process.send_signal(again)
                (marks / 'sent').touch()
            out, err = process.communicate(timeout=30)
        finally:
            if process.poll() is None:
                process.kill()
                process.communicate()
        return process.returncode, out, err, sorted(mark.name for mark in marks.iterdir())

    @unittest.skipIf(os.name == 'nt', 'Windows ends a process without a request that the process could answer')
    def test_a_stop_request_removes_the_private_copy_and_exits_two_with_one_line(self):
        for name in ('SIGTERM', 'SIGHUP', 'SIGINT'):
            with self.subTest(request=name):
                source = library_folder(self.root / name)
                before = fingerprint(source)
                status, out, err, marks = self.stopped_run(source, getattr(signal, name))
                self.assertEqual((status, out), (2, ''))
                self.assertEqual(err, 'health_check: The check was stopped before it finished.\n')
                self.assertEqual(marks, ['captured', 'removing'])
                self.assert_nothing_kept()
                self.assertFalse(self.report.exists())
                self.assertEqual(fingerprint(source), before)

    @unittest.skipIf(os.name == 'nt', 'Windows ends a process without a request that the process could answer')
    def test_a_repeated_stop_request_does_not_interrupt_the_removal(self):
        # GNU timeout, for one, sends its request to the process and to the process group.
        source = library_folder(self.root / 'rekordbox')
        status, out, err, marks = self.stopped_run(source, signal.SIGTERM, again=signal.SIGTERM)
        self.assertEqual(marks, ['captured', 'removing', 'sent'])
        self.assertEqual((status, out), (2, ''))
        self.assertEqual(err, 'health_check: The check was stopped before it finished.\n')
        self.assert_nothing_kept()

    @unittest.skipIf(os.name == 'nt', 'Windows ends a process without a request that the process could answer')
    def test_a_stop_request_repeated_while_the_process_ends_does_not_change_its_status(self):
        # After a large library the interpreter takes a moment to end: Ctrl+C pressed twice, or a supervisor's repeat.
        for name in ('SIGTERM', 'SIGHUP', 'SIGINT'):
            with self.subTest(request=name):
                source = library_folder(self.root / name)
                number = getattr(signal, name)
                status, out, err, marks = self.stopped_run(source, number, again=number, when='ending')
                self.assertEqual(marks, ['captured', 'ending', 'removing', 'sent'])
                self.assertEqual((status, out), (2, ''))
                self.assertEqual(err, 'health_check: The check was stopped before it finished.\n')
                self.assert_nothing_kept()

    def test_stop_requests_are_answered_during_a_run_only_and_an_ignored_request_stays_ignored(self):
        source = write_xml(self.root / 'collection.xml', [xml_track('1')])
        # The process as a scheduler starts a job, whatever started this test run. nohup starts a job
        # with the hang-up request ignored; where that request does not exist, another one stands in.
        before = {signal.SIGINT: signal.default_int_handler, signal.SIGTERM: signal.SIG_DFL}
        before[getattr(signal, 'SIGHUP', signal.SIGTERM)] = signal.SIG_IGN
        for number, handler in before.items():
            self.addCleanup(signal.signal, number, signal.signal(number, handler))
        during = {}
        capture = health_check.analyze_folder

        def noting(*arguments, **options):
            during.update((number, signal.getsignal(number)) for number in before)
            return capture(*arguments, **options)

        with patch('health_check.analyze_folder', noting):
            self.assertEqual(self.run_check(source)[0], 0)
        self.assertEqual({number: signal.getsignal(number) for number in before}, before)
        for number, earlier in before.items():
            with self.subTest(request=number.name):
                if earlier is signal.SIG_IGN:
                    self.assertIs(during[number], signal.SIG_IGN)
                else:
                    self.assertTrue(callable(during[number]))
                    self.assertIsNot(during[number], earlier)
        # A run that could not start leaves the process as it found it, too.
        self.assertEqual(self.run_check(self.root / 'absent')[0], 2)
        self.assertEqual({number: signal.getsignal(number) for number in before}, before)

    def test_the_command_runs_outside_the_main_thread_where_no_stop_request_can_be_answered(self):
        source = write_xml(self.root / 'collection.xml', [xml_track('1')])
        results = []
        thread = threading.Thread(target=lambda: results.append(self.run_check(source)))
        thread.start()
        thread.join()
        status, out, err = results[0]
        self.assertEqual((status, err), (0, ''))
        self.assertIn('Result: no check reports an issue.', out)

    def test_a_working_copy_that_cannot_be_removed_is_reported_and_the_result_stands(self):
        source = write_xml(self.root / 'collection.xml', [xml_track('1')])
        remove = TemporaryWorkspace.cleanup

        def fail_after_removing(workspace):
            remove(workspace)
            raise OSError('synthetic lock')

        with patch.object(health_check.TemporaryWorkspace, 'cleanup', fail_after_removing):
            status, out, err = self.run_check(source)
        self.assertEqual(status, 0)
        self.assertIn('Result: no check reports an issue.', out)
        self.assertIn('private working copy could not be removed', err)
        self.assertEqual(self.saved()['exit_status'], 0)

    def test_the_data_folder_defaults_to_the_application_data_folder(self):
        chosen = self.root / 'workspace'
        source = write_xml(self.root / 'collection.xml', [xml_track('1')])
        with patch.dict(os.environ, {'LIBRARY_WORKBENCH_DATA_DIR': str(chosen)}):
            self.assertEqual(health_check.data_directory(None), chosen)
            self.assertEqual(health_check.data_directory(str(self.data)), self.data)
            self.assertEqual(self.run_command(source, '--report', self.report)[0], 0)
        self.assertEqual(entries(chosen), ['.temporary'])
        self.assertFalse(self.data.exists())
        environment = {key: value for key, value in os.environ.items() if key != 'LIBRARY_WORKBENCH_DATA_DIR'}
        with patch.dict(os.environ, environment, clear=True):
            self.assertEqual(health_check.data_directory(None), default_data_directory(ROOT).resolve())

    def test_the_command_runs_as_a_script_with_relative_paths_and_never_imports_the_web_application(self):
        write_xml(self.root / 'collection.xml', [xml_track('1')], playlist=('1', '404'))
        library_folder(self.root / 'rekordbox')
        unused = self.root / 'unused-default'
        environment = {**os.environ, 'PYTHONDONTWRITEBYTECODE': '1', 'LIBRARY_WORKBENCH_DATA_DIR': str(unused)}
        result = subprocess.run(
            [
                sys.executable,
                ROOT / 'health_check.py',
                'collection.xml',
                '--report',
                'health.json',
                '--data-dir',
                'data',
            ],
            cwd=self.root,
            env=environment,
            capture_output=True,
            text=True,
        )
        self.assertEqual((result.returncode, result.stderr), (1, ''))
        self.assertIn('Broken record references: issue (1)', result.stdout)
        self.assertEqual(self.saved(self.root / 'health.json')['exit_status'], 1)
        self.assertEqual(entries(self.root / 'data'), ['.temporary'])

        # A whole run on a library folder: status 3 would mean that the web application was imported.
        probe = (
            'import sys, health_check; status = health_check.main(sys.argv[1:]); '
            'sys.exit(3 if "app" in sys.modules else status)'
        )
        result = subprocess.run(
            [sys.executable, '-c', probe, self.root / 'rekordbox', '--report', self.report, '--data-dir', self.data],
            cwd=ROOT,
            env=environment,
            capture_output=True,
            text=True,
        )
        self.assertEqual((result.returncode, result.stderr), (0, ''))
        self.assertEqual(self.saved()['source'], {'kind': 'library folder', 'tracks': 2})
        # Neither run used or created the default data folder, which importing the application would do.
        self.assertFalse(unused.exists())


if __name__ == '__main__':
    unittest.main()

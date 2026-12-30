"""Entries used by Sampler slots are held, and Sampler captures are never duplicates (#267)."""

from collections import defaultdict
from contextlib import closing
from pathlib import Path
import sqlite3
import struct
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zipfile

from engine import Catalog, analyze
from research_capture import capture_private_database
from test_asset_formats import anlz_file, pqtz_section, section
from test_native_grid import media


def waveform(heights, tag='PWAV'):
    """A preview section: 400 columns whose lower five bits are the height."""
    return section(tag, struct.pack('>II', len(heights), 0x10000), bytes(heights))


def analysis(heights, grid=(), path=None):
    # PWV2 is the 100-column variant; the exact fingerprint hashes both previews.
    sections = [media(path)] if path else []
    sections.extend([waveform(heights), waveform(heights[::4], 'PWV2')])
    if grid:
        sections.append(pqtz_section(grid))
    return anlz_file(*sections)


def default_heights(seed=0):
    return [(n * 7 + seed) % 31 + 1 for n in range(400)]


def build_backup(root, tracks, sampler=()):
    """A synthetic Backup Library ZIP and XML pair; an ordinary SQLite file stands in for SQLCipher.

    ``tracks`` holds dicts with id, title, artist, size, length and optional file_type, bpm, heights,
    grid, ext (EXT bytes) and path.
    ``sampler`` lists ContentIDs used by Sampler slots.
    """
    root = Path(root)
    master = root / 'master.db'
    with closing(sqlite3.connect(master)) as db:
        db.executescript('''
          CREATE TABLE djmdArtist(ID TEXT PRIMARY KEY,Name TEXT);
          CREATE TABLE djmdContent(ID TEXT,Title TEXT,ArtistID TEXT,FileSize INTEGER,Length INTEGER,
            Rating INTEGER,Commnt TEXT,DeviceID TEXT,ServiceID INTEGER,FolderPath TEXT,OrgFolderPath TEXT,
            AnalysisDataPath TEXT,ImagePath TEXT,DJPlayCount INTEGER,FileType INTEGER,BPM INTEGER,rb_local_deleted INTEGER);
          CREATE TABLE djmdCue(ID TEXT,ContentID TEXT,rb_local_deleted INTEGER);
          CREATE TABLE contentCue(ContentID TEXT,Cues TEXT,rb_local_deleted INTEGER);
          CREATE TABLE djmdSongSampler(ID TEXT,SamplerID TEXT,ContentID TEXT,TrackNo INTEGER,rb_local_deleted INTEGER);
        ''')
        for t in tracks:
            artist = 'artist-' + t['artist']
            db.execute('INSERT OR IGNORE INTO djmdArtist VALUES (?,?)', (artist, t['artist']))
            anlz = '/PIONEER/USBANLZ/P001/' + t['id'] + '/ANLZ0000.DAT' if t.get('heights', True) is not None else ''
            db.execute(
                'INSERT INTO djmdContent VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                (
                    t['id'],
                    t['title'],
                    artist,
                    t['size'],
                    t['length'],
                    0,
                    '',
                    t.get('device'),
                    0,
                    t.get('path', 'D:/Music/' + t['id'] + '.wav'),
                    None,
                    anlz,
                    '',
                    0,
                    t.get('file_type', 11),
                    t.get('bpm', 12800),
                    0,
                ),
            )
        for n, identity in enumerate(sampler):
            db.execute('INSERT INTO djmdSongSampler VALUES (?,?,?,?,0)', ('slot-' + str(n), 'bank', identity, n + 1))
        # A removed slot does not hold its entry.
        db.execute("INSERT INTO djmdSongSampler VALUES ('old-slot','bank','retired-slot-target',9,1)")
        db.commit()
    backup, xml = root / 'library.zip', root / 'library.xml'
    with zipfile.ZipFile(backup, 'w') as archive:
        archive.write(master, 'master.db')
        archive.writestr('contents.xml', '<ROOT/>')
        for t in tracks:
            heights = t.get('heights', default_heights())
            if heights is not None:
                path = t.get('path', 'D:/Music/' + t['id'] + '.wav')
                archive.writestr(
                    'PIONEER/USBANLZ/P001/' + t['id'] + '/ANLZ0000.DAT', analysis(heights, t.get('grid'), path)
                )
                if t.get('ext'):
                    archive.writestr('PIONEER/USBANLZ/P001/' + t['id'] + '/ANLZ0000.EXT', t['ext'])
    xml.write_text(
        '<DJ_PLAYLISTS><PRODUCT Version="7.3.0"/><COLLECTION Entries="'
        + str(len(tracks))
        + '">'
        + ''.join(
            '<TRACK TrackID="'
            + t['id']
            + '" Size="'
            + str(t['size'])
            + '" Location="file://localhost/D:/Music/'
            + t['id']
            + '.wav"/>'
            for t in tracks
            if t.get('in_xml', True)
        )
        + '</COLLECTION></DJ_PLAYLISTS>',
        encoding='utf-8',
    )
    return backup, xml


def run_import(case, backup, xml, output):
    for p in (
        patch('engine.open_master', side_effect=lambda path: sqlite3.connect(path)),
        patch.dict('sys.modules', {'sqlcipher3': SimpleNamespace(Row=sqlite3.Row)}),
    ):
        p.start()
        case.addCleanup(p.stop)
    return Catalog(analyze(backup, xml, output, lambda *_: None)['source'], {})


class SamplerWorkspaceTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def catalog(self, tracks, sampler=()):
        backup, xml = build_backup(self.root, tracks, sampler)
        return run_import(self, backup, xml, self.root / 'saved')

    def test_sampler_captures_are_never_paired_even_with_identical_analysis(self):
        song = {'title': 'Invented', 'artist': 'Fixture', 'size': 5000, 'length': 200}
        capture = {'title': 'Invented_drum_capture', 'artist': 'Fixture', 'size': 60, 'length': 1, 'file_type': 64}
        catalog = self.catalog(
            [{**song, 'id': 's1'}, {**song, 'id': 's2'}, {**capture, 'id': 'c1'}, {**capture, 'id': 'c2'}]
        )
        self.assertEqual(sorted(catalog.pairs), ['s1~s2'])
        self.assertEqual((catalog.tracks['c1']['file_type'], catalog.tracks['s1']['file_type']), (64, 11))

    def test_sampler_slots_are_counted_per_track(self):
        song = {'title': 'Noise', 'artist': 'Fixture', 'size': 4000, 'length': 7}
        catalog = self.catalog([{**song, 'id': 'used'}, {**song, 'id': 'spare'}], sampler=('used', 'used'))
        self.assertEqual((catalog.tracks['used']['sampler_slots'], catalog.tracks['spare']['sampler_slots']), (2, 0))

    def test_the_track_a_sampler_slot_uses_is_kept_and_never_retired(self):
        song = {'title': 'Noise', 'artist': 'Fixture', 'size': 4000, 'length': 7}
        catalog = self.catalog([{**song, 'id': 'a-spare'}, {**song, 'id': 'b-used'}], sampler=('b-used',))
        pair = catalog.pairs['a-spare~b-used']
        self.assertEqual(catalog.preferred(pair), ('b-used', 'Used by a Sampler slot'))
        described = catalog.descriptions['a-spare~b-used']
        self.assertTrue(described['evidence']['sampler_slot'])
        self.assertEqual((described['keeper'], described['conflicts']), ('b-used', []))
        retired = catalog.merge(pair, 'a-spare')
        self.assertEqual([c['type'] for c in retired['conflicts']], ['sampler_slot'])
        self.assertEqual(retired['conflicts'][0]['track'], 'b-used')
        # Neither policy option can resolve a Sampler hold.
        self.assertTrue(catalog.merge(pair, 'a-spare', prefer_auto=True, prefer_rating=True)['conflicts'])

    def test_two_tracks_used_by_sampler_slots_stay_separate(self):
        song = {'title': 'Noise', 'artist': 'Fixture', 'size': 4000, 'length': 7}
        catalog = self.catalog([{**song, 'id': 'a'}, {**song, 'id': 'b'}], sampler=('a', 'b'))
        described = catalog.descriptions['a~b']
        self.assertEqual(described['category'], 'review')
        self.assertEqual([c['type'] for c in described['conflicts']], ['sampler_slot'])

    def test_staging_names_the_sampler_hold(self):
        import app

        song = {'title': 'Noise', 'artist': 'Fixture', 'size': 4000, 'length': 7}
        catalog = self.catalog([{**song, 'id': 'a-spare'}, {**song, 'id': 'b-used'}], sampler=('b-used',))
        session = {'catalog': catalog, 'decisions': {}, 'held_pairs': {}}
        with self.assertRaisesRegex(ValueError, 'A Sampler slot uses track b-used'):
            app.stage(session, 'a-spare~b-used', {'action': 'merge', 'keeper': 'a-spare'})
        app.stage(session, 'a-spare~b-used', {'action': 'merge', 'keeper': 'b-used'})
        self.assertEqual(session['decisions']['a-spare~b-used']['keeper'], 'b-used')

    def test_catalogs_saved_before_sampler_columns_still_open(self):
        c = Catalog.__new__(Catalog)
        c.policy = 'newest'
        c.source_cue_conflicts = defaultdict(list)
        c.cues = {'a': [], 'b': []}
        c.waveform = {}
        c.tracks = {
            i: {'rating': 0, 'october_xml': 1, 'date_added': None, 'last_played': None, 'play_count': 0} for i in 'ab'
        }
        self.assertEqual(c.merge({'a': 'a', 'b': 'b'}, 'a')['conflicts'], [])


class SamplerCleanupTests(unittest.TestCase):
    def test_collection_cleanup_names_sampler_links(self):
        db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        db.executescript('''CREATE TABLE djmdContent(ID,Title,FolderPath,OrgFolderPath,FileSize,ServiceID,DJPlayCount,Commnt,Rating,Analysed,AnalysisDataPath);
        INSERT INTO djmdContent VALUES('a','Noise','C:/Users/DJ/Music/rekordbox/Sampler/noise.wav','',1024,0,0,'',0,0,NULL),
          ('b','Tune','C:/Users/DJ/Music/b/Tune.wav','',1024,0,0,'',0,0,NULL);
        CREATE TABLE djmdCue(ID,ContentID,Kind,InMsec,Comment);
        CREATE TABLE djmdPlaylist(ID,Name); CREATE TABLE djmdSongPlaylist(PlaylistID,ContentID);
        CREATE TABLE djmdHistory(ID,DateCreated); CREATE TABLE djmdSongHistory(HistoryID,ContentID);
        CREATE TABLE contentFile(ContentID,Path); CREATE TABLE contentCue(ContentID,Cues);
        CREATE TABLE djmdSampler(ID,Name,ParentID,rb_local_deleted);
        CREATE TABLE djmdSongSampler(ID,SamplerID,ContentID,TrackNo,rb_local_deleted);
        INSERT INTO djmdSampler VALUES('bank','DRUM PACK1','root',0);
        INSERT INTO djmdSongSampler VALUES('slot','bank','a',1,0),('gone','bank','b',2,1);''')
        snapshot = capture_private_database(db, 'capture:synthetic')
        self.assertTrue(snapshot['cleanup_coverage']['complete'])
        self.assertEqual({t['id']: t.get('cleanup_links', []) for t in snapshot['tracks']}, {'a': ['sampler'], 'b': []})


class SamplerExportTests(unittest.TestCase):
    decisions = {'a~b': {'action': 'merge', 'keeper': 'a'}}

    def setUp(self):
        import test_export_verification as fixtures

        self.fixture = fixtures.IndependentExportTests()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()

    def add_slot(self, content, deleted=0):
        from native_export import mutable_copy, rewrite_archive

        fixture = self.fixture
        with closing(mutable_copy(fixture.master)) as db:
            db.execute(
                'CREATE TABLE IF NOT EXISTS djmdSongSampler(ID TEXT,SamplerID TEXT,ContentID TEXT,TrackNo INTEGER,'
                'rb_local_deleted INTEGER,rb_local_usn INTEGER,updated_at TEXT)'
            )
            db.execute("INSERT INTO djmdSongSampler VALUES ('slot','bank',?,1,?,0,'old')", (content, deleted))
            db.commit()
        updated = fixture.root / 'with-sampler.zip'
        rewrite_archive(fixture.backup, updated, {'master.db': fixture.master}, lambda *_: None)
        updated.replace(fixture.backup)

    def test_a_merge_that_would_retire_a_sampler_entry_is_held(self):
        self.add_slot('b')
        with self.assertRaisesRegex(ValueError, 'A Sampler slot uses track b'):
            self.fixture.prepare('zip', self.decisions)
        self.assertEqual(list((self.fixture.root / 'exports').iterdir()), [])

    def test_a_slot_on_the_keeper_or_a_removed_slot_does_not_hold_the_export(self):
        self.add_slot('a')
        self.add_slot('b', deleted=1)
        result = self.fixture.prepare('zip', self.decisions)
        self.assertEqual(result['validation']['independent_verification']['status'], 'passed')


if __name__ == '__main__':
    unittest.main()

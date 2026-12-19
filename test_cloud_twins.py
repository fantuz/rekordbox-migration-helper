"""Cloud twins: a cloud entry uploaded from a file that a local entry still uses (#263)."""

from contextlib import closing
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
import zipfile

import cloud_twins


def row(identity, path, *, org=None, rating=0, bpm=12000, key='1', created='2024-01-01 10:00:00'):
    return {
        'ID': identity,
        'FolderPath': path,
        'OrgFolderPath': org,
        'Rating': rating,
        'BPM': bpm,
        'KeyID': key,
        'created_at': created,
    }


class CloudTwinTests(unittest.TestCase):
    def test_twins_are_paired_by_original_path_and_compared(self):
        rows = [
            row('local-a', 'C:/Users/maf/Music/A.mp3', rating=5, created='2024-03-01 10:00:00'),
            row(
                'cloud-a',
                '/contents_1/x/a.mp3',
                org='c:\\users\\maf\\music\\a.mp3',
                rating=3,
                created='2024-01-01 10:00:00',
            ),
            row('local-b', 'C:/Users/maf/Music/B.mp3', created='2023-01-01 10:00:00'),
            row(
                'cloud-b',
                '/contents_1/x/b.mp3',
                org='C:/Users/maf/Music/B.mp3',
                bpm=12400,
                key='2',
                created='2024-01-01 10:00:00',
            ),
            row('cloud-c', '/contents_1/x/c.mp3', org='C:/Users/maf/Music/gone.mp3'),
            row('local-d', 'C:/Users/maf/Music/D.mp3'),
        ]
        report = cloud_twins.summary(rows)
        self.assertEqual(report['pairs'], 2)
        self.assertEqual((report['cloud_older'], report['local_older']), (1, 1))
        self.assertEqual(report['differ'], {'rating': 1, 'bpm': 1, 'key': 1})
        self.assertEqual(
            report['examples'][0],
            {
                'cloud_id': 'cloud-a',
                'local_id': 'local-a',
                'path': 'C:/Users/maf/Music/A.mp3',
                'older': 'cloud',
                'differ': ['rating'],
            },
        )

    def test_analyzer_reports_twins_of_active_entries(self):
        import history_fixture
        from analyzer import analyze_folder

        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / 'rekordbox'
            history_fixture.thirteenth_december(source)
            # closing(): on Windows an open connection keeps the file locked until the folder is removed.
            with closing(sqlite3.connect(source / 'master.db')) as db, db:
                db.execute(
                    "INSERT INTO djmdContent(ID,Title,ServiceID,FolderPath,OrgFolderPath,rb_local_deleted,created_at,updated_at)"
                    " VALUES ('cloud-twin','Edited Here',2,'/contents_4099261264/h/edited.mp3','C:/Users/here/Music/edited.mp3',0,"
                    "'2023-01-01 10:00:00.000 +00:00','2023-01-01 10:00:00.000 +00:00')"
                )
            report = analyze_folder(str(source), root / 'out', lambda *_: None, snapshot_root=root / 'tmp')
        database = report['database']
        self.assertEqual(database['cloud_twins']['pairs'], 1)
        self.assertEqual(database['cloud_twins']['examples'][0]['local_id'], 'local')
        self.assertEqual(database['cloud_twins']['cloud_older'], 1)
        self.assertTrue(any('cloud twin' in note for note in database['notes']))


SONG = 'C:/Users/dj/Music/Song.mp3'


def manual_cue(track, kind=1, start=32000, label='Drop'):
    return {'ID': track + str(kind), 'ContentID': track, 'Kind': kind, 'InMsec': start, 'OutMsec': -1, 'Comment': label}


def entry(identity, current, original, created, **extra):
    return {
        'track_id': identity,
        'title': 'Song',
        'artist': 'Fixture',
        'rating': 0,
        'play_count': 0,
        'october_xml': 0,
        'date_added': '2024-06-01',
        'last_played': None,
        'current_path': current,
        'original_path': original,
        'xml_location': None,
        'preview_sha256': None,
        'grid_sha256': None,
        'created_at': created,
        **extra,
    }


def twin_catalog(cloud_created, local_created, local_cues=(), cloud_cues=(), grids=(None, None), relation=None):
    """A local entry and the cloud entry uploaded from its file, built in memory."""
    from collections import defaultdict

    from engine import Catalog

    catalog = Catalog.__new__(Catalog)
    catalog.policy = 'newest'
    catalog.source_cue_conflicts = defaultdict(list)
    catalog.tracks = {
        'cloud': entry('cloud', '/contents_12/fixture/song.mp3', SONG, cloud_created, grid_sha256=grids[0]),
        'local': entry(
            'local',
            SONG,
            SONG,
            local_created,
            october_xml=1,
            grid_sha256=grids[1],
            xml_location='file://localhost/C:/Users/dj/Music/Song.mp3',
        ),
    }
    catalog.cues = defaultdict(list, {'cloud': list(cloud_cues), 'local': list(local_cues)})
    catalog.pairs = {}
    catalog.grid_relations = {'cloud~local': relation} if relation else {}
    catalog.add_pair('cloud', 'local', 1)
    return catalog, catalog.pairs['cloud~local']


class TwinKeeperTests(unittest.TestCase):
    """#263: keep the cloud entry when it was created first; say which entry an XML import reaches."""

    def test_the_cloud_twin_created_first_is_the_suggested_keeper(self):
        catalog, pair = twin_catalog('2023-01-01 10:00:00', '2024-01-01 10:00:00', local_cues=[manual_cue('local')])
        keeper, reason = catalog.preferred(pair)
        self.assertEqual(keeper, 'cloud')
        self.assertEqual(reason, 'Cloud entry created first, which every computer sees and an XML import reaches')
        merged = catalog.merge(pair)
        self.assertEqual([change['type'] for change in merged['changes']], ['cue_added'])
        self.assertEqual(merged['warnings'], [])
        self.assertEqual(catalog.describe(pair)['xml_import_target'], 'cloud')

    def test_a_local_twin_created_first_keeps_the_usual_rules_and_warns_for_the_cloud_keeper(self):
        catalog, pair = twin_catalog('2024-01-01 10:00:00', '2023-01-01 10:00:00', local_cues=[manual_cue('local')])
        self.assertEqual(catalog.preferred(pair), ('local', 'Contains cues without automatic labels'))
        self.assertEqual(catalog.describe(pair)['xml_import_target'], 'local')
        # Keeping the cloud entry: an XML import of the shared path reaches the local entry, created first.
        self.assertEqual(
            catalog.merge(pair, 'cloud')['warnings'], [{'type': 'xml_import_reaches_donor', 'track': 'local'}]
        )
        self.assertEqual(catalog.merge(pair, 'local')['warnings'], [])

    def test_unknown_creation_times_and_separate_paths_name_no_import_target(self):
        catalog, pair = twin_catalog(None, '2023-01-01 10:00:00')
        self.assertIsNone(catalog.describe(pair)['xml_import_target'])
        self.assertNotEqual(
            catalog.preferred(pair)[1], 'Cloud entry created first, which every computer sees and an XML import reaches'
        )
        catalog, pair = twin_catalog('2023-01-01 10:00:00', '2024-01-01 10:00:00')
        for track in catalog.tracks.values():
            track['original_path'] = None
        catalog.tracks['local']['current_path'] = 'D:/Elsewhere/Song.mp3'
        catalog.tracks['local']['xml_location'] = 'file://localhost/D:/Elsewhere/Song.mp3'
        self.assertIsNone(catalog.describe(pair)['xml_import_target'])
        self.assertEqual(catalog.merge(pair, 'local')['warnings'], [])

    def test_two_local_entries_on_one_path_name_the_one_created_first(self):
        catalog, pair = twin_catalog('2024-01-01 10:00:00', '2023-01-01 10:00:00')
        catalog.tracks['cloud'].update(current_path='c:\\users\\dj\\music\\song.mp3', original_path=None)
        self.assertEqual(catalog.describe(pair)['xml_import_target'], 'local')
        self.assertEqual(
            catalog.merge(pair, 'cloud')['warnings'], [{'type': 'xml_import_reaches_donor', 'track': 'local'}]
        )


class CuesOnAnotherGridTests(unittest.TestCase):
    """#255, #263: a cue copied by time keeps its time, not its place on the donor's grid."""

    GRIDS = ('pqtz-timing-v1:cloud', 'pqtz-timing-v1:local')
    OFFSET = {'kind': 'offset', 'ms': 231, 'percent': 50}

    def catalog(self, grids=GRIDS, relation=OFFSET, local_cues=None):
        cues = (
            [manual_cue('local'), manual_cue('local', kind=0, start=1000, label='Start')]
            if local_cues is None
            else local_cues
        )
        return twin_catalog(
            '2023-01-01 10:00:00', '2024-01-01 10:00:00', local_cues=cues, grids=grids, relation=relation
        )

    def test_carried_cues_on_a_differing_grid_are_counted_next_to_the_merge(self):
        catalog, pair = self.catalog()
        merged = catalog.merge(pair, 'cloud')
        self.assertEqual(merged['warnings'], [{'type': 'cues_on_other_grid', 'cues': 2, 'relation': self.OFFSET}])
        self.assertEqual(merged['conflicts'], [])
        described = catalog.describe(pair)
        self.assertEqual(described['cues_on_other_grid'], {'cloud': 2})
        self.assertEqual(described['category'], 'ready')

    def test_grids_that_differ_without_a_described_relation_still_warn(self):
        catalog, pair = self.catalog(relation=None)
        self.assertEqual(
            catalog.merge(pair, 'cloud')['warnings'], [{'type': 'cues_on_other_grid', 'cues': 2, 'relation': None}]
        )

    def test_agreeing_close_or_unknown_grids_and_no_carried_cue_do_not_warn(self):
        for grids, relation, cues in (
            (('pqtz-timing-v1:same', 'pqtz-timing-v1:same'), None, None),
            (self.GRIDS, {'kind': 'close'}, None),
            ((None, 'pqtz-timing-v1:local'), None, None),
            (self.GRIDS, self.OFFSET, []),
        ):
            with self.subTest(grids=grids, relation=relation):
                catalog, pair = self.catalog(grids, relation, cues)
                self.assertEqual(catalog.merge(pair, 'cloud')['warnings'], [])
                self.assertEqual(catalog.describe(pair)['cues_on_other_grid'], {})


class CreationTimeTests(unittest.TestCase):
    def test_usage_enrichment_records_each_entrys_creation_time(self):
        from engine import enrich_usage
        from native_export import mutable_copy
        from test_grid_nudge_fixture import create_grid_fixture

        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            fixture = create_grid_fixture(root / 'inputs')
            # The fixture's master.db is encrypted like rekordbox's; the real reader opens it.
            with closing(mutable_copy(fixture['master'])) as db, db:
                db.execute("UPDATE djmdContent SET created_at='2023-05-01 10:00:00.000 +00:00', StockDate='2024-01-02'")
            backup = root / 'backup.zip'
            with zipfile.ZipFile(backup, 'w') as archive:
                archive.write(fixture['master'], 'master.db')
            catalog = SimpleNamespace(
                tracks={'701': {'analysis_path': fixture['analysis_path']}},
                metadata={'xml_playlist_ids': []},
                source=root / 'catalog.sqlite3',
                refresh_counts=lambda: None,
            )
            (root / 'work').mkdir()
            enrich_usage(catalog, backup, root / 'work', lambda *_: None)
        self.assertEqual(catalog.tracks['701']['created_at'], '2023-05-01 10:00:00.000 +00:00')
        self.assertEqual(catalog.tracks['701']['date_added'], '2024-01-02')


if __name__ == '__main__':
    unittest.main()

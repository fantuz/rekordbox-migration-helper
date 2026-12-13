"""Cloud twins: a cloud entry uploaded from a file that a local entry still uses (#263)."""

from contextlib import closing
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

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


if __name__ == '__main__':
    unittest.main()

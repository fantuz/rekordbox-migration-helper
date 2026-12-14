"""#256: relocation checks and one disk seen under several drive letters."""

from types import SimpleNamespace
import unittest

from audio_paths import drive_aliases
from export_references import relocation_conflict


def catalog(tracks, owners=None):
    owners = owners or {}
    return SimpleNamespace(tracks=tracks, owner=lambda identity: owners.get(identity))


class RelocationConflictTests(unittest.TestCase):
    def setUp(self):
        self.tracks = {
            'missing': {'title': 'Lost', 'current_path': 'X:/Old/Lost.mp3'},
            'kept': {
                'title': 'Kept copy',
                'current_path': 'C:/Music/Found.mp3',
                'xml_location': 'file://localhost/C:/Music/Found.mp3',
            },
        }

    def test_a_target_that_is_already_another_entry_is_refused_as_a_duplicate(self):
        found = relocation_conflict(catalog(self.tracks), 'missing', 'file://localhost/C:/music/found.mp3')
        self.assertEqual(
            found.key,
            'That file is already the library entry “{title}”. Two entries would use one file: review them as duplicates instead of relocating.',
        )
        self.assertEqual(found.params, {'title': 'Kept copy'})

    def test_a_free_target_is_accepted(self):
        self.assertIsNone(relocation_conflict(catalog(self.tracks), 'missing', 'file://localhost/C:/Music/Other.mp3'))
        # Relocating an entry onto its own recorded file is not a conflict.
        self.assertIsNone(relocation_conflict(catalog(self.tracks), 'kept', 'file://localhost/C:/Music/Found.mp3'))

    def test_another_computers_entry_is_held_from_relocation(self):
        found = relocation_conflict(
            catalog(self.tracks, {'missing': 'other'}), 'missing', 'file://localhost/C:/Music/Other.mp3'
        )
        self.assertIn("belongs to another computer's library", found.key)


class DriveAliasTests(unittest.TestCase):
    def test_the_same_top_folders_under_several_letters_are_one_disk(self):
        tracks = []
        for letter in 'DEF':
            for folder in ('musica-2022', 'Recordings', 'Sets'):
                tracks.append({'current_path': letter + ':/' + folder + '/a.mp3'})
        tracks += [{'current_path': 'C:/Users/me/Music/b.mp3'}, {'current_path': 'G:/Backup/c.mp3'}]
        groups = drive_aliases(tracks)
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]['roots'], ['D:/', 'E:/', 'F:/'])
        self.assertEqual(groups[0]['shared'], ['Recordings', 'Sets', 'musica-2022'])
        self.assertEqual(groups[0]['entries'], 9)

    def test_one_shared_folder_name_is_not_enough(self):
        tracks = [
            {'current_path': 'D:/Music/a.mp3'},
            {'current_path': 'E:/Music/b.mp3'},
            {'current_path': 'D:/Other/c.mp3'},
            {'current_path': 'E:/Else/d.mp3'},
        ]
        self.assertEqual(drive_aliases(tracks), [])


if __name__ == '__main__':
    unittest.main()

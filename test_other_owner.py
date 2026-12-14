"""#254: duplicate review shows each entry's owner and holds retiring another computer's entry."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

# Imported before the fixture patches sys.modules, so that the patch does not drop modules app loads.
import app
from test_sampler_links import build_backup, run_import

SONG = {'title': 'Noise', 'artist': 'Fixture', 'size': 4000, 'length': 7}


class OtherOwnerTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        # rekordbox's XML export holds only this computer's own entries, which names this computer's device.
        tracks = [
            {**SONG, 'id': 'a-other', 'device': 'laptop', 'in_xml': False},
            {**SONG, 'id': 'b-mine', 'device': 'desktop'},
            {**SONG, 'title': 'Other song', 'id': 'c-mine', 'device': 'desktop', 'heights': [5] * 400},
        ]
        backup, xml = build_backup(self.root, tracks)
        self.catalog = run_import(self, backup, xml, self.root / 'saved')
        self.pair = self.catalog.pairs['a-other~b-mine']

    def test_the_owners_are_named_from_the_xml_export(self):
        self.assertEqual(self.catalog.own_device, 'desktop')
        self.assertEqual((self.catalog.owner('a-other'), self.catalog.owner('b-mine')), ('other', 'this'))

    def test_this_computers_entry_is_preferred_and_retiring_the_other_is_held(self):
        self.assertEqual(self.catalog.preferred(self.pair), ('b-mine', "Owned by this computer's library"))
        described = self.catalog.descriptions['a-other~b-mine']
        self.assertEqual(described['category'], 'review')
        self.assertEqual([c['type'] for c in described['conflicts']], ['other_owner'])
        self.assertTrue(described['evidence']['other_owner'])
        # Keeping the other computer's entry retires only this computer's entry: nothing to hold.
        self.assertFalse(self.catalog.merge(self.pair, 'a-other')['conflicts'])

    def test_staging_needs_an_explicit_choice_to_retire_another_computers_entry(self):
        session = {'catalog': self.catalog, 'decisions': {}, 'held_pairs': {}}
        with self.assertRaisesRegex(ValueError, 'Track a-other belongs to another computer'):
            app.stage(session, 'a-other~b-mine', {'action': 'merge'})
        app.stage(session, 'a-other~b-mine', {'action': 'merge', 'retire_other_owner': True})
        self.assertEqual(session['decisions']['a-other~b-mine']['keeper'], 'b-mine')

    def test_the_pair_details_carry_each_owner(self):
        detail = self.catalog.detail('a-other~b-mine')
        owners = {row['track_id']: row['owner'] for row in detail['tracks']}
        self.assertEqual(owners, {'a-other': 'other', 'b-mine': 'this'})


if __name__ == '__main__':
    unittest.main()


class CloudTwinPairTests(unittest.TestCase):
    """#263: a local entry and the cloud entry uploaded from its file are one file, shown as such."""

    def test_a_cloud_twin_pair_is_named_and_explained(self):
        from engine import Catalog

        catalog = Catalog.__new__(Catalog)
        local = {'track_id': 'local', 'current_path': 'C:/Users/dj/Music/Song.mp3', 'original_path': None}
        cloud = {
            'track_id': 'cloud',
            'current_path': '/contents_12/abc/Song.mp3',
            'original_path': 'C:/Users/dj/Music/Song.mp3',
        }
        other = {'track_id': 'other', 'current_path': '/contents_12/def/Else.mp3', 'original_path': 'D:/Else.mp3'}
        catalog.tracks = {'local': local, 'cloud': cloud, 'other': other}
        self.assertEqual(catalog.cloud_twin({'a': 'cloud', 'b': 'local'}), 'cloud')
        self.assertEqual(catalog.cloud_twin({'a': 'local', 'b': 'cloud'}), 'cloud')
        self.assertIsNone(catalog.cloud_twin({'a': 'local', 'b': 'other'}))

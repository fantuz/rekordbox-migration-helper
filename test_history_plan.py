"""Checking what was removed against a clean-up plan (design 2026-12-13, "Plan check")."""

import json
import unittest

import history_plan

REVIEW_XML = b'''<?xml version="1.0" encoding="UTF-8"?>
<DJ_PLAYLISTS Version="1.0.0">
  <COLLECTION Entries="3">
    <TRACK TrackID="11" Name="A"/><TRACK TrackID="12" Name="B"/><TRACK TrackID="13" Name="C"/>
  </COLLECTION>
  <PLAYLISTS>
    <NODE Type="0" Name="ROOT" Count="1">
      <NODE Name="REMOVE dups identical size v2 (2)" Type="1" KeyType="0" Entries="2">
        <TRACK Key="11"/><TRACK Key="13"/>
      </NODE>
    </NODE>
  </PLAYLISTS>
</DJ_PLAYLISTS>'''

COLLECTION_XML = b'''<?xml version="1.0" encoding="UTF-8"?>
<DJ_PLAYLISTS Version="1.0.0"><COLLECTION Entries="2"><TRACK TrackID="7" Name="A"/><TRACK TrackID="8"/></COLLECTION>
<PLAYLISTS><NODE Type="0" Name="ROOT" Count="0"/></PLAYLISTS></DJ_PLAYLISTS>'''


class PlanTests(unittest.TestCase):
    def test_parse_rekordbox_review_xml_uses_playlist_keys(self):
        self.assertEqual(history_plan.parse(REVIEW_XML, 'review.xml'), {'11', '13'})
        self.assertEqual(history_plan.parse(COLLECTION_XML, 'collection.xml'), {'7', '8'})

    def test_parse_csv_and_cleanup_json(self):
        self.assertEqual(history_plan.parse(b'Title,EntryID\nA,5\nB,6\n', 'plan.csv'), {'5', '6'})
        self.assertEqual(history_plan.parse(b'\xef\xbb\xbf91;Title\n92;Other\n', 'ids.csv'), {'91', '92'})
        playlists = {'REMOVE dups identical size v2 (1470)': ['1', '2'], 'REMOVE dups tags-format differ v2 (358)': [3]}
        self.assertEqual(history_plan.parse(json.dumps(playlists).encode(), 'dups.json'), {'1', '2', '3'})
        self.assertEqual(history_plan.parse(json.dumps({'identical': ['4'], 'wait': ['5']}).encode(), 'r2.json'), {'4'})
        self.assertEqual(history_plan.parse(json.dumps({'remove': ['6'], 'keep': ['7']}).encode(), 'm.json'), {'6'})
        rows = [{'id': '8', 'keep': '80', 'remove': True}, {'id': '9', 'keep': '90', 'remove': False}, {'id': '10'}]
        self.assertEqual(history_plan.parse(json.dumps(rows).encode(), 'cloud.json'), {'8', '10'})
        self.assertEqual(history_plan.parse(json.dumps(['11', 12]).encode(), 'list.json'), {'11', '12'})
        with self.assertRaises(ValueError):
            history_plan.parse(b'not a plan', 'notes.txt')

    def test_compare_reports_three_groups_and_missing_copies(self):
        result = history_plan.compare({'1', '2', '3'}, {'2', '3', '4'}, {'2': ['20'], '3': [], '4': ['40']})
        self.assertEqual(result['done_as_planned'], ['2', '3'])
        self.assertEqual(result['planned_not_done'], ['1'])
        self.assertEqual(result['done_not_planned'], ['4'])
        self.assertEqual(result['without_copy'], ['3'])

    def test_guard_lists_a_path_only_when_every_entry_on_it_is_planned(self):
        tracks = [
            {'id': 'a', 'current_path': 'E:/Music/a.mp3', 'original_path': 'E:/Music/a.mp3'},
            # A cloud entry uploaded from E:/Music/b.mp3: rekordbox also matches the XML Location to it.
            {'id': 'b', 'current_path': 'E:/Music/b.mp3'},
            {'id': 'cloud-b', 'current_path': '/contents_1/x/b.mp3', 'original_path': 'E:/Music/b.mp3'},
            {'id': 'c1', 'current_path': 'E:/Music/c.mp3'},
            {'id': 'c2', 'current_path': 'e:\\music\\C.mp3'},
            {'id': 'cloud-d', 'current_path': '/contents_1/x/d.mp3', 'original_path': 'C:/Users/maf/Music/d.mp3'},
            {'id': 'cloud-e', 'current_path': '/contents_1/x/e.mp3'},
        ]
        result = history_plan.guard({'a', 'b', 'c1', 'c2', 'cloud-d', 'cloud-e', 'gone'}, tracks)
        self.assertEqual([row['id'] for row in result['listable']], ['a', 'cloud-d'])
        self.assertEqual(result['listable'][1]['path'], 'C:/Users/maf/Music/d.mp3')
        self.assertEqual(result['blocked'], [{'id': 'b', 'path': 'E:/Music/b.mp3', 'unplanned': ['cloud-b']}])
        self.assertEqual(result['several_passes'], [{'path': 'E:/Music/c.mp3', 'ids': ['c1', 'c2']}])
        self.assertEqual(result['no_path'], ['cloud-e'])
        self.assertEqual(result['not_active'], ['gone'])

    def test_guarded_playlist_xml_names_each_listed_path_once(self):
        from xml.etree import ElementTree

        rows = [{'id': 'a', 'path': 'E:/Music/a b.mp3'}, {'id': 'd', 'path': '/Users/x/d#.mp3'}]
        root = ElementTree.fromstring(history_plan.playlist_xml('REMOVE guarded (2)', rows))
        locations = [track.get('Location') for track in root.find('COLLECTION')]
        self.assertEqual(locations, ['file://localhost/E:/Music/a%20b.mp3', 'file://localhost/Users/x/d%23.mp3'])
        playlist = root.find('PLAYLISTS/NODE/NODE')
        self.assertEqual(
            (playlist.get('Name'), playlist.get('Type'), playlist.get('Entries')), ('REMOVE guarded (2)', '1', '2')
        )
        self.assertEqual([track.get('Key') for track in playlist], ['1', '2'])


if __name__ == '__main__':
    unittest.main()

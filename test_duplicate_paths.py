"""Synthetic recorded roots and cross-root path evidence."""
from pathlib import Path
import unittest
from unittest.mock import patch

from duplicate_paths import _shared_path, relative_groups, review_path_reader, review_root, root_summary, validate_review_roots


def records(*paths):
    return [{'id': str(index), 'current_path': path} for index, path in enumerate(paths)]


class DuplicatePathTests(unittest.TestCase):
    def test_two_windows_profiles_and_two_other_drives_form_one_five_record_group(self):
        tracks = records('C:/Users/Alex/Music/Label/Track A.wav',
                         'file:///c:/users/alex/Music/Label/Track%20A.wav',
                         'C:/Users/Bo/Music/Label/Track A.wav',
                         'D:/Label/Track A.wav',
                         'E:/Music/LABEL/TRACK A.WAV')
        with patch.object(Path, 'stat', side_effect=AssertionError('Must not inspect recorded paths')), \
             patch.object(Path, 'resolve', side_effect=AssertionError('Must not resolve recorded paths')):
            self.assertEqual(list(relative_groups(tracks)), [(('label', 'track a.wav'), tracks)])
            self.assertEqual(root_summary(tracks), ['C:/Users/Alex', 'C:/Users/Bo', 'D:/', 'E:/'])

        recording = review_root(tracks[0]['current_path'])
        self.assertEqual(recording.root.as_posix(), 'C:/Users/Alex')
        self.assertEqual(recording.stripped_root.as_posix(), 'C:/Users/Alex/Music')
        self.assertEqual(recording.relative, ('Label', 'Track A.wav'))

    def test_profiles_volumes_mounts_and_usb_have_distinct_roots(self):
        tracks = records('/Users/Alex/Music/Label/Track B.wav',
                         '/Volumes/USB/Music/Label/Track B.wav',
                         '/mnt/Archive/Label/Track B.wav',
                         '/media/bo/Disk/Label/Track B.wav',
                         '/run/media/bo/Second/Label/Track B.wav',
                         '/Contents/Label/Track B.wav')
        self.assertEqual(list(relative_groups(tracks)), [(('label', 'track b.wav'), tracks)])
        self.assertEqual(root_summary(tracks), [
            '/Contents', '/media/bo/Disk', '/mnt/Archive', '/run/media/bo/Second',
            '/Users/Alex', '/Volumes/USB',
        ])
        same_local_root = records('/home/alex/Music/Label/Track.wav', '/home/alex/Downloads/Label/Track.wav')
        self.assertEqual(root_summary(same_local_root), ['/home/alex'])
        self.assertEqual(root_summary(records('/contents_314159/Label/Track.wav')),
                         ['/contents_314159'])

    def test_explicit_prefixes_win_by_components_and_are_really_editable(self):
        roots = validate_review_roots(['D:/Legacy', 'file:///d:/LEGACY/Collection',
                                       '/mnt/Archive/Other', 'file://server/share/Music'])
        self.assertEqual(roots, ['D:/Legacy', 'd:/LEGACY/Collection', '/mnt/Archive/Other',
                                 '//server/share/Music'])
        longer = review_root('D:/Legacy/Collection/Label/Track.wav', roots)
        self.assertEqual(longer.stripped_root.as_posix(), 'd:/LEGACY/Collection')
        self.assertEqual(longer.relative, ('Label', 'Track.wav'))
        self.assertEqual(review_root('D:/Legacy-old/Label/Track.wav', roots).root.as_posix(), 'D:/')
        self.assertEqual(review_root('/mnt/Archive/OtherSong/Label/Track.wav', roots).root.as_posix(),
                         '/mnt/Archive')
        self.assertEqual(review_root('file://server/share/Music/Label/Track.wav', roots).relative,
                         ('Label', 'Track.wav'))
        edited = review_root('/home/alex/Music/Label/Track.wav', ['/home/alex'])
        self.assertEqual(edited.stripped_root.as_posix(), '/home/alex')
        self.assertEqual(edited.relative, ('Music', 'Label', 'Track.wav'))

    def test_groups_use_the_full_tail_and_require_more_than_one_root(self):
        cases = records('C:/Album/Café.mp3', '/Volumes/USB/Album/Cafe\u0301.MP3',
                        'D:/Another album/Café.mp3', 'G:/Café.mp3', '/mnt/Disk/Café.mp3')
        self.assertEqual(list(relative_groups(cases)), [(('album', 'café.mp3'), cases[:2])])
        reader = review_path_reader()
        with patch('duplicate_paths._explicit_roots', side_effect=AssertionError('Reader already prepared')):
            self.assertEqual(list(relative_groups(cases, read_path=reader)), [(('album', 'café.mp3'), cases[:2])])
        self.assertEqual(list(relative_groups(records('C:/Music/Album/Track.wav',
                                                      'c:/MUSIC/ALBUM/TRACK.WAV'))), [])
        self.assertEqual(root_summary([{'current_path': 'https://example.org/track.wav',
                                        'original_path': 'D:/Music/track.wav'}]), [])

    def test_paths_under_one_recorded_root_share_its_path_object(self):
        # Grouping hashes the root of every track. A pure path derives its hash from its
        # text once per object, so one object per root keeps that work off each track.
        reader = review_path_reader(['E:/Sets'])
        for first, second, root, stripped in (
                ('D:/Label/One.wav', 'D:/Other/Deep/Two.wav', 'D:/', 'D:/'),
                ('D:/Music/Label/One.wav', 'D:/Music/Other/Two.wav', 'D:/', 'D:/Music'),
                ('C:/Users/Alex/Music/Label/One.wav', 'C:/Users/Alex/Music/Two/Three.wav', 'C:/Users/Alex', 'C:/Users/Alex/Music'),
                ('/home/alex/Label/One.wav', '/home/alex/Other/Two.wav', '/home/alex', '/home/alex'),
                ('/Volumes/USB/Music/Label/One.wav', '/Volumes/USB/Music/Two/Three.wav', '/Volumes/USB', '/Volumes/USB/Music'),
                ('/Contents/Label/One.wav', '/Contents/Other/Two.wav', '/Contents', '/Contents'),
                ('E:/Sets/Label/One.wav', 'E:/Sets/Other/Two.wav', 'E:/Sets', 'E:/Sets')):
            with self.subTest(root=root):
                one, two = reader(first), reader(second)
                self.assertEqual((one.root.as_posix(), one.stripped_root.as_posix()), (root, stripped))
                self.assertIs(one.root, two.root)
                self.assertIs(one.stripped_root, two.stripped_root)
        self.assertEqual(reader('D:/Label/One.wav').root, reader('d:/LABEL/Two.wav').root)
        self.assertNotEqual(reader('/Volumes/USB/Label/One.wav').root, reader('/Volumes/usb/Label/One.wav').root)

    def test_a_root_label_keeps_the_spelling_of_its_own_record(self):
        # Windows paths compare without case, so a root shared by comparison would show the
        # spelling of whichever library was read first.
        for spellings in (('C:/Users/Bob/Music/House/Deep/', 'c:/users/bob/Music/House/Deep/'),
                          ('D:/Music/Label/Deep/', 'd:/Music/Label/Deep/')):
            for order in (spellings, spellings[::-1]):
                with self.subTest(order=order):
                    _shared_path.cache_clear()
                    read = [review_root(folder + 'track.flac') for folder in order]
                    self.assertEqual(read[0].root, read[1].root)
                    for folder, path in zip(order, read):
                        for label in (path.root.as_posix().rstrip('/') + '/', path.stripped_root.as_posix() + '/'):
                            self.assertEqual(label, folder[:len(label)])
                        self.assertEqual(path.stripped_root.name.casefold(), 'music')
                        self.assertIs(review_root(folder + 'other/track.flac').stripped_root, path.stripped_root)

    def test_prefix_validation_rejects_invalid_or_unbounded_inputs(self):
        self.assertEqual(validate_review_roots([]), [])
        self.assertEqual(validate_review_roots(['C:/Music', 'c:/MUSIC/', '/mnt/Keep', '/mnt/keep']),
                         ['C:/Music', '/mnt/Keep', '/mnt/keep'])
        for values in (None, {'root': '/Music'}, [False], ['relative'], ['D:relative'],
                       ['/mnt/../Elsewhere'], ['file:///D:/Music/../Elsewhere'],
                       ['https://example.org/music'], ['//?/C:/Music'], ['/' + 'x' * 4096],
                       ['/Music'] * 65):
            with self.subTest(value=repr(values)[:100]), self.assertRaises(ValueError):
                validate_review_roots(values)

"""A view classifies the folders of a library once; each answer equals the one computed per track."""

from itertools import product
from random import Random
import unittest
from unittest.mock import patch

import cloud_analysis
import cloud_file_status
from cloud_file_status import PATH_FIELDS, PROVIDERS, lexical_path, path_providers
from dj_insights import InsightIndex
import reference_views


def per_track(track, configuration=None):
    """The location of one track worked out reference by reference, with nothing reused."""
    configuration = configuration or {}
    roots, mappings = configuration.get('roots', []), configuration.get('mappings', [])
    matches, known = {}, False
    for field in PATH_FIELDS:
        value = track.get(field)
        if lexical_path(value) is None:
            continue
        known = True
        for candidate in (value, cloud_analysis._mapped(value, mappings)):
            if candidate is not None:
                matches.update(path_providers(candidate, roots))
    return {'providers': sum(PROVIDERS[kind] for kind in matches), 'provider_checked': known}


FOLDERS = (
    'D:/Music/',
    'd:\\music\\',
    'D:/Music/Dropbox/',
    'D:/Music/Google Drive/',
    'D:/Music/../Dropbox/',
    'D:/',
    'D:',
    'D:/a:b/',
    'E:/Old/',
    'E:/Old/we\\',
    '/',
    '//',
    '/home/tester/Dropbox/',
    '/home/tester/Dropbox (Personal)/',
    '/home/tester/GoogleDrive/',
    '/home/tester/my dropbox\\',
    '/Volumes/USB/Music/',
    '/Volumes/USB/Music/./',
    '/music/../Dropbox/',
    '/music/we\\',
    '\\',
    '\\\\server\\Dropbox\\',
    '//server/Dropbox/',
    'file://localhost/E:/Archive/',
    'file:///E:/Archive/Dropbox/',
    'FILE:///home/tester/Dropbox/',
    'file:///home/tester/Drop%62ox/',
    'file:///home/tester/Dropbox%2F',
    'file:///home/tester/Dropbox?x/',
    'file:///home/tester/Dropbox#x/',
    'file://server/Dropbox/',
    'file://',
    'file://localhost\\',
    'file:/E:\\Archive\\Dropbox\\',
    'file:\\E:\\Archive\\',
    'smb://server/Dropbox/',
    'Dropbox/',
    '../Dropbox/',
    '',
)
NAMES = (
    'one.mp3',
    'two.flac',
    'Dropbox',
    'dropbox',
    'DROPBOX',
    'Google Drive',
    'track.mp3',
    'Track.MP3',
    'ird.mp3',
    'we\\ird.mp3',
    '.',
    '..',
    '...',
    '',
    'a:b.mp3',
    'a%2Fb.mp3',
    'a%2fDropbox%2fb.mp3',
    'a?b.mp3',
    'a#b.mp3',
    'tab\there.mp3',
    'Straße.mp3',
    'STRASSE.MP3',
    'İstanbul.mp3',
    'file:',
    'localhost',
    ' spaced .mp3 ',
)
CONFIGURATIONS = (
    None,
    {},
    {'roots': [], 'mappings': []},
    {
        'roots': [
            {'kind': 'dropbox', 'root': 'D:/Music', 'provider_verified': True},
            {'kind': 'google_drive', 'root': '/Volumes/USB', 'provider_verified': False},
        ]
    },
    # A configured folder that is itself the name of a recorded file.
    {
        'roots': [
            {'kind': 'dropbox', 'root': 'D:/Music/track.mp3', 'provider_verified': True},
            {'kind': 'google_drive', 'root': '/music/we\\ird.mp3', 'provider_verified': False},
            {'kind': 'google_drive', 'root': 'file:///home/tester/Dropbox/one.mp3', 'provider_verified': False},
            {'kind': 'dropbox', 'root': 'E:/Archive/STRASSE.MP3', 'provider_verified': False},
            {'kind': 'unknown kind', 'root': 'E:/Old'},
            {'kind': 'dropbox', 'root': None},
        ]
    },
    {
        'roots': [{'kind': 'google_drive', 'root': '/offline/Relocated/two.flac', 'provider_verified': False}],
        'mappings': [
            {'recorded_root': 'E:/Old', 'local_root': '/offline/Dropbox/Relocated'},
            {'recorded_root': 'E:/Old/two.flac', 'local_root': '/offline/Google Drive'},
            {'recorded_root': '/Volumes/USB/Music', 'local_root': 'G:/Dropbox'},
            {'recorded_root': '/music', 'local_root': 'G:/Elsewhere'},
            {'recorded_root': '/Volumes/USB', 'local_root': '/offline/Relocated'},
            {'recorded_root': 'D:/Music/one.mp3', 'local_root': '/offline/Relocated/two.flac'},
            'not a mapping',
            {'recorded_root': None, 'local_root': 5},
        ],
    },
)


class ClassifierTests(unittest.TestCase):
    def test_a_classifier_answers_as_the_per_track_computation_for_every_reference(self):
        values = [folder + name for folder, name in product(FOLDERS, NAMES)]
        values += [None, 5, '', 'D:/Music/a/b/c.mp3', 'D:/Music/a/b/d.mp3', '/home/tester/Dropbox/a/b/c.mp3']
        for number, configuration in enumerate(CONFIGURATIONS):
            # The answer for a folder is kept from the first of its files, so every file is asked in several orders.
            for seed in range(4):
                order = values[:]
                Random(seed).shuffle(order)
                locate = cloud_analysis.classifier(configuration)
                for value in order:
                    track = {'current_path': value}
                    self.assertEqual(locate(track), per_track(track, configuration), (number, seed, value))
                    self.assertEqual(
                        cloud_analysis.classify(track, configuration), per_track(track, configuration), (number, value)
                    )

    def test_the_references_of_one_track_are_combined(self):
        configuration = CONFIGURATIONS[5]
        random = Random(7)
        values = [folder + name for folder, name in product(FOLDERS, NAMES)]
        locate = cloud_analysis.classifier(configuration)
        for _ in range(4000):
            track = dict(zip(PATH_FIELDS, random.sample(values, 3)))
            if random.random() < 0.3:
                del track[random.choice(PATH_FIELDS)]
            self.assertEqual(locate(track), per_track(track, configuration), track)

    def test_each_answer_is_a_private_record(self):
        locate = cloud_analysis.classifier({})
        first = locate({'current_path': '/home/tester/Dropbox/a.mp3'})
        first['providers'] = 99
        self.assertEqual(
            locate({'current_path': '/home/tester/Dropbox/b.mp3'}), {'providers': 1, 'provider_checked': True}
        )

    def test_the_files_of_one_folder_are_worked_out_once(self):
        tracks = [
            {'current_path': folder + str(number) + '.mp3', 'original_path': 'E:/Old/' + str(number) + '.mp3'}
            for folder in ('D:/Music/Dropbox/', '/home/tester/Google Drive/')
            for number in range(50)
        ]
        configuration = {'roots': [{'kind': 'dropbox', 'root': 'E:/Old', 'provider_verified': True}]}
        with patch.object(cloud_analysis, 'path_providers', wraps=path_providers) as worked:
            locate = cloud_analysis.classifier(configuration)
            found = [locate(track) for track in tracks]
        self.assertEqual(worked.call_count, 3)
        self.assertEqual(found[:50], [{'providers': 1, 'provider_checked': True}] * 50)
        self.assertEqual(found[50:], [{'providers': 3, 'provider_checked': True}] * 50)

    def test_a_file_that_is_itself_a_configured_folder_is_worked_out_on_its_own(self):
        configuration = {
            'roots': [{'kind': 'dropbox', 'root': 'D:/Music/Track.mp3', 'provider_verified': True}],
            'mappings': [{'recorded_root': '/usb/music/moved.mp3', 'local_root': '/home/tester/Google Drive/Moved'}],
        }
        locate = cloud_analysis.classifier(configuration)
        found = [
            locate({'current_path': value})['providers']
            for value in ('D:/Music/other.mp3', 'D:/Music/TRACK.MP3', '/usb/music/kept.mp3', '/usb/music/moved.mp3')
        ]
        self.assertEqual(found, [0, 1, 0, 2])


class ClassifyingViewTests(unittest.TestCase):
    """The views that classify a whole library do so by folder."""

    def library(self, count=120):
        return {
            'scope_key': 'classifier:views',
            'tracks': [
                {
                    'id': str(number),
                    'title': 'Synthetic ' + str(number),
                    'current_path': ('D:/Music/Dropbox/', '/home/tester/Music/')[number % 2] + str(number) + '.mp3',
                }
                for number in range(count)
            ],
        }

    def test_the_dj_insights_index_does_not_parse_every_reference(self):
        # Parsing each reference of a library that was not read before is the slow part of a first view.
        cloud_file_status._parsed.cache_clear()
        self.addCleanup(cloud_file_status._parsed.cache_clear)
        with patch.object(cloud_analysis, 'path_providers', wraps=path_providers) as worked:
            index = InsightIndex(self.library(), {'roots': [], 'mappings': []})
        self.assertEqual(
            index.options()['cloud_counts'], {'all': 120, 'dropbox': 60, 'google_drive': 0, 'other': 60, 'unknown': 0}
        )
        self.assertEqual(worked.call_count, 2)
        self.assertEqual(cloud_file_status._parsed.cache_info().misses, 2)

    def test_file_references_and_statistics_classify_by_folder(self):
        from collection_views import statistics

        library = self.library()
        with patch.object(cloud_analysis, 'path_providers', wraps=path_providers) as worked:
            rows, _, _, cloud, _ = reference_views.reference_rows(
                library, lambda track: True, 'all', 'cloud', 'dropbox', {'roots': [], 'mappings': []}, False
            )
            self.assertEqual((len(rows), cloud['counts']['dropbox'], cloud['counts']['other']), (60, 60, 60))
            self.assertEqual(worked.call_count, 2)
            result = statistics(library, provider='other')
            self.assertEqual((result['counters']['total'], result['cloud']['counts']['dropbox']), (60, 60))
            self.assertEqual(worked.call_count, 4)


if __name__ == '__main__':
    unittest.main()

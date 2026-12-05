"""Anonymized USB-name fixtures for captured duplicate review."""
import unittest
from unittest.mock import patch

import duplicate_usb
from duplicate_usb import usb_candidates, usb_record_links


TRACK_C = 'Long anonymous track title and the extended original mix'
TRACK_C_CUT = TRACK_C[:40]
CONTENTS = '/contents_01234/Test artist/Test album'


def track(identity, path, **metadata):
    return {'id': identity, 'current_path': path, **metadata}


class UsbDuplicateTests(unittest.TestCase):
    def test_track_c_links_truncated_collision_copy_to_corroborated_original(self):
        usb = track('c-usb', f'{CONTENTS}/{TRACK_C_CUT}(2).MP3', size=9_999, duration=299)
        original = track('c-original', f'file:///E:/Music/{TRACK_C}.mp3', size=10_000, duration=301)
        decoy = track('decoy', f'/Volumes/Other/{TRACK_C_CUT} another mix.mp3', size=14_000, duration=400)

        [(key, members, rules)] = list(usb_candidates([decoy, usb, original]))
        self.assertEqual(key, f'e:/music/{TRACK_C.lower()}.mp3')
        self.assertEqual({row['id'] for row in members}, {'c-usb', 'c-original'})
        self.assertEqual(rules, {'c-usb': ['collision_suffix', 'truncated_name', 'close_duration']})

    def test_track_b_collision_and_parenthetical_titles_use_exact_stems(self):
        usb = track('b-usb', '/mnt/Player/contents_321/Artist/Album/Track B (Dub)(3).mp3')
        original = track('b-original', '/home/dj/Music/Track B (Dub).mp3')
        other_mix = track('other-edit', '/mnt/Collection/Track B (Radio).mp3')

        [(_, members, rules)] = list(usb_candidates([original, other_mix, usb]))
        self.assertEqual({row['id'] for row in members}, {'b-usb', 'b-original'})
        self.assertEqual(rules, {'b-usb': ['collision_suffix']})

        literal = track('literal', '/mnt/Collection/Track B (Dub)(3).mp3')
        self.assertEqual(list(usb_candidates([original, literal, usb])), [])

    def test_prefix_requires_size_or_duration_and_export_provenance(self):
        original = track('original', f'D:/Music/{TRACK_C}.mp3', size='10000', duration=250)
        missing_numbers = track('missing', f'{CONTENTS}/{TRACK_C_CUT}.mp3', size=0, duration=-1)
        wrong_extension = track('wrong', f'{CONTENTS}/{TRACK_C_CUT}.wav', size=10_000)
        ordinary = track('ordinary', f'/Music/{TRACK_C_CUT}(2).mp3', size=10_000)
        short = track('short', f'{CONTENTS}/{TRACK_C[:12]}(2).mp3', size=10_000)
        sidecar = track('sidecar', f'{CONTENTS}/._{TRACK_C_CUT}(2).mp3', size=10_000)
        self.assertEqual(list(usb_candidates([original, missing_numbers, wrong_extension, ordinary, short, sidecar])), [])

        matching_size = track('matched', f'{CONTENTS}/{TRACK_C_CUT}.mp3', size_bytes=10_000)
        [(_, _, rules)] = list(usb_candidates([original, matching_size]))
        self.assertEqual(rules, {'matched': ['truncated_name', 'same_size']})

    def test_zero_durations_do_not_corroborate_a_prefix(self):
        original = track('original', f'D:/Music/{TRACK_C}.mp3', duration=0)
        short_copy = track('copy', f'{CONTENTS}/{TRACK_C_CUT}(2).mp3', duration=0)
        self.assertEqual(list(usb_candidates([original, short_copy])), [])

    def test_ambiguity_and_export_only_paths_do_not_create_groups(self):
        usb = track('usb', f'{CONTENTS}/{TRACK_C_CUT}(2).mp3', size=8_000, duration=302)
        matches_size = track('size', f'/Volumes/A/{TRACK_C}.mp3', size=8_000, duration=200)
        matches_duration = track('duration', f'/Volumes/B/{TRACK_C_CUT} differs.mp3', size=5_000, duration=304)
        second_usb = track('usb2', f'C:/rekordbox/contents_z/Album/{TRACK_C}.mp3', size=8_000)
        self.assertEqual(list(usb_candidates([usb, matches_size, matches_duration])), [])
        self.assertEqual(list(usb_candidates([usb, second_usb])), [])

    def test_broad_name_collisions_fail_closed(self):
        usb = track('usb', f'{CONTENTS}/{TRACK_C_CUT}(2).mp3', size=1)
        originals = [track(str(i), f'/media/dj/Source{i}/{TRACK_C}.mp3', size=i)
                     for i in range(1, 70)]
        self.assertEqual(list(usb_candidates([usb, *originals])), [])

    def test_a_library_without_export_folders_is_not_described_file_by_file(self):
        # Every group is anchored on an exported copy, so without one there is nothing to compare.
        described = []
        original = duplicate_usb._Reference.from_path.__func__

        def describing(cls, track, path):
            described.append(track['id'])
            return original(cls, track, path)

        library = [track(str(n), f'D:/Music/Artist {n % 7}/{TRACK_C} {n}.mp3', size=n + 1) for n in range(40)]
        library.append(track('folder-only', '/Volumes/Contents/My contents_ list.mp3'))
        with patch.object(duplicate_usb._Reference, 'from_path', classmethod(describing)):
            self.assertEqual(list(usb_candidates(library)), [])
            self.assertEqual(described, [])
            # One exported copy is enough to compare every file, whatever its place and spelling.
            for export in (f'{CONTENTS}/{TRACK_C_CUT}(2).mp3', f'file://localhost/E:/CONTENT%53_9/{TRACK_C_CUT}(2).mp3',
                           f'/mnt/Player/Content\u017f_x/Album/{TRACK_C_CUT}(2).mp3'):
                del described[:]
                usb = track('usb', export, size=30)
                [(_, members, rules)] = list(usb_candidates([*library[:35], usb, *library[35:]]))
                self.assertEqual(({row['id'] for row in members}, rules['usb'][:2]),
                                 ({'usb', '29'}, ['collision_suffix', 'truncated_name']))
                self.assertEqual(len(described), 42)

    def test_explicit_original_for_single_track_is_separate_evidence(self):
        usb = track('usb', f'{CONTENTS}/{TRACK_C_CUT}(2).mp3',
                    original_path=f'file:///D:/Source/{TRACK_C}.MP3', size=10_000, duration=250)
        xml_usb = track('xml', f'/home/dj/Music/{TRACK_C}.mp3',
                        original_path=f'/home/dj/Music/{TRACK_C}.mp3',
                        xml_location=f'file://localhost{CONTENTS}/{TRACK_C_CUT}(2).mp3')
        incompatible = track('other', usb['current_path'], original_path=f'/Volumes/Drive/{TRACK_C}.flac')
        no_origin = track('none', usb['current_path'])
        another_export = track('export-origin', usb['current_path'], original_path=f'{CONTENTS}/{TRACK_C}.mp3')
        literal = track('literal', f'{CONTENTS}/{TRACK_C}(2).mp3', original_path=f'/mnt/drive/{TRACK_C}(2).mp3')

        self.assertEqual(list(usb_candidates([usb])), [])
        self.assertEqual(list(usb_record_links([usb, xml_usb, incompatible, no_origin, another_export, literal])), [
            (usb, ['collision_suffix', 'truncated_name', 'recorded_original']),
            (xml_usb, ['collision_suffix', 'truncated_name', 'recorded_original']),
        ])


if __name__ == '__main__':
    unittest.main()

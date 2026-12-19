"""#188: limits that follow one memory target, and the measured cost they are derived from."""

import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

import file_status_cache
import resource_policy as policy

ROOT = Path(__file__).resolve().parent
GIB = policy.GIB


class DerivedLimitTests(unittest.TestCase):
    def test_the_target_is_the_largest_default_budget(self):
        self.assertEqual(policy.MEMORY_TARGET, 2 * GIB)
        self.assertEqual(policy.default_budget(64 * GIB), policy.MEMORY_TARGET)

    def test_the_supported_library_size_follows_the_target(self):
        self.assertEqual(policy.SUPPORTED_TRACKS, policy.supported_tracks(policy.MEMORY_TARGET))
        self.assertEqual(policy.SUPPORTED_TRACKS, 190_000)
        self.assertGreater(policy.supported_tracks(4 * GIB), 2 * policy.SUPPORTED_TRACKS - 20_000)
        self.assertLess(policy.supported_tracks(1 * GIB), policy.SUPPORTED_TRACKS // 2 + 10_000)
        self.assertEqual(policy.supported_tracks(policy.PROCESS_BASE_BYTES), 0)
        for target in (1 * GIB, 2 * GIB, 3 * GIB, 16 * GIB):
            with self.subTest(target=target):
                tracks = policy.supported_tracks(target)
                self.assertEqual(tracks % 10_000, 0)
                # The supported size fits the target; 10,000 more tracks would not be promised.
                self.assertLessEqual(policy.analysis_peak_bytes(tracks), target)
                self.assertGreater(policy.analysis_peak_bytes(tracks + 20_000), target)

    def test_caps_follow_the_target_and_keep_their_old_values_as_floors(self):
        caps = policy.caps()
        self.assertEqual(caps, policy.caps(policy.MEMORY_TARGET))
        self.assertEqual(caps['supported_tracks'], policy.SUPPORTED_TRACKS)
        self.assertEqual(caps['file_status_observations'], policy.SUPPORTED_TRACKS)
        self.assertGreater(policy.caps(8 * GIB)['file_status_observations'], caps['file_status_observations'])
        self.assertEqual(policy.caps(1 * GIB)['file_status_observations'], 100_000)

    def test_the_file_status_cache_holds_a_full_pass_over_a_supported_library(self):
        # At 100,000 observations a pass over 150,000 tracks evicted the first third before the next pass.
        self.assertEqual(file_status_cache.MAX_ENTRIES, policy.caps()['file_status_observations'])
        self.assertGreaterEqual(file_status_cache.MAX_ENTRIES, policy.SUPPORTED_TRACKS)

    def test_the_performance_guide_states_the_derived_values(self):
        text = (ROOT / 'docs' / 'PERFORMANCE.md').read_text(encoding='utf-8')
        caps = policy.caps()
        for figure in (
            '{:,}'.format(caps['supported_tracks']),
            '{:,}'.format(caps['file_status_observations']),
            '{:,} bytes per track'.format(policy.ANALYSIS_PEAK_BYTES_PER_TRACK),
            '%d MiB' % (policy.PROCESS_BASE_BYTES // policy.MIB),
        ):
            with self.subTest(figure=figure):
                self.assertTrue(figure in text, figure + ' is missing from docs/PERFORMANCE.md')


MEASURE = r'''
import json, os, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
source, output, count = Path(sys.argv[2]), Path(sys.argv[3]), int(sys.argv[4])
keys = ('1A', '2A', '3A', '4A', '5A', '6A', '7A', '8A', '9A', '10A', '11A', '12A')
with source.open('w', encoding='utf-8') as out:
    out.write('<?xml version="1.0" encoding="UTF-8"?>\n<DJ_PLAYLISTS Version="1.0.0">\n'
              '<PRODUCT Name="rekordbox" Version="7.2.8" Company="AlphaTheta"/>\n<COLLECTION Entries="%d">\n' % count)
    for i in range(count):
        bpm = 118 + i % 20 + 0.5
        out.write('<TRACK TrackID="%d" Name="Synthetic title %d" Artist="Invented artist %d" Album="Album %d" '
                  'Genre="House" Kind="MP3 File" Size="%d" TotalTime="%d" Year="%d" AverageBpm="%.2f" '
                  'DateAdded="2024-01-%02d" BitRate="320" SampleRate="44100" Comments="note %d" PlayCount="%d" '
                  'Rating="%d" Location="file://localhost/Users/example/Music/Folder%%20%d/Track%%20%d.mp3" '
                  'Tonality="%s" Label="Label %d" Colour="0xFF007F">\n'
                  '<TEMPO Inizio="0.025" Bpm="%.2f" Metro="4/4" Battito="1"/>\n'
                  '<TEMPO Inizio="64.025" Bpm="%.2f" Metro="4/4" Battito="1"/>\n'
                  '<POSITION_MARK Name="Intro" Type="0" Start="2.000" Num="0" Red="40" Green="226" Blue="20"/>\n'
                  '<POSITION_MARK Name="Drop" Type="0" Start="%d.500" Num="1" Red="255" Green="140" Blue="0"/>\n'
                  '<POSITION_MARK Name="" Type="0" Start="3.000" Num="-1"/>\n</TRACK>\n'
                  % (i + 1, i, i % 3000, i % 5000, 8000000 + i, 300 + i % 120, 1990 + i % 35, bpm, i % 28 + 1, i,
                     i % 40, i % 6 * 51, i % 400, i, keys[i % 12], i % 900, bpm, bpm + .05, 60 + i % 30))
    out.write('</COLLECTION>\n<PLAYLISTS>\n<NODE Type="0" Name="ROOT" Count="0"/>\n</PLAYLISTS>\n</DJ_PLAYLISTS>\n')

def high_water():
    for line in open('/proc/self/status'):
        if line.startswith('VmHWM:'):
            return int(line.split()[1]) * 1024

import xml_analysis
idle = high_water()
xml_analysis.analyze_xml(source, output, lambda *args, **kwargs: None)
print(json.dumps({'idle': idle, 'peak': high_water()}))
'''


@unittest.skipUnless(sys.platform.startswith('linux'), 'Reads the peak resident memory from /proc')
class MeasuredCostTests(unittest.TestCase):
    """The per-track constant stays honest in both directions: a fresh process analyses a synthetic XML."""

    TRACKS = 20_000

    def test_xml_analysis_peak_per_track_matches_the_constant(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            environment = {**os.environ, 'LIBRARY_WORKBENCH_DATA_DIR': str(folder / 'data')}
            result = subprocess.run(
                [
                    sys.executable,
                    '-c',
                    MEASURE,
                    str(ROOT),
                    str(folder / 'collection.xml'),
                    str(folder / 'out' / 'a'),
                    str(self.TRACKS),
                ],
                capture_output=True,
                text=True,
                timeout=300,
                env=environment,
                cwd=folder,
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        measured = json.loads(result.stdout.strip().splitlines()[-1])
        per_track = (measured['peak'] - measured['idle']) / self.TRACKS
        constant = policy.ANALYSIS_PEAK_BYTES_PER_TRACK
        self.assertLessEqual(per_track, constant * 1.15, 'XML analysis now needs more memory per track than measured')
        self.assertGreaterEqual(per_track, constant * 0.6, 'XML analysis needs much less memory: lower the constant')


class GuideTests(unittest.TestCase):
    def test_limits_not_yet_derived_are_named_with_their_reason(self):
        text = (ROOT / 'docs' / 'PERFORMANCE.md').read_text(encoding='utf-8')
        section = text[text.index('## Memory budget') :]
        for name in ('collection cleanup', 'Serato', 'media recovery', 'XML analysis'):
            with self.subTest(name=name):
                self.assertRegex(section, re.compile(re.escape(name), re.I))


if __name__ == '__main__':
    unittest.main()

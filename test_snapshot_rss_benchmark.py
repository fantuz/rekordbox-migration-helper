"""Fast checks for the opt-in synthetic snapshot memory benchmark."""
import json
from pathlib import Path
import subprocess
import sys
from unittest import TestCase, skipUnless

SCRIPT = Path(__file__).resolve().parent / 'packaging' / 'benchmark_snapshot_rss.py'


@skipUnless(sys.platform.startswith('linux') or sys.platform == 'darwin', 'RSS units verified on Linux/macOS')
class SnapshotMemoryBenchmarkTests(TestCase):
    def test_real_store_shared_holder_and_ratings_smoke(self):
        result = subprocess.run([sys.executable, str(SCRIPT), '--tracks', '12'],
                                check=True, capture_output=True, text=True, timeout=30)
        profiles = json.loads(result.stdout)['profiles']
        bare, rich = profiles['bare'], profiles['rich']
        self.assertEqual(bare['per_snapshot'], dict(tracks=12, cues=0, tempo_markers=0, raw_tag_maps=0))
        self.assertEqual(rich['per_snapshot'], dict(tracks=12, cues=27, tempo_markers=18, raw_tag_maps=8))
        self.assertGreater(rich['storage'][0]['json_utf8_bytes'], bare['storage'][0]['json_utf8_bytes'])
        for profile in (bare, rich):
            self.assertEqual(len(profile['storage']), 2)
            self.assertEqual(len(profile['seconds']['warm_ratings']), 2)
            peaks = profile['peak_rss_bytes_after_phase']
            ordered = [peaks[key] for key in ('app_loaded', 'load_1', 'load_2', 'warm_requests')]
            self.assertGreater(ordered[0], 0)
            self.assertEqual(ordered, sorted(ordered))

    def test_reject_count_outside_bound(self):
        result = subprocess.run([sys.executable, str(SCRIPT), '--tracks', '200001'],
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 2)
        self.assertIn('--tracks must be between 2 and 200000', result.stderr)

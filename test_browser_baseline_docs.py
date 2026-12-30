"""The documented browser floor matches the features the interface relies on (#215)."""

import json
from pathlib import Path
import re
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent


class BrowserBaselineDocsTests(unittest.TestCase):
    def test_compatibility_names_the_minimum_versions(self):
        text = (ROOT / 'docs' / 'COMPATIBILITY.md').read_text(encoding='utf-8')
        for floor in ('Chrome or Edge 105', 'Firefox 110', 'Safari 16.0'):
            self.assertIn(floor, text)

    def test_container_queries_still_set_the_floor(self):
        # If the interface stops using container queries, revisit the documented minimum versions.
        styles = ''.join(path.read_text(encoding='utf-8') for path in (ROOT / 'static').glob('*.css'))
        self.assertIn('@container', styles)

    def test_offline_explorer_documents_large_xml_files(self):
        text = (ROOT / 'docs' / 'OFFLINE-EXPLORER.md').read_text(encoding='utf-8')
        self.assertIn('## Explore a large collection XML in the browser', text)
        self.assertIn('256 KiB', text)

    def test_the_documented_browser_matrix_matches_the_workflow(self):
        # Keep the browser matrix and specific Mac media checks in sync with the guide.
        workflow_path = ROOT / '.github' / 'workflows' / 'check-and-package.yml'
        script_path = ROOT / '.github' / 'scripts' / 'check-browser-suites.sh'
        if not workflow_path.exists() or not script_path.exists():
            self.skipTest('the source archive does not include the GitHub workflows')
        text = (ROOT / 'docs' / 'COMPATIBILITY.md').read_text(encoding='utf-8')
        workflow = workflow_path.read_text(encoding='utf-8')
        engines = re.search(r'\n        browser: \[([^\]]+)\]\n', workflow).group(1)
        self.assertEqual([name.strip() for name in engines.split(',')], ['chromium', 'firefox', 'webkit'])
        self.assertIn('Chromium, Firefox and Playwright WebKit on Linux', text)
        script = script_path.read_text(encoding='utf-8')
        self.assertIn('run_suite integrity python packaging/check_workflow_integrity.py --browser "$browser"', script)
        self.assertNotIn('if [[ $browser == chromium ]]', script)
        mac_job = workflow.split('\n  macos-app:\n', 1)[1].split('\n  linux-', 1)[0]
        self.assertIn('python -m playwright install webkit', mac_job)
        self.assertIn('check_browser_languages.py --media-only --browser webkit', mac_job)
        self.assertIn('ci-output/mac-webkit/report.json', mac_job)
        self.assertIn('does not certify Safari', text)
        self.assertIn('Apple Silicon', text)

    def test_media_only_mode_uses_the_same_four_checks(self):
        path = ROOT / 'packaging' / 'check_browser_languages.py'
        if not path.is_file():
            self.skipTest('source archive excludes browser tooling')
        content = path.read_text(encoding='utf-8')
        media = content.split('def check_media(', 1)[1].split('def main(', 1)[0]
        for name in ('audition', 'audition_formats', 'audition_waveform', 'playback_hints'):
            self.assertIn('check_' + name + '_ui(browser,base,store,root,output,sid)', media)
        self.assertEqual(content.count('check_media(browser,base,store,root,args.output,sid,report)'), 2)
        bridge = path.with_name('check_onetagger_ui.py').read_text(encoding='utf-8')
        self.assertIn('typeof AbortSignal.timeout', bridge)

    def test_wma_length_uses_the_encoded_duration_and_requires_complete_frames(self):
        if not (ROOT / 'packaging' / 'check_audition_formats_ui.py').exists():
            self.skipTest('source archive excludes browser tooling')
        with patch.object(sys, 'path', [str(ROOT / 'packaging'), *sys.path]):
            from check_audition_formats_ui import check_wma_size

        tools = SimpleNamespace(ffprobe='synthetic-probe')
        for report in (
            {'streams': [{'duration': '8.034'}], 'format': {'duration': '8.0'}},
            {'streams': [{}], 'format': {'duration': '8.034'}},
        ):
            with self.subTest(report=report), patch('subprocess.check_output', return_value=json.dumps(report)):
                size = 44 + round(8.034 * 44100) * 4
                measured = check_wma_size(tools, 'tone.wma', size, 44100, 2)
                self.assertEqual(measured['wav_bytes'], size)
                for wrong in (size - 1, size + 8, 44 + 8 * 44100 * 4):
                    with self.assertRaises(AssertionError):
                        check_wma_size(tools, 'tone.wma', wrong, 44100, 2)

    def test_no_script_relies_on_abortsignal_timeout(self):
        # Safari 15 lacks AbortSignal.timeout; the OneTagger view once failed there (#215).
        for path in sorted((ROOT / 'static').glob('*.js')):
            with self.subTest(script=path.name):
                self.assertNotRegex(path.read_text(encoding='utf-8'), r'AbortSignal\s*\.\s*timeout\s*\(')


if __name__ == '__main__':
    unittest.main()

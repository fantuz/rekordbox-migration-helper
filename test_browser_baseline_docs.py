"""The documented browser floor matches the features the interface relies on (#215)."""

from pathlib import Path
import re
import unittest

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
        # The engines CI runs, and the suites it runs in Chromium only, are named in the guide.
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
        chromium_only = re.findall(
            r'if \[\[ \$browser == chromium \]\]; then\n  run_suite \w+ python (packaging/\S+\.py)', script
        )
        self.assertEqual(chromium_only, ['packaging/check_workflow_integrity.py'])
        for name in chromium_only:
            self.assertIn('`' + name + '`', text)
        # No macOS job runs a browser suite yet; the guide must say so and not claim Safari coverage.
        self.assertNotRegex(workflow, r'runs-on: \$\{\{[^\n]*macos[^\n]*\n(?:.*\n){0,40}?.*check-browser-suites')
        self.assertIn('does not certify Safari', text)
        self.assertIn('No\nmacOS job runs a browser suite', text)

    def test_no_script_relies_on_abortsignal_timeout(self):
        # Safari 15 lacks AbortSignal.timeout; the OneTagger view once failed there (#215).
        for path in sorted((ROOT / 'static').glob('*.js')):
            with self.subTest(script=path.name):
                self.assertNotRegex(path.read_text(encoding='utf-8'), r'AbortSignal\s*\.\s*timeout\s*\(')


if __name__ == '__main__':
    unittest.main()

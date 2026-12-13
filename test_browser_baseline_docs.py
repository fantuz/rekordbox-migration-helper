"""The documented browser floor matches the features the interface relies on (#215)."""

from pathlib import Path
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


if __name__ == '__main__':
    unittest.main()

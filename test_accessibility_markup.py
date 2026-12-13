"""Landmarks, focusable scroll regions and headings (#249)."""

from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parent
INDEX = (ROOT / 'static' / 'index.html').read_text(encoding='utf-8')


class AccessibilityMarkupTests(unittest.TestCase):
    def test_only_the_sidebar_is_a_complementary_landmark(self):
        asides = re.findall(r'<aside\b[^>]*>', INDEX)
        self.assertEqual(len(asides), 1, asides)
        self.assertIn('class="sidebar"', asides[0])
        for script in sorted((ROOT / 'static').glob('*.js')):
            text = script.read_text(encoding='utf-8')
            self.assertNotIn("createElement('aside')", text, script.name)
            self.assertIsNone(re.search(r'<aside\b', text), script.name)

    def test_duplicate_pair_list_is_a_named_focusable_region(self):
        tag = re.search(r'<div[^>]*id="pair-list"[^>]*>', INDEX).group(0)
        self.assertIn('tabindex="0"', tag)
        self.assertIn('role="region"', tag)
        self.assertRegex(tag, r'aria-label="[^"]+"')

    def test_rendered_documentation_has_no_h1(self):
        import documentation

        for name in documentation.FILES:
            rendered = documentation.render_document(name)['html']
            self.assertNotIn('<h1', rendered, name)


if __name__ == '__main__':
    unittest.main()

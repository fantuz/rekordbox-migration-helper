"""Landmarks, focusable scroll regions and headings (#249)."""

from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parent
INDEX = (ROOT / 'static' / 'index.html').read_text(encoding='utf-8')


class AccessibilityMarkupTests(unittest.TestCase):
    def test_sidebar_has_named_collapsible_toolbars_and_keyboard_guidance(self):
        from lxml import html

        document = html.fromstring(INDEX)
        groups = document.xpath('//nav/section[@data-nav-section]')
        self.assertEqual(len(groups), 7)
        for group in groups:
            with self.subTest(group=group.get('data-nav-section')):
                (title,) = group.xpath('./h2/button')
                (toolbar,) = group.xpath('./div[@role="toolbar"]')
                self.assertEqual(title.get('aria-expanded'), 'true')
                self.assertEqual(title.get('aria-controls'), toolbar.get('id'))
                self.assertEqual(group.get('aria-labelledby'), title.get('id'))
                self.assertEqual(toolbar.get('aria-labelledby'), title.get('id'))
                self.assertEqual(toolbar.get('aria-orientation'), 'vertical')
                hint = document.get_element_by_id(toolbar.get('aria-describedby'))
                self.assertIn('arrow keys', hint.get('data-i18n'))
                self.assertTrue(toolbar.xpath('./button[@data-view]'))
        search = document.get_element_by_id('inventory-search')
        self.assertEqual(search.get('aria-label'), 'Search the media inventory')
        self.assertEqual(search.get('data-i18n-aria'), search.get('aria-label'))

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

    def test_provider_connectors_sit_under_cloud_connections(self):
        # #251: the sidebar groups the two provider connectors under Cloud connections. No destination is
        # removed: each stays a visible button that browser checks and keyboard users reach directly.
        files = re.search(r'<section[^>]*data-nav-section="files".*?</section>', INDEX, re.S).group(0)
        buttons = re.findall(r'<button class="([^"]*)" data-view="([^"]+)"', files)
        views = [view for _, view in buttons]
        self.assertEqual(views[views.index('cloud-connect') :], ['cloud-connect', 'google-drive', 'dropbox'])
        classes = dict((view, set(names.split())) for names, view in buttons)
        self.assertTrue(classes['google-drive'] >= {'nav', 'nav-sub'}, classes['google-drive'])
        self.assertTrue(classes['dropbox'] >= {'nav', 'nav-sub'}, classes['dropbox'])
        self.assertNotIn('nav-sub', classes['cloud-connect'])
        self.assertEqual(len(re.findall(r'class="nav[ "][^>]*data-view=', INDEX)), 28)

    def test_sidebar_notes_and_small_buttons_have_a_12px_floor(self):
        # #251: text shown on every page (sidebar, header notes, small buttons) is at least 12 px. The
        # toolbar's controls keep their size so the toolbar stays one row at 1920 px. Uppercase
        # group captions and eyebrows keep their small caps. Dialogs are left out on purpose: a global
        # floor reflowed the track details dialog so that WebKit kept it open after Discard changes.
        polish = (ROOT / 'static' / 'polish.css').read_text(encoding='utf-8')
        floor = re.search(r'/\* Shared text floor \(#251\)\. \*/\s*([^{}]+)\{font-size:(\d+)px\}', polish)
        self.assertIsNotNone(floor, 'polish.css needs the shared text floor rule')
        selectors = {item.strip() for item in floor.group(1).split(',')}
        self.assertGreaterEqual(int(floor.group(2)), 12)
        required = {
            '.header-information-text #session-cleanup-note',
            '.header-information-text .header-information-scope',
            '.sidebar .sidebar-bottom',
            '.sidebar-bottom p',
            '.sidebar .nav b',
            '.sidebar-size',
            '.sidebar-size select',
            'main .button.small:not(dialog *)',
            'main .text-button:not(dialog *)',
            '.readonly-badge',
            '.dataset-bar',
        }
        self.assertEqual(required - selectors, set())
        self.assertFalse([s for s in selectors if s.startswith(('dialog', '.track-details', '#track-details'))])
        # The one-row toolbar check (check_header_information_ui) needs the toolbar at its own size.
        self.assertFalse(
            [s for s in selectors if s.startswith(('.header-actions', '.theme-control', '.collection-navigation'))]
        )

    def test_rendered_documentation_has_no_h1(self):
        import documentation

        for name in documentation.FILES:
            rendered = documentation.render_document(name)['html']
            self.assertNotIn('<h1', rendered, name)


if __name__ == '__main__':
    unittest.main()

from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import patch

import documentation


class DocumentationIndexTests(unittest.TestCase):
    def test_index_uses_canonical_case_and_stable_order(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root/'docs').mkdir()
            documents = {
                'releasing': ('docs/RELEASING.md', '# Release maintenance\n'),
                'setup': ('docs/SETUP.md', '# macOS setup for DJs\n'),
                'notes': ('docs/NOTES.md', '# AlphaTheta study notes\n'),
                'overview': ('README.md', '# Workbench guide\n'),
                'license': ('LICENSE', 'copyright'),
            }
            paths = {}
            for key, (file, content) in documents.items():
                (root/file).write_text(content, encoding='utf-8')
                paths[key] = file
            with patch.dict(documentation.FILES, paths, clear=True):
                index = documentation.document_index(root)
            with patch.dict(documentation.FILES, dict(reversed(paths.items())), clear=True):
                self.assertEqual(index, documentation.document_index(root))
            self.assertEqual([row['id'] for row in index], ['overview', 'notes', 'setup', 'license', 'releasing'])
            self.assertEqual(index[2]['title'], 'macOS setup for DJs')
            self.assertEqual(index[-1]['section'], 'maintainer')

    def test_shipped_markdown_has_heading_titles_and_all_quick_start_chapters(self):
        from markdown_it import MarkdownIt

        root = documentation.ROOT
        index = documentation.document_index()
        self.assertCountEqual(
            [row['file'] for row in index if row['file'].startswith('docs/')],
            [p.relative_to(root).as_posix() for p in (root/'docs').glob('*.md')
             if not p.name.startswith('.')],
        )
        self.assertEqual(
            [row['id'] for row in index[:8]],
            ['overview', 'interface', 'inputs-and-restore', 'native-collection-views',
             'track-playback', 'cloud-file-health', 'usb-export-integrity', 'health-check'],
        )
        sections = [row['section'] for row in index]
        self.assertEqual(sections, sorted(sections), 'Maintainer chapters must follow guides')
        self.assertEqual(next(row['section'] for row in index if row['id'] == 'releasing'),
                         'maintainer')

        practices = next(row for row in index if row['id'] == 'development-practices')
        self.assertEqual(practices['section'], 'maintainer')
        self.assertEqual(practices['file'], 'docs/development-practices.md')

        parser = MarkdownIt('js-default')
        for row in index:
            if not row['file'].endswith('.md'):
                continue
            with self.subTest(chapter=row['id']):
                tokens = parser.parse((root/row['file']).read_text(encoding='utf-8'))
                heading = next((token.content for previous, token in zip(tokens, tokens[1:])
                                if previous.type == 'heading_open' and previous.tag == 'h1'), None)
                self.assertIsNotNone(heading, 'Bundled Markdown needs a top-level heading')
                self.assertEqual(row['title'], heading)

    def test_security_support_table_matches_current_series(self):
        version = (documentation.ROOT/'VERSION').read_text(encoding='ascii').strip()
        series = '.'.join(version.split('.')[:2])
        supported = (documentation.ROOT/'SECURITY.md').read_text(encoding='utf-8')
        self.assertRegex(supported, rf'(?m)^\| {re.escape(series)}\.x \(latest release\) / main \| Maintained release line \|$')

"""Planned errors carry catalogue keys, so the page can translate them (#196)."""
import json
import re
import unittest
from pathlib import Path

import app as application
from user_message import UserMessage, fields

ROOT = Path(__file__).resolve().parent
CATALOGUE = json.loads((ROOT / 'static' / 'locales.json').read_text(encoding='utf-8'))['messages']
SOURCES = [p for p in ROOT.glob('*.py') if not p.name.startswith('test_')]
# Plain literal ValueError messages that the catalogue does not yet translate. Lower this number when
# one is translated; the test refuses a higher number, so a new message needs its translations.
UNTRANSLATED_LITERAL_ERRORS = 1044
LITERAL_ERROR = re.compile(r"raise ValueError\((['\"])((?:(?!\1).)*)\1\)")
PLACEHOLDER = re.compile(r'\{([a-zA-Z][a-zA-Z0-9_]*)\}')


class UserMessageTests(unittest.TestCase):
    def test_text_and_fields(self):
        error = UserMessage('{count} XML track IDs are absent from the backup. Select a matching pair.', count=3)
        self.assertEqual(str(error), '3 XML track IDs are absent from the backup. Select a matching pair.')
        self.assertEqual(fields(error, 'error'), {'error_key': error.key, 'error_params': {'count': 3}})
        self.assertEqual(fields(ValueError('plain'), 'error'), {})
        with self.assertRaises(TypeError):
            UserMessage('{count} items')

    def test_http_error_and_job_failure_carry_the_key(self):
        error = UserMessage('The source {kind} file has moved or is unavailable. Restore its recorded location.', kind='XML')
        with application.app.test_request_context('/'):
            body, status = application.bad(error)
        self.assertEqual(status, 400)
        self.assertEqual(body.json['error_key'], error.key)
        self.assertEqual(body.json['error_params'], {'kind': 'XML'})
        failure = application.job_failure('Import', error)
        self.assertEqual((failure['message_key'], failure['message_params']), (error.key, {'kind': 'XML'}))
        self.assertNotIn('message_key', application.job_failure('Import', ValueError('Unknown track')))

    def test_every_user_message_key_is_translated_with_matching_placeholders(self):
        problems = []
        for path in SOURCES:
            source = path.read_text(encoding='utf-8')
            names = set(re.findall(r"^([A-Z_]+)\s*=\s*(['\"])(.*)\2\s*$", source, re.M))
            constants = {name: text for name, _, text in names}
            for match in re.finditer(r"UserMessage\(\s*(?:(['\"])((?:(?!\1).)*)\1|([A-Z_]+))", source):
                key = match.group(2) if match.group(2) is not None else constants.get(match.group(3))
                if key is None:
                    continue
                entry = CATALOGUE.get(key)
                if entry is None:
                    problems.append((path.name, key, 'missing'))
                    continue
                for language, text in entry.items():
                    if set(PLACEHOLDER.findall(text)) != set(PLACEHOLDER.findall(key)):
                        problems.append((path.name, key, language))
        self.assertEqual(problems, [])

    def test_server_summary_and_basis_texts_are_translated(self):
        labels = re.search(r'labSummaryLabels=Object\.freeze\(\{(.*?)\}\)',
                           (ROOT / 'static' / 'lab.js').read_text(encoding='utf-8'), re.S).group(1)
        missing = [text for text in re.findall(r":'([^']+)'", labels) if text not in CATALOGUE]
        for name in ('library_intelligence.py', 'history_browser.py'):
            source = (ROOT / name).read_text(encoding='utf-8')
            missing += [m.group(2) for m in re.finditer(r"'basis':\s*(['\"])((?:(?!\1).)*)\1", source)
                        if m.group(2) not in CATALOGUE]
        self.assertEqual(missing, [])

    def test_untranslated_literal_errors_do_not_grow(self):
        untranslated = sum(1 for path in SOURCES
                           for match in LITERAL_ERROR.finditer(path.read_text(encoding='utf-8'))
                           if match.group(2) not in CATALOGUE)
        self.assertLessEqual(untranslated, UNTRANSLATED_LITERAL_ERRORS,
                             'A new ValueError message needs a catalogue entry in every language.')


if __name__ == '__main__':
    unittest.main()

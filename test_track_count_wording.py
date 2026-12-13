"""Track counts use the plural-aware "{count} tracks" message, never a number glued to "tracks" (#197)."""

from pathlib import Path
import re
import unittest

STATIC = Path(__file__).resolve().parent / 'static'
GLUED = re.compile(
    r"""\)\s*\+\s*\(?\s*['"] ['"]\s*\+\s*(?:esc\()?\s*(?:I18n\.t|text|label|t|esc)\(\s*['"]tracks['"]\)"""
)


class TrackCountWordingTests(unittest.TestCase):
    def test_no_number_is_glued_to_a_bare_tracks_word(self):
        found = []
        for script in sorted(STATIC.glob('*.js')):
            for number, line in enumerate(script.read_text(encoding='utf-8').splitlines(), 1):
                if GLUED.search(line):
                    found.append(script.name + ':' + str(number))
        self.assertEqual(found, [])


if __name__ == '__main__':
    unittest.main()

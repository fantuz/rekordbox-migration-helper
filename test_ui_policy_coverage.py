"""Every browser that a packaging tool launches against the app is watched for policy violations."""

from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parent
LAUNCH = re.compile(r'(?:\.(?:chromium|firefox|webkit)|getattr\([^)]*\))\.launch\(')


class BrowserToolPolicyTests(unittest.TestCase):
    def test_every_launched_browser_is_watched(self):
        # The app's pages refuse eval, so a tool without PolicyWatch fails in Playwright's wait_for_function
        # and would pass over an inline handler that the policy silently refused.
        launching = sorted(
            path.name for path in (ROOT / 'packaging').glob('*.py') if LAUNCH.search(path.read_text(encoding='utf-8'))
        )
        self.assertIn('capture_docs_screenshots.py', launching)
        self.assertIn('check_workflow_integrity.py', launching)
        for name in launching:
            text = (ROOT / 'packaging' / name).read_text(encoding='utf-8')
            self.assertIn('from ui_policy import PolicyWatch', text, name)
            self.assertRegex(text, r'PolicyWatch\(browser\)', name)


if __name__ == '__main__':
    unittest.main()

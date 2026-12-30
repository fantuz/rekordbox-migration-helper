"""#217: the Windows build checks the embedded Python against a publisher or pinned digest, or stops."""

from pathlib import Path
import sys
import unittest
from unittest.mock import patch
import urllib.error

sys.path.insert(0, str(Path(__file__).resolve().parent / 'packaging'))
import build_windows  # noqa: E402

PINNED = build_windows.PINNED_RUNTIMES[build_windows.default_python_version()]


def unavailable(*args, **kwargs):
    raise urllib.error.HTTPError('https://www.python.org/x.sigstore', 404, 'Not Found', {}, None)


class RuntimeDigestTests(unittest.TestCase):
    def test_a_pinned_digest_is_enough_when_the_publisher_bundle_is_missing(self):
        with patch('build_windows.urllib.request.urlopen', side_effect=unavailable):
            record = build_windows.runtime_record(
                build_windows.default_python_version(), 'https://example/python.zip', PINNED
            )
        self.assertEqual((record['publisher_digest_checked'], record['pinned_digest_checked']), (False, True))

    def test_a_digest_that_differs_from_the_pinned_one_stops_the_build(self):
        with self.assertRaisesRegex(RuntimeError, 'differs from the pinned digest'):
            build_windows.runtime_record(build_windows.default_python_version(), 'https://example/python.zip', '0' * 64)

    def test_an_unpinned_version_without_a_publisher_digest_stops_the_build(self):
        with patch('build_windows.urllib.request.urlopen', side_effect=unavailable):
            with self.assertRaisesRegex(RuntimeError, 'could not be checked'):
                build_windows.runtime_record('3.99.0', 'https://example/python.zip', 'a' * 64)


if __name__ == '__main__':
    unittest.main()

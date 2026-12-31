"""Verify the Homebrew cask generator without Homebrew or binary downloads."""
from hashlib import sha256
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent
with patch.object(sys, "path", [str(ROOT / "packaging"), *sys.path]):
    from homebrew_cask import DEVELOPER_ID_MARKER, macos_checksums, render_cask, write_cask
    from macho_minos import MINIMUM_MACOS


ARM = "1" * 64
INTEL = "2" * 64
OTHER = "3" * 64


def checksums(version, arm=ARM, intel=INTEL):
    return (
        f"{OTHER}  Library-Workbench-{version}-windows-x64.zip\n"
        f"{intel}  Library-Workbench-{version}-macos-x86_64.zip\n"
        f"{arm}  Library-Workbench-{version}-macos-arm64.zip\n"
    )


class HomebrewCaskTests(unittest.TestCase):
    def test_renders_both_native_downloads_and_the_bundled_app(self):
        version = "1.4.5"
        output = render_cask("v" + version, checksums(version))
        self.assertIn('arch arm: "arm64", intel: "x86_64"', output)
        self.assertIn(f'version "{version}"', output)
        self.assertIn(f'sha256 arm:   "{ARM}",\n         intel: "{INTEL}"', output)
        self.assertIn('/releases/download/v#{version}/Library-Workbench-#{version}-macos-#{arch}.zip', output)
        self.assertIn('app "Library Workbench.app"', output)
        self.assertIn('depends_on macos: ">= :big_sur"', output)
        self.assertNotIn(":no_check", output)
        self.assertNotIn("zap", output)

    def test_macos_requirement_covers_the_newest_architecture_minimum(self):
        # Homebrew names macOS 11 :big_sur; one floor serves both the arm64 and the x86_64 download (#210).
        self.assertEqual(max(MINIMUM_MACOS.values()), (11, 0))
        self.assertEqual(set(MINIMUM_MACOS), {"arm64", "x86_64"})

    def test_requires_distinct_matching_archives_from_the_requested_release(self):
        correct = checksums("1.4.5")
        self.assertEqual(macos_checksums("1.4.5", correct), {"arm64": ARM, "x86_64": INTEL})
        for bad in (
            checksums("1.4.4"),
            checksums("1.4.5", intel=ARM),
            correct.rpartition(f"{ARM}")[0],
            correct + correct.splitlines()[-1] + "\n",
            correct.replace(f"{ARM}  ", "invalid  "),
        ):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    render_cask("1.4.5", bad)
        with self.assertRaises(ValueError):
            render_cask("invalid version", correct)

    def test_writes_deterministic_release_asset_including_preview_versions(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            version = "1.4.5-rc.1"
            manifest = root / "SHA256SUMS"
            target = root / "library-workbench.rb"
            manifest.write_text(checksums(version), encoding="utf-8")
            write_cask(version, manifest, target)
            self.assertEqual(target.read_bytes(), render_cask(version, checksums(version)).encode())

    def test_promoting_an_existing_release_reproduces_its_pinned_signing_mode(self):
        version = "1.4.5"
        manifest = checksums(version)
        for signed in (False, True):
            with self.subTest(signed=signed):
                cask = render_cask(version, manifest, developer_id=signed)
                self.assertEqual(DEVELOPER_ID_MARKER in cask.splitlines(), signed)
                self.assertEqual("ad-hoc" in cask, not signed)
                published = manifest + sha256(cask.encode()).hexdigest() + "  library-workbench.rb\n"
                self.assertEqual(render_cask(version, published), cask)
                with self.assertRaisesRegex(ValueError, "published SHA256SUMS"):
                    render_cask(version, published, developer_id=not signed)
                with self.assertRaisesRegex(ValueError, "published SHA256SUMS"):
                    render_cask(version, published.replace(ARM, OTHER))

    def test_committed_tap_pin_is_generated_for_a_stable_version(self):
        cask = (ROOT / "Casks/library-workbench.rb").read_text(encoding="utf-8")
        version = re.search(r'^  version "([0-9]+\.[0-9]+\.[0-9]+)"$', cask, re.M).group(1)
        arm = re.search(r'^  sha256 arm:   "([0-9a-f]{64})",$', cask, re.M).group(1)
        intel = re.search(r'^         intel: "([0-9a-f]{64})"$', cask, re.M).group(1)
        self.assertEqual(cask, render_cask(version, checksums(version, arm, intel),
                                           developer_id=DEVELOPER_ID_MARKER in cask.splitlines()))


if __name__ == "__main__":
    unittest.main()

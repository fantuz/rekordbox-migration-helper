"""Exercise signing boundaries without macOS, real credentials or Apple services."""

from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import shutil
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile, ZipInfo

import test_release

ROOT = Path(__file__).resolve().parent
with patch.object(sys, "path", [str(ROOT / "packaging"), *sys.path]):
    import check_macos_launch as launch
    import notarized_macos as native
    import sign_macos
    import verify_notarized as verify


class SigningBoundaryTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.app = self.root / launch.BUNDLE_NAME
        self.executable = self.app / launch.EXECUTABLE
        self.executable.parent.mkdir(parents=True)
        self.executable.write_bytes(b"signed")
        self.ticket = self.app / "Contents/CodeResources"
        self.ticket.write_bytes(b"ticket")

    def test_import_and_installation_pin_same_leaf_and_team(self):
        self.assertEqual(sign_macos.TEAM, launch.DEVELOPER_TEAM_ID)
        self.assertEqual(sign_macos.CERT_SHA256, launch.CERTIFICATE_SHA256)
        self.assertEqual(sign_macos.APP, launch.BUNDLE_NAME)

    def test_signature_needs_runtime_timestamp_team_and_leaf(self):
        expected = [
            "TeamIdentifier=" + launch.DEVELOPER_TEAM_ID,
            "Authority=Developer ID Application: Test",
            "CodeDirectory v=20500 size=888 flags=0x10000(runtime)",
            "Timestamp=Jan 1, 2026",
        ]

        def extract(cmd, **options):
            self.assertIn("--extract-certificates", cmd)
            (Path(options["cwd"]) / "codesign0").write_bytes(b"leaf")

        with patch.object(launch.subprocess, "run", side_effect=extract):
            with self.assertRaisesRegex(RuntimeError, "certificate"):
                launch.verify_developer_id(self.app, expected)
            with patch.object(launch, "CERTIFICATE_SHA256", sha256(b"leaf").hexdigest()):
                launch.verify_developer_id(self.app, expected)
                for line in expected:
                    with self.subTest(omit=line), self.assertRaises(RuntimeError):
                        launch.verify_developer_id(self.app, [v for v in expected if v != line])

    def test_gatekeeper_source_must_confirm_notarization(self):
        with patch.object(launch.subprocess, "run") as run:
            run.return_value = subprocess.CompletedProcess([], 0, "accepted\nsource=Developer ID")
            with self.assertRaisesRegex(RuntimeError, "Gatekeeper"):
                launch.verify_notarization(self.app)
            self.assertEqual(run.call_args_list[0].args[0][1:3], ["stapler", "validate"])
            run.return_value = subprocess.CompletedProcess([], 0, "accepted\nsource=Notarized Developer ID\n")
            launch.verify_notarization(self.app)

    def test_ticket_checked_before_launch_and_unchanged_after_exit(self):
        with (
            patch.object(launch, "verify_bundle", return_value="c" * 40),
            patch.object(launch, "_run_launch") as start,
            patch.object(launch, "verify_notarization") as assess,
        ):
            assess.side_effect = RuntimeError("rejected")
            with self.assertRaisesRegex(RuntimeError, "rejected"):
                launch.check_launch(self.app, self.root / "outside", "1.2.3", developer_id=True)
            start.assert_not_called()
            assess.side_effect = None
            start.side_effect = lambda *_a, **_k: self.ticket.write_bytes(b"changed")
            with self.assertRaisesRegex(RuntimeError, "changed"):
                launch.check_launch(self.app, self.root / "outside", "1.2.3", developer_id=True)

    def test_links_remain_inside_the_bundle(self):
        for target, child, accepted in [
            ("../Frameworks/runtime", False, True),
            ("../../inside", False, True),
            ("../../../outside", False, False),
            ("/Applications/Other.app", False, False),
            ("../Frameworks/runtime", True, False),
        ]:
            with self.subTest(target=target, child=child), ZipFile(BytesIO(), "w") as archive:
                link = ZipInfo(launch.BUNDLE_NAME + "/Contents/Resources/alias")
                link.external_attr = (stat.S_IFLNK | 0o777) << 16
                archive.writestr(link, target)
                if child:
                    archive.writestr(link.filename + "/unexpected", b"data")
                if accepted:
                    native.check_layout(archive)
                else:
                    with self.assertRaises(ValueError):
                        native.check_layout(archive)

    def test_finish_cannot_run_with_keychain_or_without_accepted_receipt(self):
        private = self.root / "workbench-apple-keychain"
        private.mkdir()
        staging = self.root / "workbench-signing"
        staging.mkdir()
        with patch.object(native, "package_bundle") as package, patch.object(native, "install_cask") as install:
            with self.assertRaisesRegex(RuntimeError, "cleanup"):
                native.finish(staging, self.root / "result.zip", "1.2.3", "a" * 40)
            private.rmdir()
            with self.assertRaises(FileNotFoundError):
                native.finish(staging, self.root / "result.zip", "1.2.3", "a" * 40)
            package.assert_not_called()
            install.assert_not_called()


class NotarizedSetTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.fx = test_release.ReleaseTests()
        self.fx.setUp()
        self.addCleanup(self.fx.doCleanups)
        self.fx.packages()
        shutil.copytree(self.fx.root, self.root / "validated")
        self.fx.packages(developer_id=True)
        for offset, arch in enumerate(verify.ARCHES):
            folder = self.root / "signed-inputs" / f"notarized-macos-{arch}-attempt-{1 + offset}"
            folder.mkdir(parents=True)
            for path in self.fx.root.glob(f"*-macos-{arch}.*"):
                shutil.copyfile(path, folder / path.name)

    def test_only_two_signed_zip_pairs_are_promoted_from_partial_retries(self):
        rows = verify.assemble(self.root, self.fx.version, self.fx.commit)
        self.assertEqual({row["architecture"] for row in rows}, {"arm64", "x86_64"})
        self.assertEqual(len(list((self.root / "verified-macs").iterdir())), 4)
        for row in rows:
            path = self.root / "verified-macs" / row["archive"]
            native.read_package(path, self.fx.version, self.fx.commit, signed=True)
            self.assertEqual(launch.digest(path), row["archive_sha256"])
            self.assertIn(row["archive_sha256"], (self.root / "release-assets/library-workbench.rb").read_text())
            dev = self.root / "validated" / row["archive"]
            native.read_package(dev, self.fx.version, self.fx.commit)
            with self.assertRaises(ValueError):
                native.read_package(dev, self.fx.version, self.fx.commit, signed=True)
            with self.assertRaisesRegex(ValueError, "commit"):
                native.read_package(dev, self.fx.version, "c" * 40)

    def test_native_preparation_updates_only_staged_manifest_and_instructions(self):
        source = next((self.root / "validated").glob("*-macos-arm64.zip"))
        with ZipFile(source, "a") as archive:
            archive.writestr(launch.BUNDLE_NAME + "/Contents/Resources/START HERE.txt", native.AD_HOC_NOTICE)
        checksum = launch.digest(source)
        source.with_suffix(".sha256").write_text(checksum + "  " + source.name, encoding="utf-8")
        staging = self.root / "workbench-signing"

        def unpack(command, **_):
            with ZipFile(source) as archive:
                archive.extractall(command[-1])  # Synthetic fixture created in this test.

        with (
            patch.object(native.subprocess, "run", side_effect=unpack),
            patch.object(native.subprocess, "check_output", return_value="arm64"),
            patch.object(native, "verify_bundle", return_value="b" * 40),
        ):
            native.prepare(source, staging, self.fx.version, self.fx.commit)
        record = staging / launch.BUNDLE_NAME / native.MANIFEST
        self.assertEqual(json.loads(record.read_text(encoding="utf-8"))["signing"], "Developer ID Application")
        self.assertEqual(record.with_name("START HERE.txt").read_text(encoding="utf-8"), native.SIGNED_NOTICE)
        self.assertEqual(launch.digest(source), checksum)

    def test_duplicate_attempt_blocks_upload(self):
        (self.root / "signed-inputs/notarized-macos-arm64-attempt-3").mkdir()
        with self.assertRaisesRegex(ValueError, "one verified signing attempt"):
            verify.assemble(self.root, self.fx.version, self.fx.commit)
        self.assertFalse((self.root / "verified-macs").exists())

    def test_unrelated_or_unsigned_replacement_blocks_upload(self):
        dev = next((self.root / "validated").glob("*-macos-arm64.zip"))
        signed = next((self.root / "signed-inputs").rglob(dev.name))
        shutil.copyfile(dev, signed)
        shutil.copyfile(dev.with_suffix(".sha256"), signed.with_suffix(".sha256"))
        with self.assertRaisesRegex(ValueError, "manifest"):
            verify.assemble(self.root, self.fx.version, self.fx.commit)
        self.assertFalse((self.root / "verified-macs").exists())


if __name__ == "__main__":
    unittest.main()

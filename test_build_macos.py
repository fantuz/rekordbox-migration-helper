"""Portable regressions for the macOS build command and verification order."""

from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parent / "packaging"))
import build_macos


class MacBundleTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.app = self.root / build_macos.BUNDLE_NAME
        self.executable = self.app / build_macos.EXECUTABLE
        self.executable.parent.mkdir(parents=True)
        self.executable.write_bytes(b"PyInstaller launcher")
        self.seal = self.app / "Contents/_CodeSignature/CodeResources"
        self.seal.parent.mkdir()
        self.seal.write_bytes(b"resource seal")
        self.headers = {
            "CFBundleIdentifier": build_macos.BUNDLE_IDENTIFIER,
            "CFBundleExecutable": build_macos.APP_NAME,
            "NSHighResolutionCapable": True,
        }
        self.cdhash = "ab" * 20
        self.manifest = {"version": "1.2.3-rc.1", "commit": "c" * 40, "macos_build": "15.7.1"}
        self.destination = self.root / "workbench-macos.zip"

    def test_outer_bundle_is_sealed_after_plist_and_preserves_nested_code(self):
        nested = self.app / "Contents/Frameworks/library.dylib"
        nested.parent.mkdir()
        nested.write_bytes(b"signed nested code")
        commands = []

        def run(args, **kwargs):
            commands.append(args)
            self.assertTrue(kwargs["check"])
            if args[:3] == ["/usr/bin/plutil", "-convert", "json"]:
                return subprocess.CompletedProcess(args, 0, stdout=json.dumps(self.headers).encode())
            if args[:3] == ["/usr/bin/plutil", "-convert", "xml1"]:
                values = json.loads(kwargs["input"])
                self.assertEqual(values, {
                    **self.headers, "CFBundleShortVersionString": "1.2.3", "CFBundleVersion": "1.2.3",
                })
            if args[:3] == ["/usr/bin/codesign", "--force", "--sign"]:
                self.assertEqual(args[3:], ["-", "--timestamp=none", str(self.app)])
                self.executable.write_bytes(b"final signed launcher")
            if args[1] == "--display":
                return subprocess.CompletedProcess(
                    args, 0, stdout=f"Identifier={build_macos.BUNDLE_IDENTIFIER}\nSignature=adhoc\nCDHash={self.cdhash}",
                )
            return subprocess.CompletedProcess(args, 0)

        with patch.object(build_macos.subprocess, "run", side_effect=run):
            identity = build_macos.seal_bundle(self.app, "arm64", self.manifest)
        self.assertEqual([args[1] for args in commands],
                         ["-convert", "-convert", "-lint", "--force", "--verify", "--display"])
        self.assertIn("--deep", commands[-2])
        self.assertIn("--strict", commands[-2])
        self.assertEqual(nested.read_bytes(), b"signed nested code")
        self.assertEqual(identity["executable"], build_macos.BUNDLE_NAME + "/" + build_macos.EXECUTABLE)
        self.assertEqual(identity["executable_sha256"], sha256(b"final signed launcher").hexdigest())
        self.assertEqual(identity["cdhash"], self.cdhash)
        self.assertEqual(identity["version"], self.manifest["version"])
        self.assertEqual(identity["macos_version"], self.manifest["macos_build"])
        self.assertFalse((self.app / build_macos.IDENTITY_NAME).exists())

    def test_missing_or_non_adhoc_signature_fails(self):
        self.seal.unlink()
        with patch.object(build_macos.subprocess, "run") as run:
            with self.assertRaisesRegex(RuntimeError, "resource seal"):
                build_macos.verify_bundle(self.app)
            run.assert_not_called()
        self.seal.touch()
        for output, message in (
            (f"Identifier={build_macos.BUNDLE_IDENTIFIER}\nSignature=Developer ID\nCDHash={self.cdhash}",
             "ad-hoc"),
            (f"Identifier={build_macos.BUNDLE_IDENTIFIER}\nSignature=adhoc\nCDHash=bad", "CDHash"),
        ):
            with self.subTest(message=message), patch.object(
                build_macos.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, stdout=output)
            ):
                with self.assertRaisesRegex(RuntimeError, message):
                    build_macos.verify_bundle(self.app)

    def run_archive_fixture(self, *, corrupt=False):
        operations = []
        identity = {"cdhash": self.cdhash, "executable_sha256": build_macos.digest(self.executable)}

        def run(args, **kwargs):
            self.assertTrue(kwargs["check"])
            if args[0] == "/usr/bin/ditto":
                operations.append(args[1])
                if args[1] == "-c":
                    payload, target = map(Path, args[-2:])
                    with ZipFile(target, "w") as archive:
                        for path in payload.rglob("*"):
                            if path.is_file():
                                archive.write(path, path.relative_to(payload).as_posix())
                else:
                    source, output = map(Path, args[-2:])
                    with ZipFile(source) as archive:
                        archive.extractall(output)  # Contains only the synthetic siblings created above.
                    if corrupt:
                        (output / build_macos.BUNDLE_NAME / build_macos.EXECUTABLE).write_bytes(b"changed")
            else:
                operations.append(args[1])
                self.assertEqual(args[1], "--smoke-test")
                self.assertEqual(Path(args[0]).read_bytes(), self.executable.read_bytes())
                self.assertNotIn("PYTHONPATH", kwargs["env"])
                self.assertFalse(self.destination.exists())
            return subprocess.CompletedProcess(args, 0)

        def verify(path):
            operations.append("verify")
            self.assertTrue((path / "Contents/Info.plist").is_file())
            self.assertTrue(path.parent.name == "extracted")
            return self.cdhash

        (self.app / "Contents/Info.plist").touch()
        with patch.object(build_macos.subprocess, "run", side_effect=run), patch.object(
            build_macos, "verify_bundle", side_effect=verify
        ), patch.dict(os.environ, {"PYTHONPATH": "outside"}):
            if corrupt:
                with self.assertRaisesRegex(RuntimeError, "signed identity"):
                    build_macos.package_bundle(self.app, self.destination, identity)
            else:
                build_macos.package_bundle(self.app, self.destination, identity)
        self.assertTrue(self.executable.is_file())
        return operations

    def test_archive_is_verified_and_runs_extracted_launcher_before_publication(self):
        self.assertEqual(self.run_archive_fixture(), ["-c", "-x", "verify", "--smoke-test"])
        with ZipFile(self.destination) as archive:
            self.assertIn(build_macos.IDENTITY_NAME, archive.namelist())
            self.assertIn(build_macos.BUNDLE_NAME + "/" + build_macos.EXECUTABLE, archive.namelist())
        expected = f"{build_macos.digest(self.destination)}  {self.destination.name}\n"
        self.assertEqual(self.destination.with_suffix(".sha256").read_text(encoding="utf-8"), expected)

    def test_corrupt_extraction_is_neither_executed_nor_published(self):
        self.assertEqual(self.run_archive_fixture(corrupt=True), ["-c", "-x", "verify"])
        self.assertFalse(self.destination.exists())
        self.assertFalse(self.destination.with_suffix(".sha256").exists())


if __name__ == "__main__":
    unittest.main()

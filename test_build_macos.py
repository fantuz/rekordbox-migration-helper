"""Portable regressions for the macOS build command and verification order."""

from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parent / "packaging"))
import build_macos
import check_macos_launch


class IntelRuntimePolicyTests(unittest.TestCase):
    def setUp(self):
        self.runtime = {"architecture": "x86_64", "implementation": "CPython",
                        "python": "3.13.17", "openssl": "OpenSSL 3.5.9 29 Sep 2026"}

    def test_intel_bridge_rejects_wrong_interpreter_architecture_and_lts(self):
        build_macos.require_intel_runtime(self.runtime, "Build interpreter")
        for overrides, expected in (
            ({"architecture": "arm64"}, "x86_64 CPython 3.13.17"),
            ({"implementation": "PyPy"}, "x86_64 CPython 3.13.17"),
            ({"python": "3.13.15"}, "x86_64 CPython 3.13.17"),
            ({"python": "3.13.18"}, "x86_64 CPython 3.13.17"),
            ({"openssl": "OpenSSL 3.0.21 1 Aug 2026"}, "OpenSSL 3.5.9"),
            ({"openssl": "OpenSSL 3.5.8 25 Aug 2026"}, "OpenSSL 3.5.9"),
            ({"openssl": "OpenSSL 3.5.9-dev 1 Sep 2026"}, "OpenSSL 3.5.9"),
            ({"openssl": None}, "OpenSSL 3.5.9"),
        ):
            with self.subTest(overrides=overrides), self.assertRaisesRegex(RuntimeError, expected):
                build_macos.require_intel_runtime({**self.runtime, **overrides}, "Build interpreter")

    def test_frozen_evidence_must_exist_and_match_the_build(self):
        build_macos.require_matching_intel_frozen_runtime(self.runtime, dict(self.runtime))
        with self.assertRaisesRegex(RuntimeError, "did not report"):
            build_macos.require_matching_intel_frozen_runtime(self.runtime, None)
        later = {**self.runtime, "openssl": "OpenSSL 3.5.10 1 Dec 2026"}
        build_macos.require_intel_runtime(later, "Build interpreter")
        with self.assertRaisesRegex(RuntimeError, "differs from the checked build interpreter"):
            build_macos.require_matching_intel_frozen_runtime(self.runtime, later)
        with self.assertRaisesRegex(RuntimeError, "OpenSSL 3.5.9"):
            build_macos.require_matching_intel_frozen_runtime(self.runtime, {**self.runtime, "openssl": "OpenSSL 3.0.21"})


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
                    "LSMinimumSystemVersion": "11.0",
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

    def test_info_plist_declares_the_minimum_macos_of_each_architecture(self):
        # Finder refuses to open the app on an older macOS instead of letting it quit silently (#210).
        for architecture, minimum in (("arm64", "11.0"), ("x86_64", "10.13")):
            written = []

            def run(args, **kwargs):
                if args[:3] == ["/usr/bin/plutil", "-convert", "json"]:
                    return subprocess.CompletedProcess(args, 0, stdout=json.dumps(self.headers).encode())
                if args[:3] == ["/usr/bin/plutil", "-convert", "xml1"]:
                    written.append(json.loads(kwargs["input"]))
                return subprocess.CompletedProcess(args, 0)

            with self.subTest(architecture=architecture), patch.object(build_macos.subprocess, "run", side_effect=run):
                build_macos.prepare_plist(self.app, "1.2.3", architecture)
                self.assertEqual(written[0]["LSMinimumSystemVersion"], minimum)

    def test_numpy_is_reinstalled_from_the_wheel_for_the_oldest_supported_macos(self):
        # pip on a current runner picks wheels that need macOS 14; the build installs the 11.0/10.13 ones.
        python = f"{sys.version_info.major}{sys.version_info.minor}"
        for architecture, tag in (("arm64", "macosx_11_0_arm64"), ("x86_64", "macosx_10_13_x86_64")):
            commands = []
            wheel_tag = tag

            def run(args, **kwargs):
                self.assertTrue(kwargs["check"])
                commands.append(args)
                if args[3] == "download":
                    folder = Path(args[args.index("--dest") + 1])
                    (folder / f"numpy-2.5.5-cp{python}-cp{python}-{wheel_tag}.whl").write_bytes(b"wheel")
                return subprocess.CompletedProcess(args, 0)

            class Installed:
                version = "2.5.5"

                def read_text(self, name):
                    return f"Wheel-Version: 1.0\nTag: cp{python}-cp{python}-{wheel_tag}\n"

            with self.subTest(architecture=architecture), \
                 patch.object(build_macos.subprocess, "run", side_effect=run), \
                 patch.object(build_macos.importlib.metadata, "version", return_value="2.5.5"), \
                 patch.object(build_macos.importlib.metadata, "distribution", return_value=Installed()):
                build_macos.install_portable_numpy(architecture)
                download, install = commands
                self.assertEqual(download[download.index("--platform") + 1], tag)
                self.assertIn("--only-binary=:all:", download)
                self.assertIn("--no-deps", download)
                self.assertEqual(download[-1], "numpy==2.5.5")
                self.assertEqual(install[3], "install")
                self.assertIn("--force-reinstall", install)
                self.assertIn("--no-index", install)
                self.assertTrue(install[-1].endswith(f"-{tag}.whl"))
                # A wheel for a newer macOS is refused rather than bundled.
                wheel_tag = tag.replace("_11_0_", "_14_0_").replace("_10_13_", "_14_0_")
                commands.clear()
                with self.assertRaisesRegex(RuntimeError, "Expected one NumPy 2.5.5 wheel"):
                    build_macos.install_portable_numpy(architecture)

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

    def run_archive_fixture(self, *, corrupt=False, changes_on_launch=False):
        operations = []
        identity = {"cdhash": self.cdhash, "executable_sha256": build_macos.digest(self.executable),
                    "bundle_identifier": build_macos.BUNDLE_IDENTIFIER, "version": self.manifest["version"]}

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
            return subprocess.CompletedProcess(args, 0)

        def verify(path):
            operations.append("verify")
            self.assertTrue((path / "Contents/Info.plist").is_file())
            self.assertTrue(path.parent.name == "extracted")
            return self.cdhash

        def launch(app, scratch, version, *, launch_services):
            self.assertTrue(launch_services)
            operations.append("launch")
            self.assertEqual(version, identity["version"])
            self.assertFalse(scratch.is_relative_to(app))
            self.assertEqual((app / build_macos.EXECUTABLE).read_bytes(), self.executable.read_bytes())
            self.assertFalse(self.destination.exists())
            if changes_on_launch:
                (app / build_macos.EXECUTABLE).write_bytes(b"changed after startup")

        (self.app / "Contents/Info.plist").touch()
        with patch.object(build_macos.subprocess, "run", side_effect=run), patch.object(
            check_macos_launch, "verify_bundle", side_effect=verify
        ), patch.object(check_macos_launch, "_run_launch", side_effect=launch):
            if corrupt:
                with self.assertRaisesRegex(RuntimeError, "signed identity"):
                    build_macos.package_bundle(self.app, self.destination, identity)
            elif changes_on_launch:
                with self.assertRaisesRegex(RuntimeError, "changed during normal startup"):
                    build_macos.package_bundle(self.app, self.destination, identity)
            else:
                build_macos.package_bundle(self.app, self.destination, identity)
        self.assertTrue(self.executable.is_file())
        return operations

    def test_archive_is_verified_and_runs_extracted_launcher_before_publication(self):
        self.assertEqual(self.run_archive_fixture(), ["-c", "-x", "verify", "launch", "verify"])
        with ZipFile(self.destination) as archive:
            self.assertIn(build_macos.IDENTITY_NAME, archive.namelist())
            self.assertIn(build_macos.BUNDLE_NAME + "/" + build_macos.EXECUTABLE, archive.namelist())
        expected = f"{build_macos.digest(self.destination)}  {self.destination.name}\n"
        self.assertEqual(self.destination.with_suffix(".sha256").read_text(encoding="utf-8"), expected)

    def test_corrupt_extraction_is_neither_executed_nor_published(self):
        self.assertEqual(self.run_archive_fixture(corrupt=True), ["-c", "-x", "verify"])
        self.assertFalse(self.destination.exists())
        self.assertFalse(self.destination.with_suffix(".sha256").exists())

    def test_runtime_mutation_blocks_publication_even_if_cdhash_matches(self):
        self.assertEqual(self.run_archive_fixture(changes_on_launch=True), ["-c", "-x", "verify", "launch", "verify"])
        self.assertFalse(self.destination.exists())
        self.assertFalse(self.destination.with_suffix(".sha256").exists())

    def test_launch_modes_use_an_external_workspace_and_authenticated_stop(self):
        for launch_services in (True, False):
            with self.subTest(launch_services=launch_services):
                self.check_full_startup(launch_services)

    def check_full_startup(self, launch_services):
        scratch = self.root / ("open" if launch_services else "direct")
        data = scratch / "workspace"
        marker = data / "instance.json"
        requests = []
        base = "http://127.0.0.1:49321"

        class Process:
            def poll(self):
                return None

            def wait(self, timeout):
                return 0

        def open_app(args, **options):
            if launch_services:
                self.assertEqual(args[:4], ("/usr/bin/open", "-n", "-g", "-W"))
                self.assertEqual(args[-5:], (str(self.app), "--args", "--no-browser", "--port", "0"))
                self.assertIn("LIBRARY_WORKBENCH_DATA_DIR=" + str(data), args)
            else:
                self.assertEqual(args, (str(self.app / build_macos.EXECUTABLE), "--no-browser", "--port", "0"))
            self.assertEqual(options["env"]["LIBRARY_WORKBENCH_DATA_DIR"], str(data))
            self.assertEqual(options["cwd"], scratch)
            data.mkdir()
            marker.write_text(json.dumps({"url": base, "pid": 1234}), encoding="utf-8")
            return Process()

        def request(_opener, url, path, token=None):
            self.assertEqual(url, base)
            requests.append(path)
            if path == "/api/status":
                return json.dumps({"app_id": "library-workbench", "version": self.manifest["version"],
                                   "desktop": True, "token": "synthetic-token"}).encode()
            if path == "/":
                return b"<title>Library Workbench</title>"
            if path == "/api/workspace":
                return json.dumps({"root": str(data.resolve())}).encode()
            if path == "/api/journeys":
                (data / "workbench-sidecar.sqlite3").touch()
            if path == "/api/desktop/stop":
                self.assertEqual(token, "synthetic-token")
                marker.unlink()
                (data / "cleanup-last.json").write_text('{"phase":"complete"}', encoding="utf-8")
            return b"{}"

        with patch.object(check_macos_launch.subprocess, "Popen", side_effect=open_app), patch.object(
            check_macos_launch, "_loopback_request", side_effect=request
        ):
            check_macos_launch._run_launch(self.app, scratch, self.manifest["version"], launch_services=launch_services)
        self.assertEqual(requests, ["/api/status", "/", "/api/workspace", "/api/journeys", "/api/desktop/stop"])


if __name__ == "__main__":
    unittest.main()

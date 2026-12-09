"""Build-time copying and archive placement of third-party license notices."""
from base64 import urlsafe_b64encode
from hashlib import sha256
from importlib import metadata
import json
from pathlib import Path
import sys
import tarfile
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent / "packaging"))
import build_linux
import build_macos
import license_inventory


class LicenseInventoryTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.work = Path(temporary.name)
        self.runtime = self.work / "LICENSE.txt"
        self.runtime.write_bytes(b"original CPython source notice\r\n")
        self.site = self.work / "site-packages"
        self.site.mkdir()
        self.destination = self.work / "licenses"

    def record(self, name, version, *, files, declared=()):
        dist_info = self.site / f"{name}-{version}.dist-info"
        dist_info.mkdir()
        (dist_info / "METADATA").write_text(
            "Metadata-Version: 2.4\n"
            f"Name: {name}\nVersion: {version}\n"
            + "".join(f"License-File: {item}\n" for item in declared),
            encoding="utf-8",
        )
        entries = []
        for p, data in files:
            path = self.site / p
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            digest = urlsafe_b64encode(sha256(data).digest()).decode("ascii").rstrip("=")
            entries.append(f"{p},sha256={digest},{len(data)}\n")
        (dist_info / "RECORD").write_text("".join(entries), encoding="utf-8")
        return metadata.PathDistribution(dist_info)

    def write(self, distributions, required):
        return license_inventory.write_license_inventory(
            self.destination, python_license=self.runtime,
            distributions=distributions, required=required,
        )

    def test_copies_exact_pep639_nested_and_legacy_notices_not_code(self):
        modern = "Current_Box-2.0.dist-info/licenses/"
        legacy = "legacy-1.0.dist-info/"
        first = self.record(
            "Current_Box", "2.0", declared=["LICENSE", "vendor/CUSTOM"],
            files=[(modern + "LICENSE", b"cp1252 notice with \xe9\r\n"),
                   (modern + "vendor/CUSTOM", b"vendor notice\n"),
                   ("currentbox/license.py", b"pass\n")],
        )
        second = self.record("legacy", "1.0", files=[(legacy + "COPYING.txt", b"legacy notice")])
        reference = self.write([second, first], {"current-box", "legacy"})
        index = self.destination / "INDEX.json"
        self.assertEqual(sha256(index.read_bytes()).hexdigest(), reference["sha256"])
        report = json.loads(index.read_bytes())
        entries = report["distributions"]
        self.assertEqual([row["name"] for row in entries], ["Current_Box", "legacy"])
        expected = [(report["cpython_license"], self.runtime.read_bytes()),
                    (entries[0]["notices"][0], b"cp1252 notice with \xe9\r\n"),
                    (entries[0]["notices"][1], b"vendor notice\n"),
                    (entries[1]["notices"][0], b"legacy notice")]
        for row, exact in expected:
            self.assertEqual((self.destination / row["path"]).read_bytes(), exact)
            self.assertEqual(row["sha256"], sha256(exact).hexdigest())
        self.assertEqual(len(entries[0]["notices"]), 2)

    def test_missing_distribution_or_required_legacy_notice_fails_entire_inventory(self):
        installed = self.record("present", "1.0", files=[("present/code.py", b"pass")])
        with self.assertRaisesRegex(RuntimeError, "missing, present"):
            self.write([installed], {"missing", "present"})
        self.assertFalse(self.destination.exists())

    def test_missing_declared_notice_cannot_be_satisfied_by_another_notice(self):
        installed = self.record(
            "demo", "2.0", declared=["not-provided"],
            files=[("demo-2.0.dist-info/licenses/LICENSE", b"some notice")],
        )
        with self.assertRaisesRegex(RuntimeError, "uninstalled declared license files"):
            self.write([installed], {"demo"})
        self.assertFalse(self.destination.exists())

    def test_modified_or_nonlocal_notice_is_not_published(self):
        name = "demo-2.0.dist-info/licenses/LICENSE"
        installed = self.record("demo", "2.0", files=[(name, b"authentic bytes")])
        target = self.site / name
        target.write_bytes(b"changed bytes")
        with self.assertRaisesRegex(RuntimeError, "does not match the wheel"):
            self.write([installed], {"demo"})
        target.unlink()
        try:
            target.symlink_to(self.runtime)
        except (NotImplementedError, OSError):
            self.skipTest("Creating symbolic links is unavailable on this runner")
        with self.assertRaisesRegex(RuntimeError, "not a local regular file"):
            self.write([installed], {"demo"})
        self.assertFalse(self.destination.exists())

    def test_linux_archive_places_notices_beside_launcher(self):
        demo = "demo-1.0.dist-info/LICENSE.txt"
        distribution = self.record("demo", "1.0", files=[(demo, b"legacy notice")])
        folder = self.work / "dist/Library Workbench"
        folder.mkdir(parents=True)
        (folder / "Library Workbench").write_bytes(b"launcher")
        inventory = license_inventory.write_license_inventory(
            folder / "licenses", python_license=self.runtime,
            distributions=[distribution], required={"demo"},
        )
        archive = build_linux.pack(folder, self.work / "releases", "0.0.1")
        with tarfile.open(archive) as bundle:
            index = bundle.extractfile("Library Workbench/" + inventory["index"]).read()
            self.assertEqual(sha256(index).hexdigest(), inventory["sha256"])
            report = json.loads(index)
            for entry in [report["cpython_license"], *report["distributions"][0]["notices"]]:
                exact = bundle.extractfile("Library Workbench/licenses/" + entry["path"]).read()
                self.assertEqual(sha256(exact).hexdigest(), entry["sha256"])


    def test_macos_inventory_is_inside_app_and_written_before_final_seal(self):
        demo = "demo-1.0.dist-info/licenses/LICENSE.txt"
        distribution = self.record("demo", "1.0", files=[(demo, b"upstream notice")])
        app = self.work / ".build/macos/x86_64/dist" / build_macos.BUNDLE_NAME
        resources = app / "Contents/Resources"
        resources.mkdir(parents=True)
        sequence = []
        intel_runtime = {
            "architecture": "x86_64",
            "implementation": "CPython",
            "python": "3.13.17",
            "openssl": "OpenSSL 3.5.9 29 Sep 2026",
        }

        def run(args, **_):
            if "--report" in args:
                sequence.append("runtime check")
                report = {"macos_frozen_runtime": intel_runtime}
                Path(args[args.index("--report") + 1]).write_text(json.dumps(report), encoding="utf-8")

        def copy_into(destination):
            sequence.append("copy notices")
            self.assertEqual(destination, resources / "licenses")
            return license_inventory.write_license_inventory(
                destination, python_license=self.runtime,
                distributions=[distribution], required={"demo"},
            )

        def seal(target, arch, manifest):
            sequence.append("seal")
            self.assertEqual((target, arch), (app, "x86_64"))
            inventory = manifest["python_license_inventory"]
            index = (resources / inventory["index"]).read_bytes()
            self.assertEqual(sha256(index).hexdigest(), inventory["sha256"])
            self.assertEqual(manifest["openssl_build"], intel_runtime["openssl"])
            self.assertEqual(manifest["runtime_validation"]["macos_frozen_runtime"], intel_runtime)
            self.assertEqual(manifest["macos_minimum"], "10.13")
            self.assertEqual(json.loads((resources / "BUILD-MANIFEST.json").read_bytes()), manifest)
            return {"fixture": "sealed"}

        with patch.object(build_macos, "ROOT", self.work), \
             patch.object(build_macos.sys, "platform", "darwin"), \
             patch.object(build_macos.platform, "machine", return_value="x86_64"), \
             patch.object(build_macos.platform, "mac_ver", return_value=("15.8", (), "")), \
             patch.object(build_macos.platform, "python_implementation", return_value=intel_runtime["implementation"]), \
             patch.object(build_macos.platform, "python_version", return_value=intel_runtime["python"]), \
             patch.object(build_macos.ssl, "OPENSSL_VERSION", intel_runtime["openssl"]), \
             patch.dict(build_macos.os.environ, {"LIBRARY_WORKBENCH_EXPECTED_ARCH": "x86_64"}), \
             patch.object(build_macos, "install_portable_numpy"), \
             patch.object(build_macos, "check_bundle", return_value=((10, 13), 1)), \
             patch.object(build_macos, "verify_bundle"), \
             patch.object(build_macos.subprocess, "run", side_effect=run), \
             patch.object(build_macos.importlib.metadata, "distributions", return_value=[distribution]), \
             patch.object(build_macos, "write_license_inventory", side_effect=copy_into), \
             patch.object(build_macos, "seal_bundle", side_effect=seal), \
             patch.object(build_macos, "package_bundle") as pack:
            build_macos.main()
        self.assertEqual(sequence, ["runtime check", "copy notices", "seal"])
        self.assertEqual(pack.call_args.args[2], {"fixture": "sealed"})


if __name__ == "__main__":
    unittest.main()

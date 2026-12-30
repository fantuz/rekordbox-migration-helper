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
            "python": build_macos.INTEL_PYTHON,
            "openssl": "OpenSSL 3.5.9 29 Sep 2026",
        }

        def run(args, **_):
            if "--report" in args:
                sequence.append("runtime check")
                report = {"macos_frozen_runtime": intel_runtime}
                Path(args[args.index("--report") + 1]).write_text(json.dumps(report), encoding="utf-8")

        def copy_into(destination, bundle=None):
            sequence.append("copy notices")
            self.assertEqual(destination, resources / "licenses")
            self.assertEqual(bundle, app)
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
            self.assertEqual(manifest["macos_minimum"], "10.15")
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



class NativeNoticeTests(unittest.TestCase):
    """#218: native libraries in the packages carry their licence texts."""

    # Shared libraries in the 1.9.0 Linux and macOS packages, outside Python extension modules.
    LINUX_190 = ["_internal/libbz2.so.1", "_internal/libcrypto.so.1.1", "_internal/libffi.so.6",
                 "_internal/libgcc_s.so.1", "_internal/liblzma.so.5", "_internal/libpython3.13.so.1.0",
                 "_internal/numpy.libs/libscipy_openblas64_-4b78795a.so", "_internal/libsqlite3.so",
                 "_internal/libssl.so.1.1", "_internal/libstdc++.so.6", "_internal/libz.so.1",
                 "_internal/lxml/etree.cpython-313-x86_64-linux-gnu.so",
                 "_internal/cryptography/hazmat/bindings/_rust.abi3.so"]
    MACOS_190 = ["Contents/Frameworks/libcrypto.3.dylib", "Contents/Frameworks/libssl.3.dylib",
                 "Contents/Frameworks/libncurses.6.dylib", "Contents/Frameworks/numpy/.dylibs/libscipy_openblas64_.dylib",
                 "Contents/Frameworks/lib-dynload/_ssl.cpython-313-darwin.so"]

    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.destination = Path(temporary.name) / "licenses"

    def test_each_bundled_library_maps_to_a_component_with_its_texts(self):
        found = license_inventory.native_components(self.LINUX_190)
        self.assertEqual(set(found), {"sqlcipher", "openssl-3", "sqlite", "openssl-1.1.1", "libffi", "bzip2", "xz",
                                      "zlib", "gcc-runtime", "cpython", "numpy"})
        self.assertEqual(found["openssl-1.1.1"], ["_internal/libcrypto.so.1.1", "_internal/libssl.so.1.1"])
        self.assertEqual(found["sqlcipher"], [])  # built into sqlcipher3 on every platform
        self.assertEqual(set(license_inventory.native_components(self.MACOS_190)),
                         {"sqlcipher", "openssl-3", "sqlite", "ncurses", "numpy"})

    def test_an_uncatalogued_shared_library_stops_the_build(self):
        with self.assertRaisesRegex(RuntimeError, "libunknown.so.2"):
            license_inventory.native_components([*self.LINUX_190, "_internal/libunknown.so.2"])

    def test_mac_zstd_framework_and_resource_share_one_verbatim_notice(self):
        paths = ["Contents/Frameworks/libzstd.1.dylib", "Contents/Resources/libzstd.1.dylib"]
        entries = license_inventory.write_native_inventory(self.destination, [*self.MACOS_190, *paths])
        record, = [row for row in entries if row["component"] == "zstd"]
        self.assertEqual(record["libraries"], paths)
        self.assertEqual(record["license"], "BSD-3-Clause")
        notice, = record["notices"]
        data = (self.destination / notice["path"]).read_bytes()
        self.assertEqual(sha256(data).hexdigest(), "7055266497633c9025b777c78eb7235af13922117480ed5c674677adc381c9d8")
        with self.assertRaisesRegex(RuntimeError, "libzstd.2.dylib"):
            license_inventory.native_components(["Contents/Frameworks/libzstd.2.dylib"])

    def test_the_texts_are_copied_verbatim_and_indexed(self):
        entries = license_inventory.write_native_inventory(self.destination, self.LINUX_190)
        index = json.loads((self.destination / "INDEX.json").read_bytes())
        self.assertEqual(index["native_components"], entries)
        catalogue = license_inventory.NATIVE_LICENSES
        rows = {row["component"]: row for row in entries}
        self.assertEqual([n["path"] for n in rows["sqlcipher"]["notices"]], ["native/sqlcipher/SQLCipher-LICENSE.md"])
        self.assertEqual(len(rows["gcc-runtime"]["notices"]), 2)
        for row in entries:
            for notice in row["notices"]:
                exact = (catalogue / Path(notice["path"]).name).read_bytes()
                self.assertEqual((self.destination / notice["path"]).read_bytes(), exact)
                self.assertEqual(notice["sha256"], sha256(exact).hexdigest())
        self.assertEqual(rows["cpython"]["covered_by"], "cpython/LICENSE.txt")

    def test_the_python_inventory_also_lists_the_native_components(self):
        work = self.destination.parent
        runtime = work / "LICENSE.txt"
        runtime.write_bytes(b"CPython notice")
        bundle = work / "bundle"
        (bundle / "_internal").mkdir(parents=True)
        (bundle / "_internal/libssl.so.1.1").write_bytes(b"\x7fELF")
        license_inventory.write_license_inventory(bundle / "licenses", python_license=runtime, distributions=[],
                                                  required=set(), bundle=bundle)
        index = json.loads((bundle / "licenses/INDEX.json").read_bytes())
        components = {row["component"]: row["libraries"] for row in index["native_components"]}
        self.assertEqual(components["openssl-1.1.1"], ["_internal/libssl.so.1.1"])
        self.assertIn("sqlcipher", components)

    def test_every_catalogued_text_exists_and_the_notices_file_names_each_component(self):
        catalogue = json.loads((license_inventory.NATIVE_LICENSES / "components.json").read_bytes())
        notices = (Path(__file__).resolve().parent / "THIRD-PARTY-NOTICES.txt").read_text(encoding="utf-8")
        for key, component in catalogue["components"].items():
            with self.subTest(component=key):
                for name in component["files"]:
                    self.assertTrue((license_inventory.NATIVE_LICENSES / name).read_bytes().strip())
                self.assertIn(component["license"], notices)

class VendoredSourceTests(unittest.TestCase):
    """Code copied from other projects carries its licence into every package and into the notices file."""

    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.destination = Path(temporary.name) / "licenses"
        self.catalogue = json.loads((license_inventory.VENDORED_LICENSES / "sources.json").read_bytes())

    def test_both_inventories_copy_the_vendored_texts_verbatim(self):
        entries = license_inventory.write_native_inventory(self.destination)
        index = json.loads((self.destination / "INDEX.json").read_bytes())
        self.assertEqual(index["native_components"], entries)
        rows = {row["source"]: row for row in index["vendored_sources"]}
        self.assertEqual(set(rows), {"rekordbox-beatgrid-reconstruction", "madmom"})
        self.assertEqual(rows["madmom"]["license"], "BSD-3-Clause")
        self.assertEqual(rows["rekordbox-beatgrid-reconstruction"]["license"], "MIT")
        for row in rows.values():
            for notice in row["notices"]:
                exact = (license_inventory.VENDORED_LICENSES / Path(notice["path"]).name).read_bytes()
                self.assertTrue(notice["path"].startswith("vendored/" + row["source"] + "/"))
                self.assertEqual((self.destination / notice["path"]).read_bytes(), exact)
                self.assertEqual(notice["sha256"], sha256(exact).hexdigest())
        work = self.destination.parent / "full"
        runtime = work / "LICENSE.txt"
        work.mkdir()
        runtime.write_bytes(b"CPython notice")
        license_inventory.write_license_inventory(work / "licenses", python_license=runtime, distributions=[],
                                                  required=set(), bundle=None)
        index = json.loads((work / "licenses/INDEX.json").read_bytes())
        self.assertEqual({row["source"] for row in index["vendored_sources"]}, set(rows))

    def test_the_texts_name_their_copyright_holders(self):
        folder = license_inventory.VENDORED_LICENSES
        self.assertIn("Copyright (c) 2026 Jens Berlips", (folder / "rekordbox-beatgrid-reconstruction-LICENSE.txt").read_text())
        madmom = (folder / "madmom-LICENSE.txt").read_text()
        self.assertIn("Johannes Kepler University", madmom)
        self.assertIn("Redistribution and use in source and binary forms", madmom)

    def test_each_vendored_module_names_its_source_and_the_notices_file_names_each_licence(self):
        root = Path(__file__).resolve().parent
        notices = (root / "THIRD-PARTY-NOTICES.txt").read_text(encoding="utf-8")
        for key, source in self.catalogue["sources"].items():
            with self.subTest(source=key):
                commit = source["origin"].rsplit("/", 1)[-1]
                self.assertRegex(commit, r"^[0-9a-f]{40}$")
                self.assertIn(source["license"], notices)
                self.assertIn(commit, notices)
                for module in source["modules"]:
                    header = (root / module).read_text(encoding="utf-8")[:2500]
                    self.assertIn(key if key != "madmom" else "madmom", header, module)
                for name in source["files"]:
                    self.assertTrue((license_inventory.VENDORED_LICENSES / name).read_bytes().strip())
        self.assertIn("6d179fcfdd0f3fd9fe04f78cca8f2c28102d5bdb", (root / "beat_hmm.py").read_text()[:1000])

    def test_no_model_data_is_in_the_source_tree(self):
        root = Path(__file__).resolve().parent
        found = [p.name for p in root.rglob("*") if p.suffix in (".pkl", ".npz", ".npy", ".h5")
                 and ".git" not in p.parts and ".data" not in p.parts and ".build" not in p.parts]
        self.assertEqual(found, [])


if __name__ == "__main__":
    unittest.main()

"""The macOS build's minimum-version check, run on tiny synthetic Mach-O files (#210)."""

import os
from pathlib import Path
import struct
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent
with patch.object(sys, "path", [str(ROOT / "packaging"), *sys.path]):
    import macho_minos

ARM64 = macho_minos.CPU_TYPES["arm64"]
X86_64 = macho_minos.CPU_TYPES["x86_64"]


def packed(major, minor, patch=0):
    return major << 16 | minor << 8 | patch


def build_version(version, platform=macho_minos.PLATFORM_MACOS, order="<"):
    # cmd, cmdsize, platform, minos, sdk, ntools
    return struct.pack(order + "6I", macho_minos.LC_BUILD_VERSION, 24, platform, version, packed(15, 0), 0)


def version_min(version, order="<"):
    # cmd, cmdsize, version, sdk
    return struct.pack(order + "4I", macho_minos.LC_VERSION_MIN_MACOSX, 16, version, packed(10, 15))


def segment(order="<"):
    """An unrelated load command, so the parser has to step over it."""
    return struct.pack(order + "II", 0x19, 16) + b"\0" * 8


def thin(cputype, *commands, bits=64, order="<"):
    body = b"".join(commands)
    magic = 0xFEEDFACF if bits == 64 else 0xFEEDFACE
    header = struct.pack(order + "7I", magic, cputype, 0, 6, len(commands), len(body), 0)
    if bits == 64:
        header += b"\0" * 4
    return header + body


def fat(*slices, wide=False):
    entry = 32 if wide else 20
    offset = 8 + entry * len(slices)
    offset += -offset % 16
    header = struct.pack(">II", 0xCAFEBABF if wide else 0xCAFEBABE, len(slices))
    entries, payload = b"", b""
    for cputype, data in slices:
        start = offset + len(payload)
        if wide:
            entries += struct.pack(">IIQQII", cputype, 0, start, len(data), 4, 0)
        else:
            entries += struct.pack(">IIIII", cputype, 0, start, len(data), 4)
        payload += data + b"\0" * (-len(data) % 16)
    return (header + entries).ljust(offset, b"\0") + payload


class ParserTests(unittest.TestCase):
    def test_build_version_and_legacy_version_commands(self):
        self.assertEqual(
            macho_minos.minimum_versions(thin(ARM64, segment(), build_version(packed(14, 0)))), {ARM64: (14, 0)}
        )
        self.assertEqual(
            macho_minos.minimum_versions(thin(X86_64, version_min(packed(10, 9)), bits=32)), {X86_64: (10, 9)}
        )
        self.assertEqual(
            macho_minos.minimum_versions(thin(X86_64, build_version(packed(13, 3, 1), order=">"), order=">")),
            {X86_64: (13, 3, 1)},
        )
        self.assertEqual(macho_minos.minimum_versions(thin(ARM64, segment())), {ARM64: None})

    def test_universal_binaries_report_each_architecture(self):
        for wide in (False, True):
            with self.subTest(wide=wide):
                data = fat(
                    (X86_64, thin(X86_64, build_version(packed(10, 13)))),
                    (ARM64, thin(ARM64, build_version(packed(11, 0)))),
                    wide=wide,
                )
                self.assertEqual(macho_minos.minimum_versions(data), {X86_64: (10, 13), ARM64: (11, 0)})

    def test_other_files_are_not_mach_o(self):
        java_class = struct.pack(">IHH", 0xCAFEBABE, 0, 52) + b"\0" * 64
        for data in (b"", b"#!/bin/sh\n", java_class, b"\xca\xfe\xba\xbe\0\0\0\x01" + b"\0" * 40):
            with self.subTest(data=data[:8]):
                self.assertEqual(macho_minos.minimum_versions(data), {})

    def test_damaged_or_foreign_binaries_are_errors(self):
        whole = thin(ARM64, build_version(packed(11, 0)))
        for data in (
            whole[:40],
            thin(ARM64, struct.pack("<II", 0x32, 4)),
            thin(ARM64, build_version(packed(11, 0), 2)),
        ):
            with self.subTest(size=len(data)), self.assertRaises(ValueError):
                macho_minos.minimum_versions(data)


class BundleTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.app = Path(folder.name) / "Library Workbench.app"
        (self.app / "Contents/Frameworks/numpy").mkdir(parents=True)
        (self.app / "Contents/MacOS").mkdir()
        self.write("Contents/MacOS/Library Workbench", thin(ARM64, build_version(packed(11, 0))))
        self.write(
            "Contents/Frameworks/libpython.dylib",
            fat(
                (X86_64, thin(X86_64, build_version(packed(10, 13)))),
                (ARM64, thin(ARM64, build_version(packed(11, 0)))),
            ),
        )
        self.write("Contents/Resources/README.md", b"Text that mentions \xcf\xfa\xed\xfe later on")

    def write(self, name, data):
        path = self.app / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def test_a_bundle_within_the_declared_minimum_passes(self):
        self.assertEqual(macho_minos.check_bundle(self.app, "arm64"), ((11, 0), 2))
        self.assertEqual(macho_minos.check_bundle(self.app, "x86_64"), ((10, 13), 1))

    def test_intel_accepts_catalina_wheels_but_rejects_newer_targets(self):
        self.write("Contents/Frameworks/numpy/linalg.so", thin(X86_64, build_version(packed(10, 15))))
        self.assertEqual(macho_minos.check_bundle(self.app, "x86_64"), ((10, 15), 2))
        self.write("Contents/Frameworks/sqlcipher3.so", thin(X86_64, build_version(packed(11, 0))))
        with self.assertRaisesRegex(RuntimeError, "newer macOS than the declared minimum 10.15"):
            macho_minos.check_bundle(self.app, "x86_64")

    def test_a_binary_for_a_newer_macos_fails_the_build_and_is_named(self):
        # The 1.3.22 NumPy wheels: extensions linked for macOS 14, inside an otherwise 11.0 bundle.
        self.write("Contents/Frameworks/numpy/_multiarray_umath.so", thin(ARM64, build_version(packed(14, 0))))
        self.write("Contents/Frameworks/numpy/linalg.so", thin(ARM64, build_version(packed(11, 0, 1))))
        with self.assertRaises(RuntimeError) as raised:
            macho_minos.check_bundle(self.app, "arm64")
        message = str(raised.exception)
        self.assertIn("2 arm64 binaries need a newer macOS than the declared minimum 11.0", message)
        self.assertIn("14.0  Contents/Frameworks/numpy/_multiarray_umath.so", message)
        self.assertIn("11.0.1  Contents/Frameworks/numpy/linalg.so", message)
        # The other architecture's slices never count against this build.
        self.write(
            "Contents/Frameworks/numpy/_multiarray_umath.so",
            fat(
                (X86_64, thin(X86_64, build_version(packed(10, 13)))),
                (ARM64, thin(ARM64, build_version(packed(14, 0)))),
            ),
        )
        self.write("Contents/Frameworks/numpy/linalg.so", thin(X86_64, build_version(packed(10, 13))))
        self.assertEqual(macho_minos.check_bundle(self.app, "x86_64"), ((10, 13), 3))

    def test_links_are_not_followed(self):
        try:
            os.symlink(self.app / "Contents/Frameworks", self.app / "Contents/Linked", target_is_directory=True)
        except OSError as error:
            if getattr(error, "winerror", None) == 1314:
                self.skipTest("Windows did not grant this account permission to create symlinks")
            raise
        self.assertEqual(len(macho_minos.scan_bundle(self.app, "arm64")), 2)

    def test_an_empty_scan_fails(self):
        with self.assertRaisesRegex(RuntimeError, "No x86_64 Mach-O binaries"):
            macho_minos.check_bundle(self.app / "Contents/MacOS", "x86_64")

    def test_a_damaged_binary_names_its_path(self):
        self.write("Contents/Frameworks/broken.so", thin(ARM64, build_version(packed(11, 0)))[:40])
        with self.assertRaisesRegex(ValueError, "Contents/Frameworks/broken.so"):
            macho_minos.check_bundle(self.app, "arm64")

    def test_declared_minimums_match_the_numpy_wheels_the_build_installs(self):
        for architecture, (major, minor) in macho_minos.MINIMUM_MACOS.items():
            self.assertEqual(macho_minos.NUMPY_PLATFORMS[architecture], f"macosx_{major}_{minor}_{architecture}")


if __name__ == "__main__":
    unittest.main()

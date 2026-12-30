"""Resolve native packages once, then select one provider of the sqlcipher3 module.

pyrekordbox 0.5.0 requires the old distribution by name. Keep its Python code
and dependency metadata pristine. Verify the complete dependency graph before
substituting the upstream DB-API implementation at the archive boundary.
Never install both providers into the same directory.
"""

from email.parser import BytesParser
from hashlib import sha256
from importlib import metadata
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
NATIVE_REQUIREMENTS = ROOT / "packaging" / "requirements-native.txt"
REPLACEMENT = {"pyrekordbox": "0.5.0", "requested": "sqlcipher3-wheels==0.5.7", "bundled": "sqlcipher3==0.7.0"}
# Released CPython 3.14 wheels from https://pypi.org/project/sqlcipher3/0.7.0/#files
WHEEL_DIGESTS = {
    "win_amd64": "dbfeaac40caccf685da0e096066727a77c5a51dab1a7f9ad867119163bfde209",
    "macosx_11_0_arm64": "be81bbcfc08bcd221d8f48c70a98d3aee1a04fb9549928d45ab0fb6529a7c79c",
    "macosx_10_15_x86_64": "222edde6eee13e4716f1f8b1e0cccc3b8c2e1bb9fb3b3763f6d5378be595f350",
    "macosx_10_15_universal2": "4bd437555e13d3340adfadeffb1140e7e8a896fa7d6dadf3d2380462d97b69a9",
    "manylinux_2_28_x86_64": "f9528a5c1406565b92685d52a43c7e3056655b2edb0122ce7e57b6018cf48349",
}


def wheel_metadata(archive):
    """Read the wheel's own record, ignoring metadata inside vendored libraries."""
    records = [name for name in archive.namelist() if name.count("/") == 1 and name.endswith(".dist-info/METADATA")]
    if len(records) != 1:
        raise ValueError(f"Expected one top-level metadata record in {archive.filename}, found {len(records)}")
    return BytesParser().parsebytes(archive.read(records[0]))


def native_wheels(folder, platform):
    """Reject unknown overrides, wrong targets, stale wheels and duplicate distributions."""
    wheels = {}
    consumers = []
    for path in sorted(Path(folder).glob("*.whl")):
        with zipfile.ZipFile(path) as archive:
            info = wheel_metadata(archive)
            name = re.sub(r"[-_.]+", "-", info["Name"].lower())
            if name in wheels:
                raise ValueError(f"Duplicate native dependency {name}")
            if name not in {"sqlcipher3", "sqlcipher3-wheels"} and any(
                entry.startswith("sqlcipher3/") for entry in archive.namelist()
            ):
                raise ValueError(f"Unexpected sqlcipher3 module in {name}")
            wheels[name] = (path, info["Version"])
            for requirement in info.get_all("Requires-Dist", []):
                if re.match(r"(?i)^sqlcipher3[-_.]wheels\b", requirement):
                    consumers.append((name, info["Version"], requirement))
    if consumers != [("pyrekordbox", REPLACEMENT["pyrekordbox"], "sqlcipher3-wheels")]:
        raise ValueError("Recheck pyrekordbox requirements before replacing its SQLCipher dependency")
    for field in ("requested", "bundled"):
        name, version = REPLACEMENT[field].split("==")
        if name not in wheels or wheels[name][1] != version:
            raise ValueError(f"Expected {name} {version} in the resolved wheels")
    wheel = wheels["sqlcipher3"][0]
    if platform.startswith("macosx_") and wheel.name.endswith("-macosx_10_15_universal2.whl"):
        platform = "macosx_10_15_universal2"
    if wheel.name != f"sqlcipher3-0.7.0-cp314-cp314-{platform}.whl" or (
        sha256(wheel.read_bytes()).hexdigest() != WHEEL_DIGESTS.get(platform)
    ):
        raise ValueError(f"Unverified SQLCipher wheel for {platform}")
    del wheels["sqlcipher3-wheels"]
    return [path for path, _ in wheels.values()]


def install():
    """Run only inside a fresh native build environment, before PyInstaller."""
    if any(metadata.packages_distributions().get("sqlcipher3", [])):
        raise RuntimeError("Use a fresh native build environment without a preinstalled sqlcipher3 module")
    import platform

    target = {
        ("darwin", "arm64"): "macosx_11_0_arm64",
        ("darwin", "x86_64"): "macosx_10_15_x86_64",
        ("linux", "x86_64"): "manylinux_2_28_x86_64",
    }[sys.platform, platform.machine()]
    pip = [sys.executable, "-m", "pip"]
    with tempfile.TemporaryDirectory(prefix="workbench-native-") as directory:
        subprocess.run(
            [
                *pip,
                "download",
                "--only-binary=:all:",
                "--dest",
                directory,
                "-r",
                str(ROOT / "requirements.txt"),
                "-r",
                str(ROOT / "requirements-build.txt"),
                "-r",
                str(NATIVE_REQUIREMENTS),
            ],
            check=True,
        )
        selected = native_wheels(directory, target)
        subprocess.run([*pip, "install", "--no-index", "--no-deps", *map(str, selected)], check=True)


if __name__ == "__main__":
    install()

"""Exercise the Homebrew cask against a release on a native macOS CI runner."""
import argparse
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
from uuid import uuid4
from zipfile import ZipFile

from check_macos_launch import BUNDLE_NAME, EXECUTABLE, IDENTITY_NAME, check_launch, digest
from homebrew_cask import CASK_NAME, DEVELOPER_ID_MARKER, RELEASE_URL, cask_text
from release_tools import ROOT, archive_name, build_version, normalized_version


VERSION_LINE = re.compile(r'^  version "([0-9A-Za-z.-]+)"$', re.M)


def check(cask_path=None, archive=None, *, developer_id=False):
    if sys.platform != "darwin":
        raise RuntimeError("Run the Homebrew install check on macOS")
    architecture = platform.machine()
    if architecture not in ("arm64", "x86_64"):
        raise RuntimeError("Use a native Apple Silicon or Intel runner")
    if cask_path is None:
        version = build_version()
        name = archive_name(version, "macos-" + architecture)
        archive = archive or ROOT / "releases" / name
        if archive.name != name or not archive.is_file():
            raise ValueError("Choose the Workbench ZIP for this build and runner architecture")
        checksum = digest(archive)
        if archive.with_suffix(".sha256").read_text(encoding="utf-8").strip() != checksum + "  " + name:
            raise ValueError("The built Workbench ZIP checksum does not match")
        cask = cask_text(version, f'sha256 "{checksum}"', archive.resolve().as_uri(), developer_id=developer_id)
    else:
        cask = cask_path.read_text(encoding="utf-8")
        developer_id = developer_id or DEVELOPER_ID_MARKER in cask.splitlines()
        match = VERSION_LINE.search(cask)
        if match is None or cask.count(RELEASE_URL) != 1:
            raise ValueError("Choose the generated Workbench cask")
        version = normalized_version(match[1])
        if archive is not None:
            name = archive_name(version, "macos-" + architecture)
            if archive.name != name or not archive.is_file():
                raise ValueError("Choose the verified ZIP for this release and runner architecture")
            cask = cask.replace(json.dumps(RELEASE_URL), json.dumps(archive.resolve().as_uri()))

    env = {**os.environ, "HOMEBREW_NO_AUTO_UPDATE": "1", "HOMEBREW_NO_INSTALL_CLEANUP": "1",
           "HOMEBREW_NO_SUDO": "1", "HOMEBREW_NO_ANALYTICS": "1"}

    def run(*args, **options):
        return subprocess.run(args, env=env, check=True, timeout=300, **options)

    caskroom = Path(run("brew", "--caskroom", capture_output=True, text=True).stdout.strip())
    installed = caskroom / "library-workbench"
    if installed.exists() or installed.is_symlink():
        raise ValueError("Use a test runner without an existing Library Workbench cask")

    with TemporaryDirectory(prefix="workbench-cask-") as folder:
        scratch = Path(folder)
        tap_repo, appdir = scratch / "tap", scratch / "Applications"
        (tap_repo / "Casks").mkdir(parents=True)
        appdir.mkdir()
        (tap_repo / "Casks" / CASK_NAME).write_text(cask, encoding="utf-8")
        run("git", "init", "-b", "main", str(tap_repo))
        run("git", "-C", str(tap_repo), "add", "Casks")
        run("git", "-C", str(tap_repo), "-c", "user.name=Workbench CI",
            "-c", "user.email=ci@example.invalid", "commit", "-m", "Test the Workbench cask")
        tap = "workbench-ci/validation-" + uuid4().hex[:10]
        package = tap + "/library-workbench"
        run("brew", "tap", tap, tap_repo.as_uri())
        try:
            run("brew", "install", "--cask", "--appdir=" + str(appdir), package)
            app = appdir / BUNDLE_NAME
            embedded_version = (app / "Contents" / "Resources" / "VERSION").read_text(encoding="utf-8").strip()
            if embedded_version != version:
                raise ValueError("The installed Workbench version does not match the cask")
            executable = app / EXECUTABLE
            architectures = run("lipo", str(executable), "-archs", capture_output=True, text=True).stdout.split()
            if architectures != [architecture]:
                raise ValueError("The installed Workbench executable has the wrong architecture")
            identity = None
            if archive is not None:
                with ZipFile(archive) as package_zip:
                    identity = json.loads(package_zip.read(IDENTITY_NAME))
                if identity.get("architecture") != architecture:
                    raise ValueError("The archived Workbench identity has the wrong architecture")
            quarantine = subprocess.run(
                ["/usr/bin/xattr", "-p", "com.apple.quarantine", str(app)],
                capture_output=True, check=False, timeout=10,
            )
            print("Homebrew app quarantine attribute: " + ("present" if quarantine.returncode == 0 else "not reported"))
            # Keep quarantine intact. Check the actual installed signature and ticket before launch.
            check_launch(app, scratch / "launch", version, identity=identity, launch_services=False,
                         developer_id=developer_id)
            print(f"Verified Homebrew installation of Workbench {version} on {architecture}")
        finally:
            if installed.exists():
                subprocess.run(("brew", "uninstall", "--cask", package), env=env, timeout=60)
            subprocess.run(("brew", "untap", tap), env=env, timeout=60)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cask", type=Path, help="Test a generated cask instead of the just-built package")
    parser.add_argument("--archive", type=Path, help="Use the exact local ZIP instead of downloading it")
    args = parser.parse_args()
    check(args.cask, args.archive)


if __name__ == "__main__":
    main()

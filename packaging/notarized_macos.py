"""Prepare an already tested Mac ZIP and verify the new archive after the isolated signing step."""

import argparse
import json
import os
from pathlib import Path, PurePosixPath
import platform
import stat
import subprocess
from uuid import UUID
from zipfile import ZipFile

from build_macos import package_bundle
from check_homebrew_cask import check as install_cask
from check_macos_launch import BUNDLE_NAME, EXECUTABLE, IDENTITY_NAME, digest, verify_bundle, verify_notarization
from release_tools import (
    CERTIFICATE_SHA256,
    DEVELOPER_TEAM_ID,
    archive_name,
    build_version,
    macos_identity,
    reject_library_payloads,
)

MANIFEST = "Contents/Resources/BUILD-MANIFEST.json"
AD_HOC_NOTICE = (
    "This application passed automated native macOS runtime checks. It is ad-hoc\n"
    "signed, not Developer ID signed or notarized. macOS may restrict opening it.\n"
)
SIGNED_NOTICE = (
    "This application passed automated native macOS runtime checks.\n"
    "Verify its Developer ID signature and stapled ticket before opening it.\n"
)


def check_layout(archive):
    # ditto must restore framework symlinks, but every link must stay inside the app.
    names = set()
    links = set()
    for entry in archive.infolist():
        path = PurePosixPath(entry.filename)
        if (
            not path.parts
            or path.parts[0] not in {BUNDLE_NAME, IDENTITY_NAME, "__MACOSX"}
            or path in names
            or ".." in path.parts
            or "\\" in entry.filename
            or (path.parts[0] == IDENTITY_NAME and len(path.parts) != 1)
        ):
            raise ValueError("Unexpected or repeated Mac archive entry")
        names.add(path)
        if stat.S_ISLNK(entry.external_attr >> 16):
            if path.parts[0] != BUNDLE_NAME or entry.file_size > 4096:
                raise ValueError("Unexpected Mac archive link")
            target = PurePosixPath(archive.read(entry).decode("utf-8"))
            depth = len(path.parts) - 2
            for part in target.parts:
                depth += -1 if part == ".." else 1
                if target.is_absolute() or depth < 0:
                    raise ValueError("Mac archive link leaves the app")
            links.add(path)
    if any(links.intersection(p.parents) for p in names):
        raise ValueError("Mac archive contains a file below a symlink")


def read_package(archive_path, version, commit, *, signed=False):
    if archive_path.is_symlink() or not archive_path.is_file():
        raise ValueError("Missing native Mac archive")
    expected = digest(archive_path) + "  " + archive_path.name
    sidecar = archive_path.with_suffix(".sha256")
    if sidecar.is_symlink() or sidecar.read_text(encoding="utf-8").strip() != expected:
        raise ValueError("Incorrect native archive checksum")
    with ZipFile(archive_path) as archive:
        check_layout(archive)
        reject_library_payloads(archive.namelist())
        manifest = json.loads(archive.read(BUNDLE_NAME + "/" + MANIFEST))
        if (
            manifest.get("commit") != commit
            or manifest.get("version") != version
            or manifest.get("macos_runtime_test") != "passed"
            or not manifest.get("application_sources")
        ):
            raise ValueError("Missing native verification for this version and commit")
        identity = macos_identity(archive, manifest, archive_path.name, version, commit, developer_id=signed)
    return manifest, identity


def prepare(source, staging, version, commit):
    manifest, identity = read_package(source, version, commit)
    staging.mkdir(mode=0o700)
    subprocess.run(["/usr/bin/ditto", "-x", "-k", str(source), str(staging)], check=True, timeout=180)
    app = staging / BUNDLE_NAME
    if app.is_symlink() or any(
        p.is_symlink() and not p.resolve(strict=True).is_relative_to(app) for p in app.rglob("*")
    ):
        raise ValueError("Extracted link leaves Workbench")
    if verify_bundle(app) != identity["cdhash"] or digest(app / EXECUTABLE) != identity["executable_sha256"]:
        raise ValueError("Unpacked Mac executable differs from its tested identity")
    archs = subprocess.check_output(["/usr/bin/lipo", str(app / EXECUTABLE), "-archs"], text=True, timeout=30)
    if archs.split() != [identity["architecture"]]:
        raise ValueError("Unexpected Mac executable architecture")
    record = app / MANIFEST
    instructions = record.with_name("START HERE.txt")
    if (
        record.is_symlink()
        or instructions.is_symlink()
        or json.loads(record.read_text(encoding="utf-8")) != manifest
        or json.loads((staging / IDENTITY_NAME).read_text(encoding="utf-8")) != identity
    ):
        raise ValueError("Unexpected extracted package metadata")
    original = instructions.read_text(encoding="utf-8")
    if original.count(AD_HOC_NOTICE) != 1:
        raise ValueError("Missing the expected development build instructions")
    manifest["signing"] = "Developer ID Application"
    record.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    instructions.write_text(original.replace(AD_HOC_NOTICE, SIGNED_NOTICE), encoding="utf-8")


def finish(staging, destination, version, commit):
    if (staging.parent / "workbench-apple-keychain").exists():
        raise RuntimeError("Refusing to start Workbench before signing cleanup")
    app = staging / BUNDLE_NAME
    receipt = UUID((staging / "notarization-id.txt").read_text(encoding="ascii").strip())
    if not receipt.int:
        raise ValueError("Empty Apple submission identifier")
    identity = json.loads((staging / IDENTITY_NAME).read_text(encoding="utf-8"))
    cdhash = verify_bundle(app, developer_id=True)
    verify_notarization(app)
    identity.update(
        schema=2,
        signature="developer-id",
        team_id=DEVELOPER_TEAM_ID,
        certificate_sha256=CERTIFICATE_SHA256,
        notarization_id=str(receipt),
        notarization_status="Accepted",
        stapled=True,
        gatekeeper=True,
        cdhash=cdhash,
        executable_sha256=digest(app / EXECUTABLE),
    )
    destination.parent.mkdir(exist_ok=False)
    package_bundle(app, destination, identity, developer_id=True)
    read_package(destination, version, commit, signed=True)
    install_cask(archive=destination, developer_id=True)
    print(
        f"Apple accepted {receipt}. Verified {destination.name} with CDHash {cdhash} and SHA-256 {digest(destination)}"
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("prepare", "finish"))
    parser.add_argument("--source-dir", type=Path, default=Path("validated"))
    args = parser.parse_args()
    version, commit = build_version(), os.environ["GITHUB_SHA"]
    arch = platform.machine()
    if platform.system() != "Darwin" or arch != os.environ["LIBRARY_WORKBENCH_EXPECTED_ARCH"]:
        raise RuntimeError("Use a native runner for this Mac package")
    name = archive_name(version, "macos-" + arch)
    staging = Path(os.environ["RUNNER_TEMP"]).resolve() / "workbench-signing"
    if args.action == "prepare":
        prepare(args.source_dir / name, staging, version, commit)
    else:
        finish(staging, Path("notarized") / name, version, commit)


if __name__ == "__main__":
    main()

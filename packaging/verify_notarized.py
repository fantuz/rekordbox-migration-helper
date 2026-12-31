"""Recheck the exact source artifacts, then promote only the two notarized Mac ZIPs and sidecars."""

import json
import os
from pathlib import Path
import re
import shutil
from zipfile import ZipFile

from collect_release_assets import collect
from homebrew_cask import ARCHES, CASK_NAME, write_cask
from release_tools import MACOS_SIGNATURES_FILE, archive_name, build_version, verify_assets


def manifest(path):
    with ZipFile(path) as archive:
        return json.loads(archive.read("Library Workbench.app/Contents/Resources/BUILD-MANIFEST.json"))


def assemble(root, version, commit):
    assets = root / "release-assets"
    collect(root / "validated", assets, version)
    verify_assets(assets, version, commit)
    pairs = []
    for arch in ARCHES:
        # A failed-job retry can retain the successful job for the other CPU.
        # Never merge multiple attempts for one CPU in arbitrary download order.
        candidates = list((root / "signed-inputs").glob(f"notarized-macos-{arch}-attempt-*"))
        if len(candidates) != 1 or not re.fullmatch(r".+-attempt-[1-9][0-9]*", candidates[0].name):
            raise ValueError(f"Expected one verified signing attempt for {arch}")
        name = archive_name(version, "macos-" + arch)
        signed = candidates[0] / name
        expected = manifest(assets / name)
        expected["signing"] = "Developer ID Application"
        if signed.is_symlink() or manifest(signed) != expected:
            raise ValueError(f"Signing changed the tested build manifest for {arch}")
        for source in (signed, signed.with_suffix(".sha256")):
            if source.is_symlink() or not source.is_file():
                raise ValueError("Missing notarized archive or checksum")
            shutil.copyfile(source, assets / source.name)
            pairs.append(source.name)
    verify_assets(assets, version, commit, developer_id=True)
    write_cask(version, assets / "SHA256SUMS", assets / CASK_NAME, developer_id=True)
    output = root / "verified-macs"
    output.mkdir()
    for name in pairs:
        shutil.copyfile(assets / name, output / name)
    return json.loads((assets / MACOS_SIGNATURES_FILE).read_text(encoding="utf-8"))["bundles"]


if __name__ == "__main__":
    rows = assemble(Path.cwd(), build_version(), os.environ["GITHUB_SHA"])
    with Path(os.environ["GITHUB_STEP_SUMMARY"]).open("a", encoding="utf-8") as summary:
        for row in rows:
            print(
                f"- {row['architecture']} · Apple accepted {row['notarization_id']} · Stapled and verified by Gatekeeper",
                file=summary,
            )
            print(f"  - ZIP SHA-256 {row['archive_sha256']}", file=summary)

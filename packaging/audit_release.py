"""List what a published release bundles, per platform, for the weekly audit (#217).

The scheduled dependency audit resolves the requirement files afresh on Linux. This reads the
distributions each published package recorded in its BUILD-MANIFEST.json instead, so Windows-only
packages and the transitive versions of the build day are audited too. It writes one ``name==version``
list per platform for ``pip-audit --no-deps`` and checks the native versions the package measured.

Usage: python packaging/audit_release.py <downloaded release folder> <output folder>
"""

import argparse
from hashlib import file_digest
import json
from pathlib import Path
import re
import sys
import tarfile
import zipfile

from runtime_versions import PLATFORMS, check_manifest, manifest_runtime_versions

ARCHIVE = re.compile(
    r"Library-Workbench-(?P<version>[0-9][0-9A-Za-z.+-]*)-(?P<platform>windows-x64|macos-arm64|macos-x86_64|linux-x86_64)"
    r"(?:\.zip|\.tar\.gz)"
)
MAX_MANIFEST_BYTES = 16 * 1024 * 1024


def canonical(name):
    return re.sub(r"[-_.]+", "-", name).lower()


def published_archives(folder):
    """Map each platform to its archive after checking it against the release's SHA256SUMS."""
    sums = {}
    for line in (folder / "SHA256SUMS").read_text(encoding="utf-8").splitlines():
        digest, _, name = line.partition("  ")
        if re.fullmatch(r"[0-9a-f]{64}", digest) and name:
            sums[name] = digest
    found = {}
    for path in sorted(folder.iterdir()):
        match = ARCHIVE.fullmatch(path.name)
        if not match:
            continue
        with path.open("rb") as stream:
            if sums.get(path.name) != file_digest(stream, "sha256").hexdigest():
                raise ValueError(f"{path.name} does not match the release's published checksum")
        if match["platform"] in found:
            raise ValueError(f"More than one {match['platform']} archive in {folder}")
        found[match["platform"]] = (match["version"], path)
    if missing := [target for target in PLATFORMS if target not in found]:
        raise ValueError(f"The release folder has no archive for {', '.join(missing)}")
    if len({version for version, _ in found.values()}) != 1:
        raise ValueError("The archives come from different versions")
    return found


def read_manifest(path):
    if path.name.endswith(".zip"):
        with zipfile.ZipFile(path) as archive:
            names = [info for info in archive.infolist() if info.filename.endswith("/BUILD-MANIFEST.json")]
            if len(names) != 1 or names[0].file_size > MAX_MANIFEST_BYTES:
                raise ValueError(f"{path.name} needs exactly one build manifest")
            return json.loads(archive.read(names[0]))
    with tarfile.open(path) as archive:
        members = [m for m in archive.getmembers() if m.name.endswith("/BUILD-MANIFEST.json")]
        if len(members) != 1 or not members[0].isfile() or members[0].size > MAX_MANIFEST_BYTES:
            raise ValueError(f"{path.name} needs exactly one build manifest")
        return json.load(archive.extractfile(members[0]))


def audit(folder, output):
    folder, output = Path(folder), Path(output)
    archives = published_archives(folder)
    output.mkdir(parents=True, exist_ok=True)
    report = {"version": next(iter(archives.values()))[0], "platforms": {}}
    problems = []
    for target in PLATFORMS:
        _, path = archives[target]
        manifest = read_manifest(path)
        rows = sorted({canonical(d["name"]) + "==" + d["version"] for d in manifest.get("dependencies", [])})
        if not rows:
            raise ValueError(f"{path.name} records no bundled distributions")
        (output / f"{target}.txt").write_text("\n".join(rows) + "\n", encoding="utf-8")
        entry = {"archive": path.name, "distributions": len(rows)}
        if manifest_runtime_versions(manifest) is None:
            # Releases before 1.10.0 did not measure their native versions; list them and say so.
            entry["warning"] = f"{path.name} did not record the runtime versions measured inside the package"
        else:
            try:
                entry["runtime_versions"] = check_manifest(manifest, target)
            except ValueError as error:
                # Keep writing the other lists, so the dependency audits still run, then fail.
                entry["error"] = str(error)
                problems.append(str(error))
        report["platforms"][target] = entry
    (output / "audit.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    if problems:
        raise ValueError("; ".join(problems))
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("release", type=Path, help="Folder holding the release's archives and SHA256SUMS")
    parser.add_argument("output", type=Path, help="Folder for the per-platform lists and audit.json")
    args = parser.parse_args()
    report = audit(args.release, args.output)
    print(f"Library Workbench {report['version']}")
    for target, entry in report["platforms"].items():
        if "warning" in entry:
            print(f"::warning::{entry['warning']}")
            continue
        versions = entry["runtime_versions"]
        print(
            f"{target}: {entry['distributions']} distributions; CPython {versions['python']}, {versions['openssl']}, "
            f"SQLite {versions['sqlite']}; SQLCipher {versions['sqlcipher']} with SQLite {versions['sqlcipher_sqlite']}"
            f" and {versions.get('sqlcipher_openssl') or 'an unrecorded OpenSSL'}"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""Verify an in-place Homebrew upgrade across the first Developer ID release on a disposable Mac."""

from contextlib import closing, contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import urllib.request
from uuid import uuid4

from check_macos_launch import (
    BUNDLE_IDENTIFIER,
    BUNDLE_NAME,
    EXECUTABLE,
    _startup,
    _loopback_request,
    digest,
    verify_bundle,
    verify_notarization,
)
from homebrew_cask import CASK_NAME, REPOSITORY, render_cask
from release_tools import ROOT

sys.path.insert(0, str(ROOT))
import upgrade_session

# Release tags precede the tap promotions. Pin the published cask and signature
# report for each side of the transition independently of today's tap version.
OLD = "1.12.0"
NEW = "1.12.1"
PINS = {
    OLD: (
        "cded4d1c9201d1a6eb6ef9ecef8dc8c1e7d8ad0eb078b5d6f6e086f87a3a58fc",
        "1a3c9beb44d568894678f51fc3dd9821ef87c1d1be16a559703718726ef0f2ff",
    ),
    NEW: (
        "66c0167f3f53c7b1c94dc8d819094bd5c06e0ed4877264837cc429e5021f81b8",
        "8dab763af33a6ac64cc7a8adb8a2c9b76a5ed437da165f4dc653dbc3e3e527fb",
    ),
}


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def release(version, arch):
    def asset(name, checksum):
        url = f"{REPOSITORY}/releases/download/v{version}/{name}"
        content = subprocess.check_output(["curl", "-fsSL", "--retry", "2", "--max-filesize", "32768", url], timeout=90)
        require(sha256(content).hexdigest() == checksum, "Unexpected published " + name)
        return content

    cask, report = PINS[version]
    content = asset(CASK_NAME, cask)
    bundles = json.loads(asset("MACOS-CODE-SIGNATURES.json", report))["bundles"]
    manifest = "".join(f"{b['archive_sha256']}  {b['archive']}\n" for b in bundles)
    require(render_cask(version, manifest, developer_id=version == NEW).encode() == content, "Incorrect ZIP pins")
    (identity,) = [b for b in bundles if b["architecture"] == arch and b["version"] == version]
    require(identity["bundle_identifier"] == BUNDLE_IDENTIFIER, "Unexpected app identity")
    return content, identity


def inventory(folder):
    """Include every file while the app is closed, including SQLite and its journals."""
    require(folder.is_dir() and not folder.is_symlink(), "Missing or linked workspace")
    files = {}
    for path in sorted(folder.rglob("*")):
        require(not path.is_symlink(), "Unexpected link in synthetic workspace")
        files[path.relative_to(folder).as_posix()] = digest(path) if path.is_file() else None
    require(files.get("workbench-sidecar.sqlite3") and files.get("filter-presets.json"), "Incomplete workspace")
    return files


def compare(folder, before):
    after = inventory(folder)
    require(
        before == after,
        "Workspace changed during brew upgrade: "
        + ", ".join(name for name in before.keys() | after.keys() if before.get(name, "") != after.get(name, "")),
    )
    print(
        f"All {sum(v is not None for v in after.values())} workspace files match before first launch. "
        f"Inventory SHA-256 {sha256(json.dumps(after, sort_keys=True).encode()).hexdigest()}"
    )


@contextmanager
def running(command, home, data, version, *, custom):
    # Change HOME only in the launched app. Do not redirect Homebrew's own profile.
    env = dict(
        os.environ, HOME=str(home), LIBRARY_WORKBENCH_DISABLE_MUSICBRAINZ="1", LIBRARY_WORKBENCH_BEAT_MODEL_DOWNLOAD="0"
    )
    for key in ("PYTHONPATH", "PYTHONHOME", "DYLD_LIBRARY_PATH", "LD_LIBRARY_PATH", "LIBRARY_WORKBENCH_DATA_DIR"):
        env.pop(key, None)
    if custom:
        env["LIBRARY_WORKBENCH_DATA_DIR"] = str(data)
    if sys.platform == "darwin":
        env["PATH"] = "/usr/bin:/bin:/usr/sbin:/sbin"
    marker = data / "instance.json"
    require(not marker.exists(), "Existing app session")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    process = subprocess.Popen([*command, "--no-browser", "--port", "0"], env=env, cwd=home)
    try:
        base, status = _startup(process, marker, opener)
        require(status["version"] == version and status["desktop"] is True, "Incorrect running version")

        def request(path, body=None, headers=None):
            payload = json.dumps(body).encode() if body is not None else None
            fields = {"Content-Type": "application/json", "X-Workbench-Token": status["token"], **(headers or {})}
            req = urllib.request.Request(base + path, data=payload, headers=fields)
            with opener.open(req, timeout=15) as response:
                return json.load(response)

        require(Path(request("/api/workspace")["root"]) == data.resolve(), "App opened another workspace")
        try:
            yield request
        finally:
            _loopback_request(opener, base, "/api/desktop/stop", token=status["token"])
            require(process.wait(timeout=30) == 0 and not marker.exists(), "App did not close cleanly")
            require(json.loads((data / "cleanup-last.json").read_bytes())["phase"] == "complete", "Cleanup incomplete")
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=10)


def verify_installed(app, identity):
    version = identity["version"]
    binary = app / EXECUTABLE
    require((app / "Contents/Resources/VERSION").read_text().strip() == version, "Incorrect installed version")
    require(
        subprocess.check_output(["lipo", "-archs", binary], text=True).split() == [identity["architecture"]],
        "Wrong CPU architecture",
    )
    signed = version == NEW
    require(
        verify_bundle(app, developer_id=signed) == identity["cdhash"]
        and digest(binary) == identity["executable_sha256"],
        "Installed app does not match release record",
    )
    print(f"Verified {version} {identity['architecture']} {identity['signature']} CDHash {identity['cdhash']}")


def check_profiles(command, home, version, records):
    for name, custom in (("default", False), ("custom", True)):
        data = home / ("Separate 日本 é" if custom else "Library/Application Support/LibraryWorkbench")
        print(f"Checking {name} workspace on {version}", flush=True)
        if version == OLD:
            require(not data.exists(), "Profile was already populated")
            source = home / ("inputs " + name)
            source.mkdir()
            with running(command, home, data, version, custom=custom) as request:
                expected = upgrade_session.seed(request, source)
            (data / "User file 日本.txt").write_text(name, encoding="utf-8")
            records[name] = data, expected, inventory(data)
        else:
            path, expected, files = records[name]
            require(path == data, "Profile path changed")
            with running(command, home, data, version, custom=custom) as request:
                upgrade_session.reopen(request, expected)
            for filename in ("User file 日本.txt", "filter-presets.json"):
                require(digest(data / filename) == files[filename], "User file changed after launch")
            print(f"Reopened {name} workspace with saved data intact")
        with closing(
            sqlite3.connect((data / "workbench-sidecar.sqlite3").as_uri() + "?mode=ro&immutable=1", uri=True)
        ) as db:
            require(db.execute("PRAGMA integrity_check").fetchall() == [("ok",)], "Sidecar integrity failure")
        require(
            all(
                digest(home / ("inputs " + name) / ("original." + kind)) == value
                for kind, value in expected["inputs"].items()
            ),
            "Linked input bytes changed",
        )
        print(f"Verified {name} database integrity and linked original ZIP and XML")


def exercise(root, arch):
    home, appdir, tap_repo = root / "home", root / "Applications", root / "tap"
    home.mkdir()
    appdir.mkdir()
    (tap_repo / "Casks").mkdir(parents=True)
    app = appdir / BUNDLE_NAME
    tap = "workbench-ci/upgrade-" + uuid4().hex[:10]
    package = tap + "/library-workbench"
    old, baseline = release(OLD, arch)
    new, target = release(NEW, arch)
    records = {}
    env = dict(
        os.environ,
        HOMEBREW_NO_AUTO_UPDATE="1",
        HOMEBREW_NO_INSTALL_CLEANUP="1",
        HOMEBREW_NO_SUDO="1",
        HOMEBREW_NO_ANALYTICS="1",
        HOMEBREW_CASK_OPTS=f"--appdir={appdir}",
    )

    def run(*args, read=False):
        return subprocess.run(
            args, env=env, check=True, timeout=300, text=True, stdout=subprocess.PIPE if read else None
        ).stdout

    def commit(content, version):
        (tap_repo / "Casks" / CASK_NAME).write_bytes(content)
        run("git", "-C", tap_repo, "add", "Casks")
        run(
            "git",
            "-C",
            tap_repo,
            "-c",
            "user.name=Workbench CI",
            "-c",
            "user.email=ci@example.invalid",
            "commit",
            "-m",
            "Pin " + version,
        )

    def installed(identity):
        versions = run("brew", "list", "--cask", "--versions", "library-workbench", read=True).split()
        require(versions == ["library-workbench", identity["version"]], f"Unexpected Homebrew receipt {versions}")
        verify_installed(app, identity)
        run("/usr/bin/xattr", "-p", "com.apple.quarantine", app, read=True)
        print(f"Homebrew receipt {versions[-1]}, quarantine present")
        if identity["version"] == NEW:
            verify_notarization(app)

    caskroom = Path(run("brew", "--caskroom", read=True).strip()) / "library-workbench"
    require(not caskroom.exists() and not caskroom.is_symlink(), "Pre-existing Workbench cask")
    run("git", "init", "-b", "main", tap_repo)
    commit(old, OLD)
    run("brew", "tap", tap, tap_repo.as_uri())
    try:
        clone = Path(run("brew", "--repo", tap, read=True).strip())
        require((clone / "Casks" / CASK_NAME).read_bytes() == old, "Wrong baseline tap")
        run("brew", "install", "--cask", package)
        installed(baseline)
        check_profiles([app / EXECUTABLE], home, OLD, records)
        verify_installed(app, baseline)
        commit(new, NEW)
        run("git", "-C", clone, "pull", "--ff-only", "origin", "main")
        require((clone / "Casks" / CASK_NAME).read_bytes() == new, "Tap update did not reach Homebrew")
        print("Running brew upgrade --cask for the same package and app directory", flush=True)
        run("brew", "upgrade", "--cask", package)
        installed(target)
        for name, (data, _, files) in records.items():
            print("Comparing " + name)
            compare(data, files)
        check_profiles([app / EXECUTABLE], home, NEW, records)
        verify_installed(app, target)
    finally:
        try:
            if caskroom.exists():
                run("brew", "uninstall", "--cask", package)
        finally:
            run("brew", "untap", tap)


if __name__ == "__main__":
    arch = platform.machine()
    require(
        sys.platform == "darwin"
        and os.environ.get("GITHUB_ACTIONS") == "true"
        and os.environ.get("WORKBENCH_RUNNER_ENVIRONMENT") == "github-hosted",
        "Use a disposable GitHub-hosted Mac",
    )
    require(arch in ("arm64", "x86_64") and arch == os.environ["LIBRARY_WORKBENCH_EXPECTED_ARCH"], "Unexpected Mac")
    with TemporaryDirectory(prefix="workbench-brew-upgrade-") as directory:
        exercise(Path(directory).resolve(), arch)
    print(f"PASS Homebrew {OLD} to {NEW} on {arch} macOS {platform.mac_ver()[0]} with both workspaces preserved")

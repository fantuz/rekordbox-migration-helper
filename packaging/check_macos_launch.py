"""Exercise macOS startup and reverify the signed bundle after shutdown."""
from hashlib import file_digest
import json
import os
from pathlib import Path
import re
import signal
import subprocess
from tempfile import TemporaryDirectory
import time
import urllib.request

from release_tools import CERTIFICATE_SHA256, DEVELOPER_TEAM_ID


APP_NAME = "Library Workbench"
BUNDLE_IDENTIFIER = "org.fantuz.rekordbox-migration-helper"
BUNDLE_NAME = APP_NAME + ".app"
EXECUTABLE = "Contents/MacOS/" + APP_NAME
IDENTITY_NAME = "MACOS-BUNDLE-IDENTITY.json"


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def verify_developer_id(app, lines):
    if (f"TeamIdentifier={DEVELOPER_TEAM_ID}" not in lines or "Signature=adhoc" in lines
            or not any(line.startswith("Authority=Developer ID Application: ") for line in lines)
            or not any(line.startswith("Timestamp=") for line in lines)
            or not any(line.startswith("CodeDirectory ") and "runtime" in line for line in lines)):
        raise RuntimeError("Expected a timestamped Developer ID Application signature with hardened runtime")
    with TemporaryDirectory(prefix="workbench-leaf-") as folder:
        subprocess.run(
            ["/usr/bin/codesign", "--display", "--extract-certificates", str(app.resolve())],
            cwd=folder, check=True, timeout=30,
        )
        if digest(Path(folder) / "codesign0") != CERTIFICATE_SHA256:
            raise RuntimeError("The Developer ID certificate does not match the approved leaf")


def verify_notarization(app):
    subprocess.run(["/usr/bin/xcrun", "stapler", "validate", str(app)], check=True, timeout=120)
    assessment = subprocess.run(
        ["/usr/sbin/spctl", "--assess", "--type", "execute", "--verbose=4", str(app)],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, check=True, timeout=120,
    )
    if "source=Notarized Developer ID" not in assessment.stdout.splitlines():
        raise RuntimeError("Gatekeeper did not confirm a notarized Developer ID app")
    print("Stapled ticket validated and Gatekeeper accepted the notarized Developer ID app")


def verify_bundle(app, *, developer_id=False):
    if not (app / "Contents/_CodeSignature/CodeResources").is_file():
        raise RuntimeError("macOS bundle has no resource seal")
    subprocess.run(
        ["/usr/bin/codesign", "--verify", "--all-architectures", "--deep", "--strict", "--verbose=2", str(app)],
        check=True,
    )
    display = subprocess.run(
        ["/usr/bin/codesign", "--display", "--verbose=3", str(app)],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, check=True,
    )
    lines = display.stdout.splitlines()
    if f"Identifier={BUNDLE_IDENTIFIER}" not in lines:
        raise RuntimeError("Unexpected macOS bundle identifier")
    if developer_id:
        verify_developer_id(app, lines)
    elif "Signature=adhoc" not in lines:
        raise RuntimeError("Expected the Library Workbench ad-hoc bundle signature")
    hashes = [line.removeprefix("CDHash=").lower() for line in lines if line.startswith("CDHash=")]
    if len(hashes) != 1 or not re.fullmatch(r"[0-9a-f]{40}", hashes[0]):
        raise RuntimeError("Unable to read the signed macOS executable CDHash")
    return hashes[0]


def _loopback_request(opener, base, path, token=None):
    options = {}
    if token:
        options.update(data=b'{"acknowledged":true}', headers={
            "Content-Type": "application/json", "X-Workbench-Token": token,
        })
    with opener.open(urllib.request.Request(base + path, **options), timeout=5) as response:
        return response.read()


def _startup(process, marker, opener):
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline and process.poll() is None:
        try:
            base = json.loads(marker.read_text(encoding="utf-8"))["url"]
            if not re.fullmatch(r"http://127\.0\.0\.1:[1-9][0-9]{0,4}", base):
                raise ValueError("Unexpected launcher URL")
            status = json.loads(_loopback_request(opener, base, "/api/status"))
            if status.get("app_id") == "library-workbench":
                return base, status
        except (OSError, ValueError, KeyError, TypeError):
            pass
        time.sleep(0.2)
    raise RuntimeError("Workbench did not become ready before the launcher deadline")


def _stop_failed_launch(process, marker):
    if process.poll() is not None:
        return
    try:
        # Only the freshly launched process in this private directory can
        # supply this PID. Signals must never target another Workbench.
        pid = json.loads(marker.read_text(encoding="utf-8"))["pid"]
        if type(pid) is int and pid > 1:
            os.kill(pid, signal.SIGTERM)
            process.wait(timeout=10)
            return
    except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired):
        pass
    process.kill()
    process.wait(timeout=5)


def _run_launch(app, scratch, version, *, launch_services=True):
    scratch.mkdir(parents=True)
    data = scratch / "workspace"
    marker = data / "instance.json"
    output = scratch / "launch.stdout.log"
    errors = scratch / "launch.stderr.log"
    launcher = scratch / "open.log"
    env = os.environ.copy()
    for key in ("PYTHONPATH", "PYTHONHOME", "DYLD_LIBRARY_PATH", "LD_LIBRARY_PATH"):
        env.pop(key, None)
    env.update(PATH="/usr/bin:/bin:/usr/sbin:/sbin", LIBRARY_WORKBENCH_DATA_DIR=str(data))
    startup_args = ("--no-browser", "--port", "0")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with launcher.open("wb") as log, output.open("wb") as stdout, errors.open("wb") as stderr:
        if launch_services:
            args = (
                "/usr/bin/open", "-n", "-g", "-W",
                "--env", "LIBRARY_WORKBENCH_DATA_DIR=" + str(data),
                "--stdout", str(output), "--stderr", str(errors),
                str(app), "--args", *startup_args,
            )
            process = subprocess.Popen(args, env=env, cwd=scratch, stdout=log, stderr=subprocess.STDOUT)
        else:
            args = (str(app / EXECUTABLE), *startup_args)
            process = subprocess.Popen(args, env=env, cwd=scratch, stdout=stdout, stderr=stderr)
    try:
        base, status = _startup(process, marker, opener)
        if status.get("version") != version or status.get("desktop") is not True or not status.get("token"):
            raise RuntimeError("The launcher started an unexpected Workbench runtime")
        if b"Library Workbench" not in _loopback_request(opener, base, "/"):
            raise RuntimeError("The installed application did not serve its interface")
        workspace = json.loads(_loopback_request(opener, base, "/api/workspace"))
        if Path(workspace["root"]) != data.resolve():
            raise RuntimeError("The running app did not use its isolated external workspace")
        _loopback_request(opener, base, "/api/journeys")
        if not (data / "workbench-sidecar.sqlite3").is_file():
            raise RuntimeError("Workbench did not create its sidecar in the external workspace")
        _loopback_request(opener, base, "/api/desktop/stop", token=status["token"])
        if process.wait(timeout=30) != 0 or marker.exists():
            raise RuntimeError("Workbench did not exit cleanly after its local Stop request")
        cleanup = json.loads((data / "cleanup-last.json").read_text(encoding="utf-8"))
        if cleanup.get("phase") != "complete":
            raise RuntimeError("Workbench did not complete external workspace cleanup")
    except (OSError, RuntimeError, ValueError, KeyError, subprocess.SubprocessError) as error:
        _stop_failed_launch(process, marker)
        details = "\n".join(path.name + ":\n" + path.read_text(encoding="utf-8", errors="replace")[-2000:]
                            for path in (launcher, output, errors, data / "application.log") if path.is_file())
        mode = "Launch Services" if launch_services else "direct executable"
        raise RuntimeError(f"macOS startup via {mode} failed: {error}\n{details}") from error


def check_launch(app, scratch, version, *, identity=None, launch_services=True, developer_id=False):
    """Verify the installed/extracted app's identity before and after a normal launch."""
    app = app.resolve(strict=True)
    scratch = scratch.resolve()
    if scratch.is_relative_to(app):
        raise ValueError("The launch check workspace must be outside the sealed app")
    def signed_state():
        cdhash = verify_bundle(app, developer_id=True) if developer_id else verify_bundle(app)
        return cdhash, digest(app / EXECUTABLE), digest(app / "Contents/CodeResources") if developer_id else None

    before = signed_state()
    if identity is not None and (
            identity.get("version") != version or identity.get("bundle_identifier") != BUNDLE_IDENTIFIER
            or (identity.get("cdhash"), identity.get("executable_sha256")) != before[:2]):
        raise RuntimeError("macOS bundle does not match its published signed identity")
    if developer_id:
        verify_notarization(app)
    try:
        _run_launch(app, scratch, version, launch_services=launch_services)
    finally:
        after = signed_state()
        if after != before:
            raise RuntimeError("The signed macOS executable changed during normal startup")
    mode = "Launch Services" if launch_services else "direct executable"
    print(f"Startup via {mode} and post-exit seal verified for {app.name} {version} (CDHash {after[0]})")

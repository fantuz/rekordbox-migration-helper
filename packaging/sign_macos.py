"""Sign a staged Workbench app in one protected macOS job. Run with python -I -B."""

import base64
from contextlib import contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import secrets
import shlex
import shutil
import ssl
import subprocess
import sys
import unicodedata
from uuid import UUID


TEAM = "Z5RR42UDV5"
IDENTITY = "3E52B9AE43EB0D5294E29DB4118694FB7D99CB8B"
CERT_SHA256 = "63416fcdcf2fa177aa346a85ddf8e0ca7b1090569eee332d472c4ec0e5dfd633"
ISSUER_SHA256 = "f16cd3c54c7f83cea4bf1a3e6a0819c8aaa8e4a1528fd144715f350643d2df3a"
PROFILE = "workbench-notary"
APP = "Library Workbench.app"
SECURITY = "/usr/bin/security"
CODESIGN = "/usr/bin/codesign"
XCRUN = "/usr/bin/xcrun"
HDIUTIL = "/usr/bin/hdiutil"


def run(tool, action, *args, timeout=120, combined=False, input_text=None):
    # Some Apple tools require private arguments. Keep commands, output and exception text out of CI logs.
    env = {key: os.environ[key] for key in ("HOME", "PATH", "TMPDIR", "USER", "DEVELOPER_DIR") if key in os.environ}
    try:
        result = subprocess.run(
            [tool, action, *args],
            env=env,
            stdin=subprocess.DEVNULL if input_text is None else None,
            input=input_text,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT if combined else subprocess.DEVNULL,
            timeout=timeout,
            check=True,
            text=True,
        )
    except subprocess.CalledProcessError as error:
        operation = f"{action} {args[0]}" if tool == XCRUN else action
        raise RuntimeError(f"{Path(tool).name} {operation} failed (exit {error.returncode})") from None
    except (OSError, subprocess.SubprocessError, ValueError):
        raise RuntimeError(f"{Path(tool).name} {action} failed or timed out") from None
    return result.stdout


def job_directory():
    event, ref = os.getenv("GITHUB_EVENT_NAME"), os.getenv("GITHUB_REF", "")
    manual = event == "workflow_dispatch" and ref in {"refs/heads/main", "refs/heads/codex/workbench-developer-id"}
    tag = event == "push" and re.fullmatch(r"refs/tags/v\d+\.\d+\.\d+(?:-(?:alpha|beta|rc)\.\d+)?", ref)
    temp = Path(os.getenv("RUNNER_TEMP", ""))
    if (
        sys.platform != "darwin"
        or os.getenv("GITHUB_ACTIONS") != "true"
        or os.getenv("GITHUB_REPOSITORY") != "fantuz/rekordbox-migration-helper"
        or not (tag or manual)
        or not temp.is_absolute()
        or not temp.is_dir()
        or not re.fullmatch("[a-f0-9]{40}", os.getenv("GITHUB_SHA", ""))
        or run("/usr/bin/git", "rev-parse", "HEAD").strip() != os.getenv("GITHUB_SHA")
    ):
        raise RuntimeError("Signing requires the checked-out Workbench release or approved pilot commit")
    return temp.resolve()


def normalized(value):
    return "".join(c for c in value if c not in ":-" and not c.isspace() and unicodedata.category(c) != "Cf").upper()


def credentials():
    names = ("CERTIFICATE_P12", "CERTIFICATE_PASSWORD", "SIGN_ID", "TEAM_ID", "API_ISSUER", "API_KEY_ID", "API_KEY_P8")
    values = {name: os.environ.pop("APPLE_" + name, "") for name in names}
    for name, value in values.items():
        if not value:
            raise RuntimeError("Missing APPLE_" + name)
    if normalized(values["SIGN_ID"]) != IDENTITY or normalized(values["TEAM_ID"]) != TEAM:
        raise RuntimeError("Expected the shared Workbench Developer ID Application certificate and team")
    if not values["CERTIFICATE_PASSWORD"].isascii():
        raise RuntimeError("security import requires an ASCII export password")
    if not re.fullmatch("[A-Z0-9]{10}", values["API_KEY_ID"]):
        raise RuntimeError("Invalid APPLE_API_KEY_ID")
    try:
        issuer = str(UUID(values["API_ISSUER"]))
        p12 = base64.b64decode("".join(values["CERTIFICATE_P12"].split()), validate=True)
        p8 = values["API_KEY_P8"].strip().encode("ascii")
        if not p8.startswith(b"-----BEGIN PRIVATE KEY-----"):
            p8 = base64.b64decode(b"".join(p8.split()), validate=True)
        lines = p8.strip().splitlines()
        if (
            not p12.startswith(b"\x30")
            or len(lines) < 3
            or lines[0] != b"-----BEGIN PRIVATE KEY-----"
            or lines[-1] != b"-----END PRIVATE KEY-----"
            or not base64.b64decode(b"".join(lines[1:-1]), validate=True).startswith(b"\x30")
        ):
            raise ValueError
    except ValueError:
        raise RuntimeError("Check APPLE_API_ISSUER, APPLE_CERTIFICATE_P12 and APPLE_API_KEY_P8 encoding") from None
    return p12, values["CERTIFICATE_PASSWORD"], b"\n".join(lines) + b"\n", values["API_KEY_ID"], issuer


def detach_key_volume(private):
    volume = private / "api-key"
    if volume.is_symlink():
        raise RuntimeError("Unexpected signing mount link")
    if volume.is_mount():
        run(HDIUTIL, "detach", volume)
    if volume.is_mount():
        raise RuntimeError("Signing volume still mounted")
    (private / "api-key.dmg").unlink(missing_ok=True)


def cleanup(private):
    if private.is_symlink():
        raise RuntimeError("Unexpected signing directory link")
    if not private.exists():
        return
    keychain = private / "identity.keychain-db"
    try:
        if keychain.exists():
            run(SECURITY, "delete-keychain", keychain)
    finally:
        detach_key_volume(private)
        shutil.rmtree(private)


@contextmanager
def encrypted_key(private, p8):
    # Xcode requires a seekable file. Give it a private, encrypted mount only
    # for the duration of Keychain import. Never stage the PEM on the host disk.
    image = private / "api-key.dmg"
    volume = private / "api-key"
    volume.mkdir(mode=0o700)
    unlock = secrets.token_hex(32) + "\0"
    try:
        run(
            HDIUTIL,
            "create",
            "-size",
            "24m",
            "-fs",
            "HFS+",
            "-layout",
            "NONE",
            "-volname",
            "WorkbenchImport",
            "-uid",
            str(private.stat().st_uid),
            "-gid",
            str(private.stat().st_gid),
            "-mode",
            "0700",
            "-encryption",
            "AES-256",
            "-stdinpass",
            image,
            input_text=unlock,
        )
        run(
            HDIUTIL,
            "attach",
            "-nobrowse",
            "-noautoopen",
            "-owners",
            "on",
            "-mountpoint",
            volume,
            "-stdinpass",
            image,
            input_text=unlock,
        )
        if volume.is_symlink() or not volume.is_mount():
            raise RuntimeError("Refusing key import outside the encrypted mount")
        key = volume / "notary.p8"
        fd = os.open(key, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
        try:
            if os.write(fd, p8) != len(p8):
                raise RuntimeError("Incomplete write to encrypted key volume")
        finally:
            os.close(fd)
        try:
            yield key
        finally:
            key.unlink()
    finally:
        detach_key_volume(private)


def store_credentials(chain, p8, key_id, issuer, *, offline=False):
    with encrypted_key(chain.parent, p8) as key:
        run(
            XCRUN,
            "notarytool",
            "store-credentials",
            PROFILE,
            "--keychain",
            chain,
            "--key",
            key,
            "--key-id",
            key_id,
            "--issuer",
            issuer,
            *(["--no-validate"] if offline else []),
        )


@contextmanager
def temporary_identity(private):
    p12, password, p8, key_id, issuer = credentials()
    original = shlex.split(run(SECURITY, "list-keychains", "-d", "user"))
    private.mkdir(mode=0o700)
    try:
        chain = private / "identity.keychain-db"
        ca = private / "DeveloperIDG2CA.cer"
        run(
            "/usr/bin/curl",
            "--fail",
            "--silent",
            "--max-time",
            "45",
            "--output",
            ca,
            "https://www.apple.com/certificateauthority/DeveloperIDG2CA.cer",
        )
        if sha256(ca.read_bytes()).hexdigest() != ISSUER_SHA256:
            raise RuntimeError("Unexpected Apple Developer ID G2 intermediate")
        unlock = secrets.token_hex(32)
        run(SECURITY, "create-keychain", "-p", unlock, chain)
        run(SECURITY, "set-keychain-settings", "-lut", "5400", chain)
        run(SECURITY, "unlock-keychain", "-p", unlock, chain)
        run(SECURITY, "import", ca, "-k", chain)
        export = private / "identity.p12"
        export.write_bytes(p12)
        run(SECURITY, "import", export, "-f", "pkcs12", "-P", password, "-k", chain, "-T", CODESIGN)
        export.unlink()
        run(SECURITY, "set-key-partition-list", "-S", "apple-tool:,apple:,codesign:", "-s", "-k", unlock, chain)
        run(SECURITY, "list-keychains", "-d", "user", "-s", chain, *original)
        identities = run(SECURITY, "find-identity", "-v", "-p", "codesigning", chain)
        certs = run(SECURITY, "find-certificate", "-a", "-p", chain)
        pem = re.findall(r"-----BEGIN CERTIFICATE-----.*?-----END CERTIFICATE-----", certs, re.S)
        if not re.search(rf'\b{IDENTITY}\s+"Developer ID Application: [^\n]*\({TEAM}\)"', identities) or not any(
            sha256(ssl.PEM_cert_to_DER_cert(c)).hexdigest() == CERT_SHA256 for c in pem
        ):
            raise RuntimeError("Imported identity does not match the pinned Developer ID Application and team")
        store_credentials(chain, p8, key_id, issuer)
        yield chain
    finally:
        try:
            run(SECURITY, "list-keychains", "-d", "user", "-s", *original)
        finally:
            cleanup(private)


def signing_order(app):
    """Sign native Python extensions and dependencies before enclosing frameworks and the outer bundle."""
    executable = app / "Contents/MacOS/Library Workbench"
    if app.is_symlink() or not executable.is_file() or executable.is_symlink():
        raise RuntimeError("Missing staged Workbench application")
    targets = []
    for path in app.rglob("*"):
        if path.is_symlink():
            if not path.resolve(strict=True).is_relative_to(app):
                raise RuntimeError("Unexpected external app symlink")
            continue
        if path.is_dir():
            if path.suffix in {".framework", ".app", ".xpc", ".appex"}:
                targets.append(path)
            continue
        if not path.is_file():
            raise RuntimeError("Unexpected special file in staged application")
        with path.open("rb") as f:
            magic = f.read(4).hex()
            # Universal Mach-O files and Java classes share a magic value. Use the same slice limit as macho_minos.
            universal = magic in {"cafebabe", "cafebabf"} and 1 <= int.from_bytes(f.read(4), "big") <= 16
        native = universal or magic in {"cffaedfe", "cefaedfe", "feedfacf", "feedface"}
        if path == executable:
            if not native:
                raise RuntimeError("Expected a native Workbench executable")
        elif native:
            targets.append(path)
    if not targets:
        raise RuntimeError("The staged app has no embedded runtime")
    return sorted(targets, key=lambda path: (-len(path.parts), path)) + [app]


def sign_and_submit(private, targets):
    with temporary_identity(private) as chain:
        for target in targets:
            run(
                CODESIGN,
                "--force",
                "--sign",
                IDENTITY,
                "--keychain",
                chain,
                "--options",
                "runtime",
                "--timestamp",
                target,
            )
        app = targets[-1]
        run(CODESIGN, "--verify", "--deep", "--strict", "--all-architectures", app)
        archive = private / "submission.zip"
        run("/usr/bin/ditto", "-c", "-k", "--sequesterRsrc", "--keepParent", app, archive)
        raw = run(
            XCRUN,
            "notarytool",
            "submit",
            archive,
            "--keychain-profile",
            PROFILE,
            "--keychain",
            chain,
            "--wait",
            "--timeout",
            "30m",
            "--output-format",
            "json",
            timeout=1920,
        )
        try:
            verdict = json.loads(raw)
            submission = UUID(str(verdict["id"]))
            if not submission.int or str(submission) != str(verdict["id"]).lower():
                raise ValueError
        except (ValueError, KeyError, TypeError):
            raise RuntimeError("Apple returned no usable notarization receipt") from None
        if verdict.get("status") != "Accepted":
            raise RuntimeError(f"Apple did not accept submission {submission}")
        return str(submission)


def main(cleanup_only):
    temp = job_directory()
    private = temp / "workbench-apple-keychain"
    if cleanup_only:
        cleanup(private)
        return
    staging = temp / "workbench-signing"
    app = staging / APP
    receipt = staging / "notarization-id.txt"
    if staging.is_symlink() or receipt.exists() or receipt.is_symlink():
        raise RuntimeError("Expected a fresh Workbench signing directory")
    submission = sign_and_submit(private, signing_order(app))
    # Stapling and assessment run after removing the entire signing keychain.
    run(XCRUN, "stapler", "staple", app)
    run(XCRUN, "stapler", "validate", app)
    run(CODESIGN, "--verify", "--deep", "--strict", "--all-architectures", app)
    assessment = run("/usr/sbin/spctl", "--assess", "--type", "execute", "--verbose=4", app, combined=True)
    if "source=Notarized Developer ID" not in assessment.splitlines():
        raise RuntimeError("Gatekeeper did not confirm notarization")
    with receipt.open("x", encoding="ascii") as f:
        f.write(submission + "\n")


if __name__ == "__main__":
    if sys.argv[1:] not in ([], ["--cleanup"]):
        raise SystemExit("Usage: sign_macos.py [--cleanup]")
    main(bool(sys.argv[1:]))

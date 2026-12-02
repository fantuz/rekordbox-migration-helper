"""Build and smoke-test an architecture-specific, self-contained macOS app."""
from hashlib import file_digest, sha256
import importlib.metadata
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import tempfile
from release_tools import build_version,archive_name


ROOT=Path(__file__).resolve().parents[1]
VERSION=build_version()


APP_NAME = "Library Workbench"
BUNDLE_IDENTIFIER = "org.fantuz.rekordbox-migration-helper"
BUNDLE_NAME = APP_NAME + ".app"
EXECUTABLE = "Contents/MacOS/" + APP_NAME
IDENTITY_NAME = "MACOS-BUNDLE-IDENTITY.json"


def prepare_plist(app, version):
    plist = str(app / "Contents/Info.plist")
    current = subprocess.run(
        ["/usr/bin/plutil", "-convert", "json", "-o", "-", plist],
        stdout=subprocess.PIPE, check=True,
    )
    values = json.loads(current.stdout)
    if values.get("CFBundleIdentifier") != BUNDLE_IDENTIFIER or values.get("CFBundleExecutable") != APP_NAME:
        raise RuntimeError("Unexpected macOS bundle identity from PyInstaller")
    # Finder version keys require numeric components. The manifest retains SemVer.
    numeric_version = version.split("-", 1)[0]
    values.update(CFBundleShortVersionString=numeric_version, CFBundleVersion=numeric_version)
    subprocess.run(
        ["/usr/bin/plutil", "-convert", "xml1", "-o", plist, "-"],
        input=json.dumps(values).encode("utf-8"), check=True,
    )
    subprocess.run(["/usr/bin/plutil", "-lint", plist], check=True)


def verify_bundle(app):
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
    if "Signature=adhoc" not in lines or f"Identifier={BUNDLE_IDENTIFIER}" not in lines:
        raise RuntimeError("Expected the Library Workbench ad-hoc bundle signature")
    hashes = [line.removeprefix("CDHash=").lower() for line in lines if line.startswith("CDHash=")]
    if len(hashes) != 1 or not re.fullmatch(r"[0-9a-f]{40}", hashes[0]):
        raise RuntimeError("Unable to read the signed macOS executable CDHash")
    return hashes[0]


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def seal_bundle(app, architecture, manifest):
    prepare_plist(app, manifest["version"])
    # PyInstaller has already signed the collected native code and frameworks.
    # The final metadata only changes the outer .app and its resource envelope.
    subprocess.run(["/usr/bin/codesign", "--force", "--sign", "-", "--timestamp=none", str(app)], check=True)
    return {
        "schema": 1,
        "bundle_identifier": BUNDLE_IDENTIFIER,
        "executable": BUNDLE_NAME + "/" + EXECUTABLE,
        "executable_sha256": digest(app / EXECUTABLE),
        "cdhash": verify_bundle(app),
        "architecture": architecture,
        "version": manifest["version"],
        "commit": manifest["commit"],
        "signature": "ad-hoc",
        "macos_version": manifest["macos_build"],
    }


def package_bundle(app, destination, identity):
    # Reuse the built app without duplicating it or changing its sealed contents.
    with tempfile.TemporaryDirectory(prefix=".macos-archive-", dir=app.parent) as temporary:
        staging = Path(temporary)
        payload = staging / "payload"
        payload.mkdir()
        (payload / IDENTITY_NAME).write_text(json.dumps(identity, indent=2) + "\n", encoding="utf-8")
        bundled_app = payload / BUNDLE_NAME
        archive = staging / destination.name
        app.rename(bundled_app)
        try:
            subprocess.run(["/usr/bin/ditto", "-c", "-k", "--sequesterRsrc", str(payload), str(archive)], check=True)
        finally:
            bundled_app.rename(app)

        extracted = staging / "extracted"
        extracted.mkdir()
        subprocess.run(["/usr/bin/ditto", "-x", "-k", str(archive), str(extracted)], check=True)
        unpacked_app = extracted / BUNDLE_NAME
        packaged_identity = json.loads((extracted / IDENTITY_NAME).read_text(encoding="utf-8"))
        if (packaged_identity != identity or verify_bundle(unpacked_app) != identity["cdhash"]
                or digest(unpacked_app / EXECUTABLE) != identity["executable_sha256"]):
            raise RuntimeError("Extracted macOS bundle does not match its signed identity")

        env = os.environ.copy()
        for key in ("PYTHONPATH", "PYTHONHOME", "DYLD_LIBRARY_PATH", "LD_LIBRARY_PATH"):
            env.pop(key, None)
        env.update(PATH="/usr/bin:/bin:/usr/sbin:/sbin", LIBRARY_WORKBENCH_NO_BROWSER="1")
        subprocess.run([str(unpacked_app / EXECUTABLE), "--smoke-test"], cwd=extracted, env=env, check=True)
        checksum = digest(archive)
        archive.replace(destination)
    destination.with_suffix(".sha256").write_text(checksum + "  " + destination.name + "\n", encoding="utf-8")


def main():
    if sys.platform!="darwin":raise RuntimeError("Build this application on a macOS runner")
    architecture=platform.machine()
    if architecture not in ("arm64","x86_64"):raise RuntimeError("Unsupported macOS architecture")
    expected=os.environ.get("LIBRARY_WORKBENCH_EXPECTED_ARCH")
    if expected and architecture!=expected:raise RuntimeError("The native runner architecture does not match its package artifact")
    build=ROOT/".build/macos"/architecture
    dist=build/"dist"
    command=[sys.executable,"-m","PyInstaller","--noconfirm","--clean","--windowed","--onedir",
             "--name",APP_NAME,"--distpath",str(dist),"--workpath",str(build/"work"),
             "--specpath",str(build),"--target-architecture",architecture,
             "--osx-bundle-identifier",BUNDLE_IDENTIFIER,
             "--add-data",str(ROOT/"static")+":static","--add-data",str(ROOT/'docs')+':docs',"--collect-all","markdown_it","--collect-all","pyrekordbox",
             "--collect-all","sqlcipher3","--copy-metadata","sqlcipher3-wheels",
             "--hidden-import","sqlcipher3.dbapi2","--collect-all","tinytag","--collect-all","keyring",str(ROOT/"desktop_launcher.py")]
    # Insert data arguments before the entry point; Python's -m invocation stays intact.
    for name in ("LICENSE","THIRD-PARTY-NOTICES.txt","README.md","CHANGELOG.md","SECURITY.md","CONTRIBUTING.md"):
        if (ROOT/name).is_file():command[-1:-1]=["--add-data",str(ROOT/name)+":."]
    subprocess.run(command,cwd=ROOT,env={**os.environ,"PYINSTALLER_STRICT_BUNDLE_CODESIGN_ERROR":"1"},check=True)
    app=dist/BUNDLE_NAME
    validation=build/"MACOS-VALIDATION.json"
    subprocess.run([sys.executable,str(ROOT/"packaging/smoke_desktop.py"),"--macos-app",str(app),"--report",str(validation)],cwd=ROOT,check=True)
    manifest={"application":"Library Workbench","version":VERSION,"platform":"macos-"+architecture,
              "python":platform.python_version(),"macos_build":platform.mac_ver()[0],"macos_runtime_test":"passed",
              "signing":"ad-hoc; not Apple Developer ID signed or notarized","rekordbox_restore":"not exercised",
              "commit":os.environ.get("GITHUB_SHA"),"runtime_validation":json.loads(validation.read_text(encoding="utf-8")),
              "dependencies":[{"name":d.metadata["Name"],"version":d.version} for d in importlib.metadata.distributions()],
              "application_sources":{str(path.relative_to(ROOT)):sha256(path.read_bytes()).hexdigest() for path in [*ROOT.glob("*.py"),*list((ROOT/"static").glob("*")),*list((ROOT/'docs').glob('*')),*[ROOT/name for name in ('README.md','CHANGELOG.md','SECURITY.md','CONTRIBUTING.md')]] if path.is_file() and not path.name.startswith("test_")}}
    resources=app/"Contents/Resources"
    (resources/"VERSION").write_text(VERSION+"\n",encoding="utf-8")
    (resources/"BUILD-MANIFEST.json").write_text(json.dumps(manifest,indent=2),encoding="utf-8")
    (resources/"START HERE.txt").write_text(
        "LIBRARY WORKBENCH "+VERSION+" — macOS "+architecture+"\n\n"
        "Extract the ZIP and open Library Workbench.app. The interface opens in\n"
        "your default browser. Python and application dependencies are bundled.\n"
        "Workspaces are saved under ~/Library/Application Support/LibraryWorkbench.\n"
        "Use Stop local application in the browser footer when finished.\n\n"
        "This application passed automated native macOS runtime checks. It is ad-hoc\n"
        "signed, not Developer ID signed or notarized. macOS may restrict opening it.\n"
        "No rekordbox restore compatibility is claimed. Keep a separate untouched\n"
        "backup before generating transformed files and test restores in isolation.\n",encoding="utf-8")
    identity = seal_bundle(app, architecture, manifest)
    output=ROOT/"releases";output.mkdir(exist_ok=True)
    destination=output/archive_name(VERSION,'macos-'+architecture)
    package_bundle(app, destination, identity)
    print(destination)


if __name__=="__main__":main()

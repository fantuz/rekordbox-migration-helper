"""Build and smoke-test an architecture-specific, self-contained macOS app."""
from hashlib import sha256
import importlib
import importlib.metadata
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import ssl
import sys
import tempfile
from release_tools import build_version,archive_name
from license_inventory import write_license_inventory
from runtime_versions import pinned_python
from native_dependencies import REPLACEMENT
from macho_minos import MINIMUM_MACOS, NUMPY_PLATFORMS, check_bundle, version_text
from check_macos_launch import (
    APP_NAME, BUNDLE_IDENTIFIER, BUNDLE_NAME, EXECUTABLE, IDENTITY_NAME, check_launch, digest, verify_bundle,
)


ROOT=Path(__file__).resolve().parents[1]
VERSION=build_version()
INTEL_PYTHON = pinned_python("macos-x86_64")  # python-runtimes.json; the setup-python matrix row must match.
INTEL_OPENSSL_35_MIN_PATCH = 9


def require_intel_runtime(runtime, source):
    """Intel legacy-floor bridge: exact CPython, maintained OpenSSL 3.5 line."""
    if not isinstance(runtime, dict):
        raise RuntimeError(f"{source} did not report the Intel Python and OpenSSL runtime")
    if (runtime.get("architecture"), runtime.get("implementation"), runtime.get("python")) != (
            "x86_64", "CPython", INTEL_PYTHON):
        raise RuntimeError(f"{source} must use Intel x86_64 CPython {INTEL_PYTHON}: {runtime!r}")
    openssl = runtime.get("openssl")
    match = re.fullmatch(r"OpenSSL 3\.5\.([0-9]{1,3})(?: .*)?", openssl) if isinstance(openssl, str) else None
    if not match or int(match[1]) < INTEL_OPENSSL_35_MIN_PATCH:
        raise RuntimeError(f"{source} must use OpenSSL 3.5.{INTEL_OPENSSL_35_MIN_PATCH} or later in the 3.5 LTS line: {openssl!r}")


def require_matching_intel_frozen_runtime(build, frozen):
    require_intel_runtime(frozen, "Frozen macOS app")
    if frozen != build:
        raise RuntimeError(f"Frozen macOS app runtime differs from the checked build interpreter: {frozen!r} != {build!r}")


def install_portable_numpy(architecture):
    """Replace the build's NumPy with the same release's wheel for the oldest supported macOS.

    On a current runner pip picks the newest wheel, whose binaries need macOS 14 (Accelerate's
    ILP64 LAPACK). The OpenBLAS wheels for the declared minimum run on every supported version.
    """
    tag = NUMPY_PLATFORMS[architecture]
    version = importlib.metadata.version("numpy")
    release = f"{sys.version_info.major}.{sys.version_info.minor}"
    python = release.replace(".", "")
    with tempfile.TemporaryDirectory(prefix="workbench-numpy-") as folder:
        subprocess.run(
            [sys.executable, "-m", "pip", "download", "--no-deps", "--only-binary=:all:", "--platform", tag,
             "--python-version", release, "--implementation", "cp", "--abi", "cp" + python,
             "--dest", folder, "numpy==" + version],
            check=True,
        )
        wheels = list(Path(folder).glob("numpy-*.whl"))
        if len(wheels) != 1 or not wheels[0].name.endswith(f"-{tag}.whl"):
            raise RuntimeError(f"Expected one NumPy {version} wheel for {tag}")
        subprocess.run(
            [sys.executable, "-m", "pip", "install", "--no-deps", "--no-index", "--force-reinstall", str(wheels[0])],
            check=True,
        )
    importlib.invalidate_caches()
    installed = importlib.metadata.distribution("numpy")
    if installed.version != version or f"Tag: cp{python}-cp{python}-{tag}" not in (installed.read_text("WHEEL") or ""):
        raise RuntimeError(f"NumPy {version} for {tag} was not installed")


def prepare_plist(app, version, architecture):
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
    values.update(CFBundleShortVersionString=numeric_version, CFBundleVersion=numeric_version,
                  LSMinimumSystemVersion=version_text(MINIMUM_MACOS[architecture]))
    subprocess.run(
        ["/usr/bin/plutil", "-convert", "xml1", "-o", plist, "-"],
        input=json.dumps(values).encode("utf-8"), check=True,
    )
    subprocess.run(["/usr/bin/plutil", "-lint", plist], check=True)


def seal_bundle(app, architecture, manifest):
    prepare_plist(app, manifest["version"], architecture)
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


def package_bundle(app, destination, identity, *, developer_id=False):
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
        if packaged_identity != identity:
            raise RuntimeError("Extracted macOS bundle does not match its signed identity")
        check_launch(unpacked_app, staging / "launch", identity["version"], identity=identity, developer_id=developer_id)
        checksum = digest(archive)
        archive.replace(destination)
    destination.with_suffix(".sha256").write_text(checksum + "  " + destination.name + "\n", encoding="utf-8")


def main():
    if sys.platform!="darwin":raise RuntimeError("Build this application on a macOS runner")
    architecture=platform.machine()
    if architecture not in ("arm64","x86_64"):raise RuntimeError("Unsupported macOS architecture")
    expected=os.environ.get("LIBRARY_WORKBENCH_EXPECTED_ARCH")
    if expected and architecture!=expected:raise RuntimeError("The native runner architecture does not match its package artifact")
    build_runtime={"architecture":architecture,"implementation":platform.python_implementation(),
                   "python":platform.python_version(),"openssl":ssl.OPENSSL_VERSION}
    if architecture == "x86_64":
        require_intel_runtime(build_runtime, "Build interpreter")
    build=ROOT/".build/macos"/architecture
    dist=build/"dist"
    build.mkdir(parents=True, exist_ok=True)
    version_path = build / "VERSION"
    version_path.write_text(VERSION + "\n", encoding="utf-8")
    install_portable_numpy(architecture)
    command=[sys.executable,"-m","PyInstaller","--noconfirm","--clean","--windowed","--onedir",
             "--name",APP_NAME,"--distpath",str(dist),"--workpath",str(build/"work"),
             "--specpath",str(build),"--target-architecture",architecture,
             "--osx-bundle-identifier",BUNDLE_IDENTIFIER,
             "--runtime-hook",str(ROOT/"packaging/macos_runtime_hook.py"),
             "--add-data",str(ROOT/"static")+":static","--add-data",str(ROOT/'docs')+':docs',
             "--add-data",str(version_path)+":.","--collect-all","markdown_it","--collect-all","pyrekordbox",
             "--collect-all","sqlcipher3","--copy-metadata","sqlcipher3",
             "--hidden-import","sqlcipher3.dbapi2","--collect-all","tinytag","--collect-all","keyring",str(ROOT/"desktop_launcher.py")]
    # Insert data arguments before the entry point; Python's -m invocation stays intact.
    for name in ("LICENSE","THIRD-PARTY-NOTICES.txt","README.md","CHANGELOG.md","SECURITY.md","CONTRIBUTING.md"):
        if (ROOT/name).is_file():command[-1:-1]=["--add-data",str(ROOT/name)+":."]
    subprocess.run(command,cwd=ROOT,env={**os.environ,"PYINSTALLER_STRICT_BUNDLE_CODESIGN_ERROR":"1"},check=True)
    app=dist/BUNDLE_NAME
    # Fail before testing or publishing a bundle that would quit on a macOS version it claims to support.
    highest,binaries=check_bundle(app,architecture)
    minimum=version_text(MINIMUM_MACOS[architecture])
    print(f"{binaries} {architecture} binaries need at most macOS {version_text(highest)}; declared minimum {minimum}")
    validation=build/"MACOS-VALIDATION.json"
    subprocess.run([sys.executable,str(ROOT/"packaging/smoke_desktop.py"),"--macos-app",str(app),"--report",str(validation)],cwd=ROOT,check=True)
    runtime_validation=json.loads(validation.read_text(encoding="utf-8"))
    if architecture == "x86_64":
        require_matching_intel_frozen_runtime(build_runtime, runtime_validation.get("macos_frozen_runtime"))
    # Reject runtime changes to the initial seal before writing final release metadata.
    verify_bundle(app)
    resources=app/"Contents/Resources"
    # #218: also the licence texts of the bundled native libraries; an uncatalogued one stops the build.
    license_inventory=write_license_inventory(resources/"licenses",bundle=app)
    manifest={"application":"Library Workbench","version":VERSION,"platform":"macos-"+architecture,
              "python":platform.python_version(),"macos_build":platform.mac_ver()[0],"macos_runtime_test":"passed",
              "openssl_build":ssl.OPENSSL_VERSION,"python_license_inventory":license_inventory,
              "macos_minimum":minimum,"macos_binary_minimum":version_text(highest),
              "signing":"ad-hoc; not Apple Developer ID signed or notarized","rekordbox_restore":"not exercised",
              "commit":os.environ.get("GITHUB_SHA"),"runtime_validation":runtime_validation,
              "sqlcipher_provider":REPLACEMENT,
              "dependencies":[{"name":d.metadata["Name"],"version":d.version} for d in importlib.metadata.distributions()],
              "application_sources":{str(path.relative_to(ROOT)):sha256(path.read_bytes()).hexdigest() for path in [*ROOT.glob("*.py"),*list((ROOT/"static").glob("*")),*list((ROOT/'docs').glob('*')),*[ROOT/name for name in ('README.md','CHANGELOG.md','SECURITY.md','CONTRIBUTING.md')]] if path.is_file() and not path.name.startswith("test_")}}
    (resources/"BUILD-MANIFEST.json").write_text(json.dumps(manifest,indent=2),encoding="utf-8")
    (resources/"START HERE.txt").write_text(
        "LIBRARY WORKBENCH "+VERSION+" — macOS "+architecture+"\n\n"
        "Requires macOS "+minimum+" or later.\n\n"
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

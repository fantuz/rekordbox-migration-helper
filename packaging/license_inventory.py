"""Save verbatim notice files from the Python environment used to freeze the app."""
from base64 import urlsafe_b64encode
from hashlib import sha256
from importlib import metadata
import json
from pathlib import Path, PurePosixPath
import re
import sys
import sysconfig


# These are installed, imported dependencies with recorded license omissions in
# older frozen releases, plus the primary runtime dependencies. This is a lower
# bound, not a claim that every native or frozen component is covered.
REQUIRED_PYTHON_NOTICES = frozenset({
    "bidict", "construct", "flask", "jinja2", "keyring", "lxml", "markdown-it-py",
    "numpy", "psutil", "pyinstaller", "pyrekordbox", "sqlalchemy",
    "sqlcipher3-wheels", "tinytag",
})
NATIVE_LICENSES = Path(__file__).resolve().with_name("native-licenses")
VENDORED_LICENSES = Path(__file__).resolve().with_name("vendored-licenses")
SHARED_LIBRARY = re.compile(r"\.(?:so(?:\.[0-9]+)*|dylib|dll)\Z")
PYTHON_EXTENSION = re.compile(r"\.(?:cpython-[0-9]+[^/]*|abi3)\.so\Z")
NOTICE_NAME = re.compile(r"(?:authors|copying|copyright|licen[cs]es?|notices?)(?:$|[._-])", re.I)
SAFE_COMPONENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+!-]*\Z")
MAX_NOTICE_BYTES = 2 * 1024 * 1024


def canonical_name(name):
    return re.sub(r"[-_.]+", "-", name).lower()


def safe_relative(value):
    value = str(value)
    relative = PurePosixPath(value)
    if (
        not value or "\\" in value or ":" in value or not relative.parts or relative.is_absolute()
        or relative.as_posix() != value or any(part in (".", "..") for part in relative.parts)
    ):
        raise RuntimeError(f"Unsafe license metadata path: {value!r}")
    return relative


def package_notices(distribution):
    """Return RECORD-relative paths and byte-for-byte notices."""
    base = distribution.locate_file("").resolve()
    declared = {safe_relative(name) for name in distribution.metadata.get_all("License-File", [])}
    seen_declared = set()
    found = {}
    for entry in distribution.files or ():
        candidate = PurePosixPath(str(entry))
        parts = candidate.parts
        # Wheel licenses directories may contain files not named LICENSE;
        # legacy wheels also place named notices directly in dist-info or the
        # package tree. Those must still be owned by this wheel's RECORD.
        in_dist_info = len(parts) >= 2 and parts[0].endswith(".dist-info")
        license_dir = in_dist_info and len(parts) >= 3 and parts[1] == "licenses"
        tail = PurePosixPath(*parts[(2 if license_dir else 1):]) if in_dist_info else candidate
        declared_file = in_dist_info and tail in declared
        legacy_notice = NOTICE_NAME.match(candidate.name) and candidate.suffix.lower() not in {
            ".py", ".pyc", ".pyo", ".so", ".pyd", ".dll", ".dylib",
        }
        if not (license_dir or declared_file or legacy_notice):
            continue
        relative = safe_relative(entry)
        source = distribution.locate_file(entry)
        if source.is_symlink() or not source.resolve().is_relative_to(base) or not source.is_file():
            raise RuntimeError(f"License listed by {distribution.metadata['Name']} is not a local regular file: {relative}")
        if not 0 < source.stat().st_size <= MAX_NOTICE_BYTES:
            raise RuntimeError(f"Invalid license text size for {distribution.metadata['Name']}: {relative}")
        data = source.read_bytes()
        if not data.strip() or len(data) > MAX_NOTICE_BYTES:
            raise RuntimeError(f"Invalid license text for {distribution.metadata['Name']}: {relative}")
        record_hash = entry.hash
        if record_hash is not None and record_hash.mode == "sha256":
            actual = urlsafe_b64encode(sha256(data).digest()).rstrip(b"=").decode("ascii")
            if actual != record_hash.value:
                raise RuntimeError(f"License does not match the wheel's RECORD: {relative}")
        found[relative] = data
        if declared_file:
            seen_declared.add(tail)
    if missing := sorted(declared - seen_declared):
        raise RuntimeError(f"{distribution.metadata['Name']} has uninstalled declared license files: {missing}")
    return found


def native_catalogue():
    return json.loads((NATIVE_LICENSES / "components.json").read_text(encoding="utf-8"))


def native_components(names, catalogue=None):
    """Map a package's shared libraries to catalogued components (#218); refuse one the catalogue lacks.

    ``names`` are paths inside the package. Python extension modules are left out: their own
    distribution's notices cover them, except SQLCipher and OpenSSL inside sqlcipher3, which the
    catalogue lists for every package.
    """
    catalogue = catalogue or native_catalogue()
    rules = [(re.compile(rule["pattern"]), rule["component"]) for rule in catalogue["libraries"]]
    found = {component: [] for component in catalogue["always"]}
    unknown = []
    for name in sorted(str(value).replace("\\", "/") for value in names):
        base = name.rsplit("/", 1)[-1]
        if not SHARED_LIBRARY.search(base) or PYTHON_EXTENSION.search(base):
            continue
        component = next((component for pattern, component in rules if pattern.fullmatch(base)), None)
        if component is None:
            unknown.append(name)
        else:
            found.setdefault(component, []).append(name)
    if unknown:
        raise RuntimeError(
            "Bundled native libraries without a catalogued licence (add them to packaging/native-licenses): "
            + ", ".join(unknown)
        )
    return found


def copy_native_notices(destination, names, copy):
    catalogue = native_catalogue()
    entries = []
    for key, libraries in sorted(native_components(names, catalogue).items()):
        component = catalogue["components"][key]
        entry = {"component": key, "name": component["name"], "license": component["license"], "libraries": libraries,
                 "notices": [copy(PurePosixPath("native", key, name), (NATIVE_LICENSES / name).read_bytes())
                             for name in component["files"]]}
        if "covered_by" in component:
            entry["covered_by"] = component["covered_by"]
        entries.append(entry)
    return entries


def copy_vendored_notices(copy):
    """The licence texts of source code copied from other projects; every package includes that code."""
    catalogue = json.loads((VENDORED_LICENSES / "sources.json").read_text(encoding="utf-8"))
    return [{"source": key, "name": source["name"], "license": source["license"], "origin": source["origin"],
             "modules": source["modules"],
             "notices": [copy(PurePosixPath("vendored", key, name), (VENDORED_LICENSES / name).read_bytes())
                         for name in source["files"]]}
            for key, source in sorted(catalogue["sources"].items())]


def bundle_files(bundle):
    return [path.relative_to(bundle).as_posix() for path in Path(bundle).rglob("*") if path.is_file() or path.is_symlink()]


def copier(destination):
    def copy(path, data):
        target = destination.joinpath(*path.parts)
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as output:
            output.write(data)
        return {"path": path.as_posix(), "sha256": sha256(data).hexdigest()}
    return copy


def write_native_inventory(destination, names=()):
    """For the Windows package, whose CPython carries its own LICENSE.txt: copy only the native notices."""
    destination.mkdir(parents=True, exist_ok=False)
    copy = copier(destination)
    entries = copy_native_notices(destination, names, copy)
    report = {"schema": 1, "scope": "Native components no Python distribution's notices cover, and vendored source code",
              "native_components": entries, "vendored_sources": copy_vendored_notices(copy)}
    (destination / "INDEX.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return entries


def write_license_inventory(destination, *, distributions=None, python_license=None, required=None, bundle=None):
    """Copy and index notices under a new, package-local directory."""
    if required is None:
        required = REQUIRED_PYTHON_NOTICES | ({"cffi"} if sys.platform == "linux" else set())
    if distributions is None:
        distributions = metadata.distributions()
    if python_license is None:
        python_license = Path(sysconfig.get_path("stdlib")) / "LICENSE.txt"
    # This is the official CPython runtime's installed PSF license, not a
    # generic replacement and not a license for everything CPython links.
    runtime_text = python_license.read_bytes()
    if not runtime_text.strip() or len(runtime_text) > MAX_NOTICE_BYTES:
        raise RuntimeError("Invalid installed CPython LICENSE.txt")

    packages = {}
    for distribution in distributions:
        original_name = distribution.metadata["Name"]
        version = distribution.version
        name = canonical_name(original_name)
        if not all(SAFE_COMPONENT.fullmatch(field) for field in (name, version)):
            raise RuntimeError(f"Invalid name or version in license metadata: {original_name!r} {version!r}")
        if name in packages:
            raise RuntimeError(f"Multiple installed versions of {original_name}")
        packages[name] = (original_name, version, package_notices(distribution))
    missing = sorted(name for name in required if name not in packages or not packages[name][2])
    if missing:
        raise RuntimeError(f"Required Python license texts missing: {', '.join(missing)}")

    # Scan before writing: the licences folder lives inside the bundle.
    names = bundle_files(bundle) if bundle is not None else ()
    destination.mkdir(parents=True, exist_ok=False)
    copy = copier(destination)

    native = copy_native_notices(destination, names, copy)
    report = {
        "schema": 1,
        "scope": "Installed Python runtime and build-environment Python distributions, and the native components"
                 " listed under native_components (#218)",
        "cpython_license": copy(PurePosixPath("cpython/LICENSE.txt"), runtime_text),
        "native_components": native,
        "vendored_sources": copy_vendored_notices(copy),
        "distributions": [],
    }
    for name, (original_name, version, files) in sorted(packages.items()):
        root = PurePosixPath("python-packages", name, version)
        report["distributions"].append({
            "name": original_name,
            "version": version,
            "notices": [copy(root / relative, files[relative]) for relative in sorted(files)],
        })
    (destination / "INDEX.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return {
        "index": "licenses/INDEX.json",
        "sha256": sha256((destination / "INDEX.json").read_bytes()).hexdigest(),
        "native_scope": "shared libraries matched to packaging/native-licenses; SQLCipher and OpenSSL in sqlcipher3",
    }

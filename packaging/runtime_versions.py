"""The CPython pinned for each package and the native versions a package measured inside itself (#216, #217).

Each native job runs the packaged app's own smoke test, which reports ``runtime_versions``: the CPython,
OpenSSL and SQLite the package actually loaded, and the SQLCipher, SQLite and OpenSSL built into
sqlcipher3. A release refuses a package that did not record them, that runs another CPython than
``python-runtimes.json`` pins for it, or that falls below the floors below.
"""

import json
from pathlib import Path
import re

PINS_FILE = Path(__file__).resolve().with_name("python-runtimes.json")
PLATFORMS = ("windows-x64", "macos-arm64", "macos-x86_64", "linux-x86_64")
REQUIRED = ("python", "implementation", "openssl", "sqlite", "sqlcipher", "sqlcipher_sqlite")

# Floors are what 1.9.0 shipped, so a build can only stay level or move up. They do not say that these
# versions are free of known issues: SQLite 3.54.0 fixed ten CVEs (#217) and sqlcipher3-wheels 0.5.7, the
# newest on PyPI, still bundles SQLite 3.51.1 and OpenSSL 3.6.0.
MINIMUM_SQLITE = (3, 50, 4)
MINIMUM_SQLCIPHER_SQLITE = (3, 51, 1)
# Windows and macOS packages bundle the CPython installer's OpenSSL; it must be the maintained 3.5 LTS line.
# Linux loads the build image's vendor-patched OpenSSL 1.1.1k (AlmaLinux 8), recorded but not checked here.
OPENSSL_LTS_PLATFORMS = frozenset({"windows-x64", "macos-arm64", "macos-x86_64"})
MINIMUM_OPENSSL_35_PATCH = 9


def python_pins(path=PINS_FILE):
    """Return the pin file, refusing a missing platform, a version that is not exact, or a second series."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    series = data.get("series") if isinstance(data, dict) else None
    platforms = data.get("platforms") if isinstance(data, dict) else None
    if not isinstance(series, str) or not re.fullmatch(r"[0-9]+\.[0-9]+", series) or not isinstance(platforms, dict):
        raise ValueError(f"{path} needs a series such as 3.13 and one version per platform")
    if set(platforms) != set(PLATFORMS):
        raise ValueError(f"{path} must pin exactly {', '.join(PLATFORMS)}")
    for target, version in platforms.items():
        if not isinstance(version, str) or not re.fullmatch(re.escape(series) + r"\.[0-9]+", version):
            raise ValueError(f"{path} pins {target} to {version!r}, not an exact {series}.x version")
    if len(set(platforms.values())) != 1:
        raise ValueError(f"{path} must pin the same CPython patch release on all four platforms")
    return data


def pinned_python(target, path=PINS_FILE):
    return python_pins(path)["platforms"][target]


def version_tuple(text):
    match = re.match(r"([0-9]+)\.([0-9]+)\.([0-9]+)", text) if isinstance(text, str) else None
    return tuple(int(part) for part in match.groups()) if match else None


def dotted(values):
    return ".".join(str(value) for value in values)


def require_measurement(measured, source):
    """Check the fields every package must record and the SQLite floors; return the measurement."""
    if not isinstance(measured, dict):
        raise ValueError(f"{source} did not record the runtime versions measured inside the package")
    for field in REQUIRED:
        if not isinstance(measured.get(field), str) or not measured[field].strip():
            raise ValueError(f"{source} did not record {field} in its runtime versions")
    if measured["implementation"] != "CPython":
        raise ValueError(f"{source} must run CPython, not {measured['implementation']}")
    for field, label, floor in (
        ("sqlite", "SQLite", MINIMUM_SQLITE),
        ("sqlcipher_sqlite", "SQLCipher's SQLite", MINIMUM_SQLCIPHER_SQLITE),
    ):
        found = version_tuple(measured[field])
        if found is None or found < floor:
            raise ValueError(f"{source} bundles {label} {measured[field]}, below the minimum {dotted(floor)}")
    return measured


def manifest_runtime_versions(manifest):
    """Windows keeps its smoke report under windows_validation; Linux and macOS under runtime_validation."""
    for key in ("windows_validation", "runtime_validation"):
        report = manifest.get(key)
        if isinstance(report, dict) and "runtime_versions" in report:
            return report["runtime_versions"]
    return None


def check_manifest(manifest, target, path=PINS_FILE):
    """Refuse a package whose measured runtime is missing, unpinned, or below a floor."""
    source = f"The {target} package"
    measured = require_measurement(manifest_runtime_versions(manifest), source)
    pinned = pinned_python(target, path)
    if measured["python"] != pinned:
        raise ValueError(f"{source} runs CPython {measured['python']}; python-runtimes.json pinned {pinned}")
    if target in OPENSSL_LTS_PLATFORMS:
        match = re.fullmatch(r"OpenSSL 3\.5\.([0-9]{1,3})(?: .*)?", measured["openssl"])
        if not match or int(match[1]) < MINIMUM_OPENSSL_35_PATCH:
            raise ValueError(
                f"{source} must bundle OpenSSL 3.5.{MINIMUM_OPENSSL_35_PATCH} or later in the 3.5 LTS line, "
                f"not {measured['openssl']!r}"
            )
    return measured

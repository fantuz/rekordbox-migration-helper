"""Check the shared CPython patch against published stable releases in the existing weekly audit."""

import json
import re
from urllib.request import Request, urlopen

from runtime_versions import python_pins, version_tuple

RELEASES = "https://www.python.org/api/v2/downloads/release/?is_published=true"


def check_release(pins, releases, check_url):
    series = pins["series"]
    pinned = pins["platforms"]["windows-x64"]
    pattern = re.compile(r"Python (" + re.escape(series) + r"\.[0-9]+)")
    stable = {
        match[1]
        for row in releases
        if row.get("is_published") and not row.get("pre_release") and (match := pattern.fullmatch(row["name"]))
    }
    if pinned not in stable:
        raise RuntimeError(f"Cannot confirm CPython {pinned} in the published stable release feed")
    latest = max(stable, key=version_tuple)
    if pinned != latest:
        raise RuntimeError(f"CPython {latest} is available. Review the {pinned} pins, digests and platform support.")
    root = f"https://www.python.org/ftp/python/{pinned}/"
    check_url(root + f"python-{pinned}-embed-amd64.zip")
    check_url(root + f"Python-{pinned}.tar.xz")
    return pinned


def require_artifact(url):
    with urlopen(Request(url, method="HEAD"), timeout=30) as response:
        if response.status != 200 or response.headers.get_content_type() == "text/html":
            raise RuntimeError(f"Expected a downloadable CPython artifact at {url}")


if __name__ == "__main__":
    with urlopen(RELEASES, timeout=30) as response:
        releases = json.load(response)
    print("Confirmed stable CPython release and package URLs", check_release(python_pins(), releases, require_artifact))

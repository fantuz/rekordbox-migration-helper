"""Create and resume a synthetic saved session through the installed Workbench API."""

from contextlib import closing
from hashlib import sha256
from pathlib import Path
import time
from zipfile import ZipFile


def _inputs(root):
    from lxml import etree
    from native_export import mutable_copy
    from test_export_verification import ExportFixture

    # Match the two-track paired import in check_preparation_inventory_ui.
    fixture = ExportFixture()
    try:
        fixture.setUp()
        with closing(mutable_copy(fixture.master)) as db:
            for field in ("AnalysisDataPath", "ImagePath", "DeviceID", "created_at", "ComposerID", "LabelID"):
                db.execute("ALTER TABLE djmdContent ADD COLUMN " + field + " TEXT")
            db.executescript("""
                ALTER TABLE djmdContent ADD COLUMN Analysed INTEGER;
                ALTER TABLE djmdContent ADD COLUMN BitDepth INTEGER;
                CREATE TABLE djmdLabel(ID TEXT,Name TEXT);
                ALTER TABLE djmdPlaylist ADD COLUMN Attribute INTEGER;
                CREATE TABLE contentFile(Path TEXT,rb_local_deleted INTEGER);
                CREATE TABLE djmdHistory(ID TEXT,DateCreated TEXT,rb_local_deleted INTEGER);
                CREATE TABLE djmdSongHistory(ContentID TEXT,HistoryID TEXT,rb_local_deleted INTEGER);
            """)
            db.commit()
        backup, xml = root / "original.zip", root / "original.xml"
        with ZipFile(backup, "x") as archive:
            archive.write(fixture.master, "master.db")
            archive.writestr("contents.xml", '<ROOT><VALUE name="CONTENT_NUM" val="2"/></ROOT>')
        document = etree.parse(str(fixture.xml))
        for record in document.findall(".//COLLECTION/TRACK"):
            record.set("Size", "100")
            record.set("TotalTime", "180")
        with xml.open("xb") as stream:
            document.write(stream, encoding="utf-8")
        return {"zip": str(backup.resolve()), "xml": str(xml.resolve())}
    finally:
        fixture.doCleanups()


def wait_for_job(request, started):
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        job = request("/api/tasks/" + started["job"])
        if job["status"] == "complete":
            return job["result"]
        if job["status"] in ("error", "cancelled"):
            raise RuntimeError("Workbench could not complete the synthetic workspace operation")
        time.sleep(0.2)
    raise RuntimeError("Workspace operation timed out")


def _headers(session):
    return {"X-Workbench-Workspace": session["id"], "X-Workbench-Revision": session["revision"]}


def _check(request, expected):
    session = request("/api/status")["session"]
    if not session or session["id"] != expected["session"] or session["name"] != expected["name"]:
        raise RuntimeError("Saved workspace identity or name changed")
    if session["counts"]["tracks"] != 2 or session["counts"]["xml_tracks"] != 2:
        raise RuntimeError("The paired library no longer contains both tracks")
    fingerprints = session["metadata"]["input_fingerprints"]
    if {kind: record["sha256"] for kind, record in fingerprints.items()} != expected["inputs"]:
        raise RuntimeError("A synthetic linked original changed")
    if not any(
        row["id"] == expected["snapshot"] and row["digest"] == expected["digest"]
        for row in request("/api/lab")["snapshots"]
    ):
        raise RuntimeError("The original snapshot is missing or its digest changed")
    detail = request("/api/lab/track?snapshot=" + expected["snapshot"] + "&track_id=a")
    if (
        detail["scope"] != "session:" + session["id"]
        or detail["snapshot_label"] != expected["name"]
        or detail["overrides"]["comment"]["value"] != expected["comment"]
        or session["metadata_override_fields"] != 1
    ):
        raise RuntimeError("Saved snapshot or working comment did not survive")
    if request("/api/presets")["presets"].get(expected["name"]) != expected["preset"]:
        raise RuntimeError("Saved filter preset changed")


def seed(request, root):
    inputs = _inputs(root)
    digests = {k: sha256(Path(v).read_bytes()).hexdigest() for k, v in inputs.items()}
    sid = wait_for_job(request, request("/api/import/local", inputs))["session"]
    session = request("/api/status")["session"]
    name = "Evening set 日本"
    renamed = request("/api/session/name", {"name": name}, _headers(session))["session"]
    result = wait_for_job(
        request, request("/api/lab/snapshots", {"source": "session", "label": name}, _headers(renamed))
    )
    snapshot = result["id"]
    detail = request("/api/lab/track?snapshot=" + snapshot + "&track_id=a")
    comment = "Keep this cue ✓"
    request(
        "/api/lab/overrides",
        {
            "snapshot": snapshot,
            "track_id": "a",
            "field": "comment",
            "value": comment,
            "edit_revision": detail["edit_revision"],
        },
    )
    preset = {"q": "Song a", "genre": "House"}
    request("/api/presets", {"name": name, "criteria": preset})
    expected = {
        "session": sid,
        "name": name,
        "snapshot": snapshot,
        "digest": result["digest"],
        "comment": comment,
        "preset": preset,
        "inputs": digests,
    }
    _check(request, expected)
    return expected


def reopen(request, expected):
    sid = expected["session"]
    saved = request("/api/sessions")["sessions"]
    if not any(s["id"] == sid and s["name"] == expected["name"] and s["available"] for s in saved):
        raise RuntimeError("The saved workspace is missing or unavailable")
    if wait_for_job(request, request("/api/sessions/" + sid + "/resume", {}))["session"] != sid:
        raise RuntimeError("Workbench resumed a different session")
    _check(request, expected)

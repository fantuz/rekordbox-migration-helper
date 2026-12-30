"""Offline rekordbox review, with streaming inputs and reversible decisions."""
from collections import Counter, defaultdict
from contextlib import closing
from hashlib import sha256
from pathlib import Path
from urllib.parse import unquote, urlsplit
from xml.parsers import expat
import json
from user_message import UserMessage, UserText
import ntpath
import os
import re
import sqlite3
import zipfile
import zlib
from tempfile import TemporaryDirectory
from asset_formats import anlz_sections
from waveform_evidence import SAMPLER_CAPTURE, preview_heights, tolerant_match
from cue_colours import confirmed_rgb, palette_index
from duplicate_evidence import recorded_comparisons
from migration_readiness import finite
from native_grid import MAX_FILE_BYTES as MAX_GRID_DAT, grid_timing_digest, xml_grid_beats
from grid_relation import grid_beats, relate as grid_relation

AUTO_LABELS = {"cue(auto)", "1.1bars"}
HOT_NUMBERS = dict(zip((1, 2, 3, 5, *range(6, 18)), range(16)))
MAX_CATALOG_DAT = 20 * 1024**2
MP3_DELAY_MS = (10, 71)
GRID_OMISSION_EXAMPLES = 100
# TEMPO entries read from one donor's XML track whose grid a merge carries (#255): a two-hour track at
# 200 BPM has 24,000 beats, and rekordbox writes one entry per tempo change rather than per beat.
MAX_CARRIED_TEMPO = 100_000
# Proofs from Verify local file bytes that two entries hold the same audio (#255): two files found by
# their recorded paths with the same SHA-256, or one file that both entries' recorded paths lead to.
PROOF_KINDS = ("identical_bytes", "same_file")


def accepted_proof(proof):
    """True for a byte-comparison proof of a kind that lets a merge carry the donor's grid."""
    return isinstance(proof, dict) and proof.get("kind") in PROOF_KINDS and isinstance(proof.get("sha256"), str)


# A full time with its zone; a date alone or a time without a zone is unknown, never midnight UTC.
STAMP = re.compile(r"^(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?)\s*(Z|[+-]\d{2}:?\d{2})$")


def stamp(value):
    """A recorded time such as rekordbox's ``2026-12-18 10:00:00.000 +00:00`` as a UTC datetime, else None."""
    from datetime import datetime
    found = STAMP.match(str(value or "").strip())
    if not found:
        return None
    zone = found.group(3)
    zone = "+00:00" if zone == "Z" else zone if ":" in zone else zone[:3] + ":" + zone[3:]
    try:
        return datetime.fromisoformat(found.group(1) + "T" + found.group(2) + zone)
    except ValueError:
        return None


def time_basis(bases):
    """``cue_edit`` or ``created`` when every comparison used it, else ``mixed``."""
    bases = set(bases)
    return bases.pop() if len(bases) == 1 else "mixed"


def cue_slot_name(kind):
    """The hot cue letter of a cue kind, or None for a memory cue."""
    number = HOT_NUMBERS.get(kind)
    return chr(65 + number) if number is not None else None


def described_cue(cue):
    """A cue as the review lists it: kind, hot cue letter, name and times."""
    start, end = position(cue)
    return {"kind": cue["Kind"], "slot": cue_slot_name(cue["Kind"]), "name": cue.get("Comment") or "",
            "start": start, "end": end}


def edit_time(cue):
    """When the user last edited a manual native cue: its ``updated_at``, else None (#255).

    Automatic cues and cues read from the XML have none, and a row's ``created_at`` is no edit.
    """
    if cue.get("representation") == "xml" or is_auto(cue):
        return None
    return stamp(cue.get("updated_at"))


def decide(decided, entry):
    """Record which rule settled a value; a later decision about the same value supersedes the earlier one."""
    decided[:] = [d for d in decided if (d["type"], d.get("kind")) != (entry["type"], entry.get("kind"))]
    decided.append(entry)
GRID_HASH_PREFIX = "pqtz-timing-v1:"
# djmdContent.FileType codes with one XML Kind; other codes take the kind of a replaced XML donor of the same file type.
NATIVE_FILE_KINDS = {1: "MP3 File", 3: "MP4 File", 4: "M4A File", 5: "FLAC File", 11: "WAV File", 12: "AIFF File"}


def is_auto(cue):
    return (cue.get("Comment") or "").strip().casefold() in AUTO_LABELS


def position(cue):
    end = cue.get("OutMsec")
    return cue.get("InMsec"), end if end is not None and end >= 0 else -1


def path_key(value):
    if not value:
        return ""
    if value.startswith("file:"):
        uri = urlsplit(value, allow_fragments=False)
        value = unquote(uri.path)
        if uri.netloc.lower() not in ("", "localhost"):
            value = "//" + uri.netloc + value
        elif re.match(r"^/[a-z]:", value, re.I):
            value = value[1:]
    return ntpath.normpath(value.replace("/", "\\")).casefold()


def file_suffix(location):
    """Lower-case file extension of a path or file URI, without the dot."""
    name = unquote(str(location or "")).replace("\\", "/").rsplit("/", 1)[-1]
    return name.rsplit(".", 1)[-1].casefold() if "." in name else ""


def asset_key(value):
    value = (value or "").replace("\\", "/").casefold().lstrip("/")
    i = value.rfind("/pioneer/")
    return value[i + 1:] if i >= 0 else value


def add_waveform_candidates(db, catalog):
    """Pair same-titled tracks whose saved waveforms agree within the tolerance (#268).

    Only pairs that the exact fingerprint did not already find are added, with the
    measured difference kept as evidence. Groups larger than 50 are skipped, as above.
    """
    groups = defaultdict(list)
    for t in catalog.tracks.values():
        if t["title"] and t["artist"] and t.get("file_type") != SAMPLER_CAPTURE:
            groups[norm(t["title"]), norm(t["artist"])].append(t["track_id"])
    wanted = {i for ids in groups.values() if 1 < len(ids) <= 50 for i in ids}
    if not wanted:
        return
    previews = {i: bytes(h) for i, h in db.execute("SELECT track_id,heights FROM preview_heights") if i in wanted}
    existing = {tuple(sorted(row)) for row in db.execute("SELECT donor_id,candidate_id FROM match_candidate")}
    for ids in groups.values():
        if not 1 < len(ids) <= 50:
            continue
        ordered = sorted(ids)
        for n, a in enumerate(ordered):
            for b in ordered[n+1:]:
                if (a, b) in existing or a not in previews or b not in previews:
                    continue
                difference = tolerant_match(catalog.tracks[a], catalog.tracks[b], previews[a], previews[b])
                if difference is None:
                    continue
                db.execute("INSERT INTO match_candidate VALUES (?,?,2)", (a, b))
                db.execute("INSERT INTO waveform_match VALUES (?,?,?)", (a, b, difference))


def pair_key(a, b):
    return "~".join(sorted((a, b)))


def mp3_delay(relation, first, second):
    """True when only one copy is an MP3 and its grid is later by what an MP3 adds to its start.

    rekordbox times an MP3 from its first frame: the encoder delay (529 to 1105 samples
    for LAME) plus any Info/Xing/VBRI header frame (1152 samples). At 32 to 48 kHz that is
    about 10 to 71 ms, which a lossless copy of the same music does not have (#278).
    """
    suffixes = [file_suffix(t.get("current_path") or t.get("original_path") or t.get("xml_location")) for t in (first, second)]
    if relation.get("kind") != "offset" or suffixes.count("mp3") != 1:
        return False
    later = relation["ms"] if suffixes[1] == "mp3" else -relation["ms"]
    return MP3_DELAY_MS[0] <= later <= MP3_DELAY_MS[1]


def record_grid_relations(db, backup, dats, catalog):
    """Store how the saved grids of each candidate pair differ (#255, #263).

    Each grid includes the sub-millisecond table of its EXT when that table matches the
    DAT, so grids equal to the millisecond can still differ. Only the analysis files of
    paired tracks are read again, once each.
    """
    wanted = set()
    for a, b in db.execute("SELECT donor_id,candidate_id FROM match_candidate WHERE evidence_rank<=2"):
        grids = [catalog.tracks[i]["grid_sha256"] or "" for i in (a, b) if i in catalog.tracks]
        if len(grids) == 2 and all(g.startswith(GRID_HASH_PREFIX) for g in grids):
            wanted.add(tuple(sorted((a, b))))
    if not wanted:
        return
    beats = {}
    with zipfile.ZipFile(backup) as archive:
        sidecars = {}
        for member in archive.infolist():
            key = asset_key(member.filename)
            if key.endswith(".ext"):
                sidecars[key] = None if key in sidecars else member

        def read(track_id):
            if track_id not in beats:
                key = asset_key(catalog.tracks[track_id]["analysis_path"])
                member, sidecar = dats.get(key), sidecars.get(key[:-4] + ".ext")
                try:
                    if member is None or member.file_size > MAX_CATALOG_DAT:
                        beats[track_id] = None
                    else:
                        ext = archive.read(sidecar) if sidecar is not None and sidecar.file_size <= MAX_CATALOG_DAT else None
                        beats[track_id] = grid_beats(archive.read(member), ext)
                except (zipfile.BadZipFile, zlib.error, OSError, EOFError):
                    beats[track_id] = None
            return beats[track_id]
        for a, b in sorted(wanted):
            first, second = read(a), read(b)
            if catalog.tracks[a]["grid_sha256"] == catalog.tracks[b]["grid_sha256"] and (
                    first is None or second is None or (len(first[0]) == len(second[0]) and (first[0] == second[0]).all())):
                continue
            relation = grid_relation(first, second)
            if relation:
                if mp3_delay(relation, catalog.tracks[a], catalog.tracks[b]):
                    relation["mp3_delay"] = True
                db.execute("INSERT INTO grid_relation VALUES (?,?,?)", (a, b, json.dumps(relation)))


def native_sampler_slots(db):
    """Active Sampler slots per ContentID, or None when the library has no slot table (#267)."""
    columns = {str(row[1]).casefold() for row in db.execute('PRAGMA table_info("djmdSongSampler")')}
    if "contentid" not in columns:
        return None
    active = " WHERE coalesce(rb_local_deleted,0)=0" if "rb_local_deleted" in columns else ""
    return Counter(str(row[0]) for row in db.execute("SELECT ContentID FROM djmdSongSampler" + active)
                   if row[0] not in (None, ""))


def norm(value):
    return " ".join((value or "").split()).casefold()


def analysis_dat_index(members):
    index = {}
    for member in members:
        key = asset_key(member.filename)
        if key.endswith(".dat"):
            index[key] = None if key in index else member
    return index


def restored_grid_beats(archive, index, path, omitted=None):
    """Yield the TEMPO beats of a track rebuilt from the backup's DAT.

    rekordbox keeps beats that a negative header shift puts before the start of the audio, but
    its XML format documents no negative start time. Such beats are left out of the XML; when
    ``omitted`` is a list, the number left out is appended to it (#278).
    """
    key = asset_key(path)
    if key not in index:
        return
    member = index[key]
    if member is None:
        raise ValueError("Multiple analysis DAT files match the restored track")
    if member.file_size > MAX_GRID_DAT:
        raise ValueError("Restored analysis DAT exceeds the size limit")
    before = 0
    for beat in xml_grid_beats(archive.read(member)):
        if beat[2] < 0:
            before += 1
            continue
        yield beat
    if omitted is not None and before:
        omitted.append(before)


def analysis_fingerprints(data):
    sections, state, _ = anlz_sections(data, len(data))
    if state != "recognized":
        return None, None
    previews = {}
    for section in sections:
        tag = section["tag"]
        if tag in ("PWAV", "PWV2"):
            start = section["offset"]
            previews[tag] = data[start + section["header_bytes"]:start + section["bytes"]]
    a, b = previews.get("PWAV"), previews.get("PWV2")
    signal = sha256(a + b).hexdigest() if a and b and len(set(a)) > 1 else None
    try:
        digest = grid_timing_digest(data, sections)
    except ValueError:
        return signal, None
    return signal, GRID_HASH_PREFIX + digest if digest else None


def primary_cues_equal(a, b):
    return a["Kind"] == b["Kind"] and position(a) == position(b)


def xml_mark_key(mark):
    """Slot number, start and end of an XML POSITION_MARK in the milliseconds a catalog cue records."""
    try:
        return (int(mark.get("Num", -1)), round(float(mark["Start"]) * 1000),
                round(float(mark["End"]) * 1000) if "End" in mark else -1)
    except (KeyError, TypeError, ValueError):
        return None


def cue_xml_mark(catalog, cue, group):
    """The input XML mark at a cue's slot and timing (#205).

    The track the cue came from is asked first, then the keeper and its donors
    in merge order, so a native-only keeper takes the colour its XML donor had
    at the same slot and time. djmdCue.Color is never decoded as RGB (#174);
    without an XML colour the writer uses a confirmed ColorTableIndex (#231).
    """
    key = (HOT_NUMBERS.get(cue["Kind"], -1), *position(cue))
    for identity in dict.fromkeys((str(cue.get("ContentID")), *group)):
        for mark in (catalog.tracks.get(identity) or {}).get("xml_marks") or ():
            if xml_mark_key(mark) == key:
                return mark
    return None


class Catalog:
    def __init__(self, source, metadata):
        self.source = Path(source)
        self.metadata = metadata
        self.policy = "newest"
        self.tracks = {}
        self.cues = defaultdict(list)
        self.pairs = {}
        self.source_cue_conflicts = defaultdict(list)
        with closing(sqlite3.connect(self.source)) as db:
            db.row_factory = sqlite3.Row
            for r in db.execute("SELECT * FROM source_track"):
                t = dict(r)
                t["xml_marks"] = json.loads(t.get("xml_marks_json") or "[]")
                t.update(date_added=None,last_played=None)
                self.tracks[t["track_id"]] = t
            for r in db.execute("SELECT source_track_id,cue_json FROM source_cue"):
                self.cues[r[0]].append(json.loads(r[1]))
            for r in db.execute("SELECT donor_id,candidate_id,evidence_rank FROM match_candidate"):
                if r[2] <= 2:
                    self.add_pair(r[0], r[1], r[2])
            try:
                for r in db.execute("SELECT track_a,track_b,evidence FROM same_cohort_review"):
                    self.add_pair(r[0], r[1], 1 if r[2].startswith("same_path") else 2)
            except sqlite3.OperationalError:
                pass
            self.grid_relations = {}
            try:
                # Catalogs saved before grid relations (#263) describe only agreement.
                for a, b, relation in db.execute("SELECT track_a,track_b,relation FROM grid_relation"):
                    self.grid_relations[pair_key(a, b)] = json.loads(relation)
            except sqlite3.OperationalError:
                pass
            self.waveform = {}
            try:
                # Catalogs saved before 1.6.0 have no tolerant waveform evidence (#268).
                for a, b, difference in db.execute("SELECT track_a,track_b,difference FROM waveform_match"):
                    self.waveform["~".join(sorted((a, b)))] = difference
            except sqlite3.OperationalError:
                pass
        inverse = {number:kind for kind,number in HOT_NUMBERS.items()}
        for i,t in self.tracks.items():
            for mark in t["xml_marks"]:
                number=int(mark.get("Num",-1))
                kind=0 if number==-1 else inverse.get(number)
                if kind is None:
                    self.source_cue_conflicts[i].append({"type":"unsupported_xml_cue","auto":False})
                    continue
                cue={"ID":"xml:"+i+":"+str(number)+":"+mark["Start"],"ContentID":i,"Kind":kind,
                     "InMsec":round(float(mark["Start"])*1000),
                     "OutMsec":round(float(mark["End"])*1000) if "End" in mark else -1,
                     "Comment":mark.get("Name") or "", "representation":"xml"}
                slots=[c for c in self.cues[i] if c["Kind"]==kind]
                same=any(c["Kind"]==kind and c["InMsec"]==cue["InMsec"] and position(c)[1]==cue["OutMsec"] for c in slots)
                if same:
                    continue
                if slots and kind!=0:
                    self.source_cue_conflicts[i].append({"type":"input_cue_versions","kind":kind,
                        "auto":is_auto(cue) and all(is_auto(c) for c in slots),
                        "xml_time":position(cue),"native_times":[position(c) for c in slots]})
                else:
                    self.cues[i].append(cue)
        self.counts = {}
        self.refresh_counts()

    def add_pair(self, a, b, rank):
        if a == b or a not in self.tracks or b not in self.tracks:
            return
        key = "~".join(sorted((a, b)))
        if key not in self.pairs or rank < self.pairs[key]["rank"]:
            self.pairs[key] = {"id": key, "a": a, "b": b, "rank": rank}

    def cue_summary(self, track_id):
        cues = self.cues[track_id]
        auto = sum(is_auto(c) for c in cues)
        return {"total": len(cues), "auto": auto, "other": len(cues) - auto}

    @property
    def own_device(self):
        """The device that owns this computer's entries, or None (#254).

        rekordbox's own XML export holds only the entries owned by the database it runs on, so the
        device of most entries present in the supplied XML is this computer's.
        """
        if not hasattr(self, "_own_device"):
            counts = Counter(t.get("device_id") for t in self.tracks.values() if t.get("october_xml") and t.get("device_id"))
            self._own_device = counts.most_common(1)[0][0] if counts else None
        return self._own_device

    def cloud_twin(self, pair):
        """The cloud member when a pair is a local entry and the cloud entry uploaded from its file (#263), else None."""
        a, b = (self.tracks[pair["a"]], self.tracks[pair["b"]])
        for cloud, local in ((a, b), (b, a)):
            if (str(cloud.get("current_path") or "").startswith("/contents_") and cloud.get("original_path")
                    and local.get("current_path") and not str(local["current_path"]).startswith("/contents_")
                    and path_key(cloud["original_path"]) == path_key(local["current_path"])):
                return cloud["track_id"]
        return None

    def created_first(self, pair):
        """The member whose row was created first, or None when a creation time is unknown or equal."""
        a, b = (self.tracks[pair[side]].get("created_at") for side in ("a", "b"))
        if not a or not b or a == b:
            return None
        return pair["a"] if str(a) < str(b) else pair["b"]

    def xml_import_target(self, pair):
        """The member an XML import of their shared path reaches, or None (#255, #262, #263).

        rekordbox matches an XML Location against FolderPath and against a cloud entry's
        OrgFolderPath. When several entries match it updates the one created first.
        """
        def paths(track):
            return {path_key(value) for value in (track.get("current_path"), track.get("original_path"))
                    if value and not str(value).startswith("/contents_")}
        if not paths(self.tracks[pair["a"]]) & paths(self.tracks[pair["b"]]):
            return None
        return self.created_first(pair)

    def grid_comparison(self, pair):
        """Whether both saved grids can be compared, how they differ (#255, #263) and whether they differ."""
        ta, tb = self.tracks[pair["a"]], self.tracks[pair["b"]]
        grid_a, grid_b = ta.get("grid_sha256"), tb.get("grid_sha256")
        # Older saved catalogs hashed only the raw records and omitted the signed grid shift.
        comparable = all((value or "").startswith(GRID_HASH_PREFIX) for value in (grid_a, grid_b))
        # Older saved catalogs have no relations.
        relation = getattr(self, "grid_relations", {}).get(pair_key(pair["a"], pair["b"])) if comparable else None
        # Equal to the millisecond, but their sub-millisecond tables differ.
        return comparable, relation, comparable and (grid_a != grid_b or bool(relation))

    def owner(self, track_id):
        """``this``, ``other`` (another computer's or phone's entry) or None when it cannot be told."""
        device = self.tracks[track_id].get("device_id")
        if not device or not self.own_device:
            return None
        return "this" if device == self.own_device else "other"

    def cloud_first_applies(self, pair):
        """The cloud twin that the cloud-first rule would suggest, whether or not the setting is on (#263)."""
        twin = self.cloud_twin(pair)
        return twin if twin and self.created_first(pair) == twin else None

    def preferred(self, pair):
        a, b = pair["a"], pair["b"]
        used_a, used_b = (bool(self.tracks[i].get("sampler_slots")) for i in (a, b))
        if used_a != used_b:
            # Retiring an entry that a Sampler slot uses is held, so only it can be the keeper (#267).
            return (a if used_a else b), "Used by a Sampler slot"
        twin = self.cloud_first_applies(pair)
        # A review setting, on unless the user turns it off; catalogs built in memory have no attribute.
        if twin and getattr(self, "cloud_first", True):
            # Every computer sees the cloud entry, and an XML import of the file's path reaches it
            # only while it is the older of the two; the local twin is then retired by selection (#263).
            return twin, "Cloud entry created first, which every computer sees and an XML import reaches"
        owners = (self.owner(a), self.owner(b))
        if set(owners) == {"this", "other"}:
            # Removing a synced entry removes it for its owner too, and this computer's XML cannot reach it (#254).
            return (a if owners[0] == "this" else b), "Owned by this computer's library"
        ca, cb = self.cue_summary(a), self.cue_summary(b)
        if bool(ca["other"]) != bool(cb["other"]):
            return (a if ca["other"] else b), "Contains cues without automatic labels"
        ta, tb = self.tracks[a], self.tracks[b]
        field = {"newest":"date_added","last_played":"last_played","play_count":"play_count"}[self.policy]
        va,vb = ta.get(field),tb.get(field)
        if va != vb and (va or vb):
            if field == "play_count":
                selected = a if (va or 0) > (vb or 0) else b
            else:
                selected = a if str(va or "") > str(vb or "") else b
            return selected, {"newest":"Most recently added","last_played":"Most recent saved play history","play_count":"Higher recorded play count"}[self.policy]
        if ta["october_xml"] != tb["october_xml"]:
            return (a if ta["october_xml"] else b), "Present in the supplied XML"
        if bool(ta["rating"]) != bool(tb["rating"]):
            return (a if ta["rating"] else b), "Has a saved rating"
        return min(a, b), "Stable selection; review the playable file"

    def cue_edit(self, identity):
        """The latest edit of an entry's manual cues, or None (#255).

        Only ``updated_at`` of manual native cue rows counts: automatic cues, cues read from the XML and
        a row's ``created_at`` are no user edit. The entry's own ``updated_at`` is not used either:
        rekordbox also changes it for plays and analysis.
        """
        times = [found for c in self.cues.get(identity, ()) if (found := edit_time(c))]
        return max(times) if times else None

    def created(self, identity):
        return stamp(self.tracks.get(identity, {}).get("created_at"))

    @staticmethod
    def later(first, second, a, b, basis):
        if not a or not b or a == b:
            return None, basis
        return (first if a > b else second), basis

    def newer(self, first, second):
        """Which of two donors' beat grids is newer: ``(winner or None, "cue_edit" or "created")`` (#255).

        The latest edit of each donor's manual cues decides when both record one, otherwise the
        entries' creation times. An unknown or equal time decides nothing.
        """
        edits = [self.cue_edit(i) for i in (first, second)]
        if all(edits):
            return self.later(first, second, *edits, "cue_edit")
        return self.later(first, second, self.created(first), self.created(second), "created")

    def newer_cue(self, donor, cue, source, other):
        """Which of two donors' competing cues is newer: the cues' own edit times when both are manual
        and both record one, otherwise the donors' creation times (#255)."""
        edits = (edit_time(cue), edit_time(other))
        if all(edits):
            return self.later(donor, source, *edits, "cue_edit")
        return self.later(donor, source, self.created(donor), self.created(source), "created")

    def newest_donor(self, keeper, donor, cue, cues):
        """``(winner, time basis)`` under "newest donor wins" for ``cue`` against ``cues``, else None (#255).

        It decides between donors only: a cue of the keeper itself is never overruled, and an unknown
        or equal time leaves the conflict for review.
        """
        sources = {str(c.get("ContentID")) for c in cues}
        if not sources or keeper in sources or donor in sources or not sources <= self.tracks.keys():
            return None
        compared = [self.newer_cue(donor, cue, str(c.get("ContentID")), c) for c in cues]
        winners = {winner for winner, _ in compared}
        if winners == {donor}:
            return donor, time_basis(basis for _, basis in compared)
        if None in winners or donor in winners or len(sources) != 1:
            return None
        return sources.pop(), compared[0][1]

    def donor_slot_rule(self, keeper, donor, cue, slots):
        """The rule and the winning donor for a hot cue slot that two donors fill differently, or None (#255).

        A manual cue beats an automatic one (1.1Bars, CUE(Auto)) first; creation time decides only
        between two manual or two automatic cues.
        """
        sources = {str(c.get("ContentID")) for c in slots}
        if not sources or keeper in sources or donor in sources or not sources <= self.tracks.keys():
            return None
        if is_auto(cue) and not any(is_auto(c) for c in slots):
            return "manual_over_auto", min(sources), None
        if any(is_auto(c) != is_auto(cue) for c in slots):
            return None
        found = self.newest_donor(keeper, donor, cue, slots)
        return ("newest_donor", *found) if found else None

    def grids_differ(self, pair, first, second):
        """Whether two entries' saved grids differ by more than 1 ms, and how (#255, #263)."""
        if {first, second} == {pair["a"], pair["b"]}:
            _comparable, relation, differs = self.grid_comparison(pair)
        else:
            grids = [self.tracks[i].get("grid_sha256") or "" for i in (first, second)]
            relation = getattr(self, "grid_relations", {}).get(pair_key(first, second))
            differs = all(g.startswith(GRID_HASH_PREFIX) for g in grids) and (grids[0] != grids[1] or bool(relation))
        return bool(differs) and (relation or {}).get("kind") != "close", relation

    def merge(self, pair, keeper=None, prefer_auto=False, prefer_rating=False, accumulated=None, *,
              carry_grid=False, file_proof=None, rating_rule=None, donor_rule=None):
        """Merge one donor into the keeper, or into what earlier donors already gave it (``accumulated``).

        Opt-in rules (#255): ``rating_rule="highest"`` lets the highest rating win, and
        ``donor_rule="newest"`` lets the donor created last win a conflicting cue or beat grid against
        other donors. With ``carry_grid`` and a ``file_proof`` that the two files are byte-identical,
        the donor's beat grid comes with its cues. ``decided`` records which rule settled each value.
        """
        keeper = keeper or self.preferred(pair)[0]
        if keeper not in (pair["a"], pair["b"]):
            raise ValueError("Keeper must belong to this pair")
        donor = pair["b"] if keeper == pair["a"] else pair["a"]
        out = [dict(c) for c in (accumulated["cues"] if accumulated else self.cues[keeper])]
        decided = [dict(d) for d in (accumulated or {}).get("decided", ())]
        newest = donor_rule == "newest"
        conflicts = [c for i in (keeper,donor) for c in self.source_cue_conflicts[i] if not (prefer_auto and c["auto"])]
        if self.owner(donor) == "other":
            conflicts.append({"type": "other_owner", "track": donor, "device": self.tracks[donor].get("device_id")})
        if self.tracks[donor].get("sampler_slots"):
            conflicts.append({"type": "sampler_slot", "track": donor, "slots": self.tracks[donor]["sampler_slots"],
                              "auto": False})
        changes = []
        for cue in self.cues[donor]:
            slots = [c for c in out if c["Kind"] == cue["Kind"]]
            same = next((c for c in slots if primary_cues_equal(c, cue)), None)
            if same is not None:
                # A custom label takes precedence over an automatic placeholder.
                a, b = same.get("Comment") or "", cue.get("Comment") or ""
                if is_auto(same) and not is_auto(cue):
                    same.update({k: v for k, v in cue.items() if k in ("Comment", "Color", "ColorTableIndex") and v is not None})
                    changes.append({"type": "cue_label_recovered", "kind": cue["Kind"]})
                elif a and b and a != b and not is_auto(same) and not is_auto(cue):
                    found = self.newest_donor(keeper, donor, cue, [same]) if newest else None
                    if found is None:
                        conflicts.append({"type": "cue_label", "kind": cue["Kind"], "keeper": a, "donor": b})
                    else:
                        winner, basis = found
                        if winner == donor:
                            same["Comment"] = b
                        decide(decided, {"type": "cue_label", "rule": "newest_donor", "kind": cue["Kind"], "track": winner,
                                         "time": basis})
                elif not a and b and not is_auto(cue):
                    same["Comment"] = b
                continue
            if slots and cue["Kind"] != 0:
                conflict = {"type": "cue_slot", "kind": cue["Kind"], "slot": HOT_NUMBERS.get(cue["Kind"]),
                            "keeper_times": [position(c) for c in slots], "donor_time": position(cue),
                            "auto": is_auto(cue), "label": cue.get("Comment") or ""}
                settled = None
                if is_auto(cue) and prefer_auto:
                    changes.append({**conflict, "type": "older_auto_cue_retired"})
                elif not is_auto(cue) and all(is_auto(c) for c in slots):
                    for existing in slots:
                        out.remove(existing)
                    out.append(dict(cue))
                    changes.append({"type": "other_cue_replaces_auto", "kind": cue["Kind"]})
                elif newest and (settled := self.donor_slot_rule(keeper, donor, cue, slots)):
                    rule, winner, basis = settled
                    if winner == donor:
                        for existing in slots:
                            out.remove(existing)
                        out.append(dict(cue))
                        changes.append({"type": "newer_donor_cue", "kind": cue["Kind"]})
                    entry = {"type": "cue_slot", "rule": rule, "kind": cue["Kind"], "track": winner}
                    decide(decided, {**entry, "time": basis} if basis else entry)
                else:
                    conflicts.append(conflict)
            else:
                out.append(dict(cue))
                changes.append({"type": "cue_added", "kind": cue["Kind"]})
        ka, db = (accumulated["rating"] if accumulated else self.tracks[keeper]["rating"]), self.tracks[donor]["rating"]
        rating_from = (accumulated or {}).get("rating_from") or keeper
        rating, rating_from = (ka, rating_from) if ka else (db, donor if db else rating_from)
        if ka and db and ka != db:
            if rating_rule == "highest":
                rating, rating_from = (db, donor) if db > ka else (ka, rating_from)
                decide(decided, {"type": "rating", "rule": "highest_rating", "track": rating_from, "value": rating})
            elif not prefer_rating:
                conflicts.append({"type": "rating", "keeper": ka, "donor": db})
        grid, warnings = self.merged_grid(pair, keeper, donor, out, changes, accumulated, decided,
                                          carry_grid=carry_grid, file_proof=file_proof, newest=newest, conflicts=conflicts)
        if self.xml_import_target(pair) == donor:
            warnings.append({"type": "xml_import_reaches_donor", "track": donor})
        return {"keeper": keeper, "donor": donor, "cues": out, "rating": rating, "rating_from": rating_from,
                "conflicts": conflicts, "changes": changes, "warnings": warnings, "grid": grid, "decided": decided}

    def merged_grid(self, pair, keeper, donor, out, changes, accumulated, decided, *, carry_grid, file_proof, newest,
                    conflicts=None):
        """Which saved grid the keeper uses after this merge, why, and the cues that may sit off its beats.

        A merge keeps the keeper's grid. A cue copied by time keeps its time, not its place on the
        donor's grid, so on a keeper whose grid differs it may sit off the beat (#255, #263). When
        the two files are proven byte-identical (a SHA-256 comparison of the local files), the donor's
        grid comes with its cues, unless another cue of the result was set on a different grid: the
        keeper's own cues always keep its grid, and an earlier donor's cues keep that donor's grid
        unless "newest donor wins" is chosen and this donor is newer. The keeper's automatic cues
        (1.1Bars, CUE(Auto)) don't hold the grid: when it comes, each one gives way to the donor's cue
        of the same kind, which was set on the donor's grid, even one the automatic-cue rule retired.
        One where the donor has no cue of that kind stays, so a merge never empties a hot cue slot.
        """
        grid = {key: value for key, value in ((accumulated or {}).get("grid") or {"track": keeper, "reason": "keeper"}).items()
                if key in ("track", "reason", "cues", "auto_cues_dropped")}
        carried = sum(change["type"] in ("cue_added", "other_cue_replaces_auto", "newer_donor_cue") for change in changes)
        differs, relation = self.grids_differ(pair, grid["track"], donor)
        if not carried or not differs:
            return grid, []
        donors = set((accumulated or {}).get("donors", ()))
        others = [c for c in out if str(c.get("ContentID")) != donor
                  and not any(primary_cues_equal(c, d) for d in self.cues[donor])]
        own = [c for c in others if str(c.get("ContentID")) not in donors]
        donor_grid = self.tracks[donor].get("grid_sha256")
        displaced = [c for c in others if str(c.get("ContentID")) in donors
                     and self.tracks[str(c["ContentID"])].get("grid_sha256") != donor_grid]
        sources = {str(c["ContentID"]) for c in displaced}
        manual = [c for c in own if not is_auto(c)]
        compared = [self.newer(donor, source) for source in sources]
        held = None
        if not carry_grid:
            held = "not_requested"
        elif not accepted_proof(file_proof):
            held = "no_proof"
        elif manual:
            held = "keeper_cues"
        elif displaced and not (newest and all(winner == donor for winner, _ in compared)):
            held = "other_donor"
        if held:
            warning = {"type": "cues_on_other_grid", "cues": carried, "relation": relation}
            if grid["track"] != keeper:
                return {**grid, "held": held}, [warning]
            grid = {"track": keeper, "reason": held}
            if held == "keeper_cues":
                grid["cues"] = len(manual)
            return grid, [warning]
        entry = {"type": "grid", "rule": "identical_files", "track": donor}
        decide(decided, {**entry, "rule": "newest_donor", "time": time_basis(basis for _, basis in compared)} if displaced else entry)
        grid = {"track": donor, "reason": "identical_files"}
        warnings = [{"type": "cues_on_other_grid", "cues": len(displaced), "relation": None}] if displaced else []
        given = {c["Kind"] for c in self.cues[donor]}
        dropped = [c for c in own if c["Kind"] in given]
        kept = [c for c in own if c["Kind"] not in given]
        for found in dropped:
            # The keeper's automatic cue sat on its own grid; the donor's cue of that kind comes with theirs.
            out.remove(found)
        for kind in sorted({c["Kind"] for c in dropped if c["Kind"] != 0}):
            if not any(c["Kind"] == kind for c in out):
                out.append(dict(next(c for c in self.cues[donor] if c["Kind"] == kind)))
                if conflicts is not None:
                    conflicts[:] = [c for c in conflicts if not (c["type"] == "cue_slot" and c["kind"] == kind)]
                changes[:] = [c for c in changes if not (c["type"] == "older_auto_cue_retired" and c.get("kind") == kind)]
                changes.append({"type": "donor_cue_on_carried_grid", "kind": kind})
        if dropped:
            listed = [described_cue(c) for c in dropped]
            earlier = next((d["cues"] for d in decided if d["type"] == "auto_cues_dropped"), [])
            decide(decided, {"type": "auto_cues_dropped", "rule": "identical_files", "track": keeper,
                             "cues": [*earlier, *listed]})
            grid["auto_cues_dropped"] = listed
        if kept:
            warnings.append({"type": "keeper_auto_cues_kept", "cues": len(kept)})
        return grid, warnings

    def describe(self, pair):
        keeper, reason = self.preferred(pair)
        # A byte comparison that proved the two files identical (#255); staging carries the grid by default.
        grid_options = {"carry_grid": True, "file_proof": getattr(self, "file_proofs", {}).get(pair.get("id"))}
        plain = self.merge(pair, keeper, **grid_options)
        auto = self.merge(pair, keeper, prefer_auto=True, **grid_options)
        conflicts = plain["conflicts"]
        category = "ready" if not conflicts else "auto" if not auto["conflicts"] else "review"
        ta, tb = self.tracks[pair["a"]], self.tracks[pair["b"]]
        signature = lambda i: sorted((c["Kind"], *position(c)) for c in self.cues[i])
        equal = bool(self.cues[pair["a"]]) and signature(pair["a"]) == signature(pair["b"])
        pa={path_key(ta[k]) for k in ("current_path","original_path","xml_location") if ta.get(k)}
        pb={path_key(tb[k]) for k in ("current_path","original_path","xml_location") if tb.get(k)}
        ca,cb=self.cue_summary(pair["a"]),self.cue_summary(pair["b"])
        # How differing grids differ (#255, #263).
        comparable_grids,relation,differs=self.grid_comparison(pair)
        kind=relation and relation["kind"]
        # Cues each choice of keeper would receive from a copy whose grid differs (#255, #263),
        # and which grid each choice would keep, and why.
        other_grid={};grid_choice={}
        if differs and kind!="close":
            for side in (pair["a"],pair["b"]):
                merged=self.merge(pair,side,**grid_options)
                found=next((w for w in merged["warnings"] if w["type"]=="cues_on_other_grid"),None)
                if found:
                    other_grid[side]=found["cues"]
                if merged["grid"]["reason"]!="keeper":
                    kept=next((w["cues"] for w in merged["warnings"] if w["type"]=="keeper_auto_cues_kept"),0)
                    grid_choice[side]={**merged["grid"],**({"auto_cues_kept":kept} if kept else {})}
        evidence={
            **recorded_comparisons((ta, tb))['evidence'],
            "preview_agrees":bool(ta["preview_sha256"]) and ta["preview_sha256"]==tb["preview_sha256"],
            "current_path_agrees":bool(ta["current_path"]) and path_key(ta["current_path"])==path_key(tb["current_path"]),
            "recorded_path_agrees":bool(pa & pb),
            "metadata_agrees":bool(ta["title"] and ta["artist"]) and norm(ta["title"])==norm(tb["title"]) and norm(ta["artist"])==norm(tb["artist"]),
            "cue_set_agrees":equal,"no_cues_both":ca["total"]==cb["total"]==0,
            "auto_only_both":ca["total"]>0 and cb["total"]>0 and ca["other"]==cb["other"]==0,
            "manual_present":bool(ca["other"] or cb["other"]),
            "grid_agrees":comparable_grids and not differs,
            "grid_differs":differs,
            "grid_close":kind=="close","grid_bar_start_differs":kind=="bar_start",
            "grid_offset":kind=="offset","grid_tempo_octave":kind=="tempo_octave",
            "grid_mp3_delay":bool(relation and relation.get("mp3_delay")),
            "rated":bool(ta["rating"] or tb["rating"]),
            "rating_conflict":bool(ta["rating"] and tb["rating"]) and ta["rating"]!=tb["rating"],
            "played":bool(ta["play_count"] or tb["play_count"]),
            "history":bool(ta.get("last_played") or tb.get("last_played")),
            "both_in_xml":bool(ta["october_xml"] and tb["october_xml"]),
            "input_mismatch":bool(self.source_cue_conflicts[pair["a"]] or self.source_cue_conflicts[pair["b"]]),
            "recency_differs":bool(ta.get("date_added") and tb.get("date_added")) and ta["date_added"]!=tb["date_added"],
            "sampler_slot":bool(ta.get("sampler_slots") or tb.get("sampler_slots")),
            "other_owner":"other" in (self.owner(pair["a"]), self.owner(pair["b"])),
            "cloud_twin":bool(self.cloud_twin(pair)),
            "waveform_close":"~".join(sorted((pair["a"], pair["b"]))) in getattr(self, "waveform", {})}
        return {**pair, "evidence":evidence, "keeper": keeper, "keeper_reason": reason, "category": category,
                "title": self.tracks[keeper]["title"], "artist": self.tracks[keeper]["artist"],
                "cue_equal": equal, "rating": self.tracks[keeper]["rating"],
                "cue_a": self.cue_summary(pair["a"]), "cue_b": self.cue_summary(pair["b"]),
                "conflicts": conflicts, "warnings": plain["warnings"], "grid_differs": evidence["grid_differs"],
                "grid_relation": relation, "cues_on_other_grid": other_grid, "grid_choice": grid_choice,
                "file_proof": bool(grid_options["file_proof"]),
                # The cloud twin created first would be the keeper, but the review setting is off (#263).
                "cloud_first_off": bool(self.cloud_first_applies(pair)) and not getattr(self, "cloud_first", True),
                "xml_import_target": self.xml_import_target(pair)}

    def refresh_counts(self):
        rows = [self.describe(p) for p in self.pairs.values()]
        self.descriptions = {r["id"]: r for r in rows}
        categories = Counter(r["category"] for r in rows)
        labels = Counter((c.get("Comment") or "") for cs in self.cues.values() for c in cs)
        parent={}
        def root(i):
            parent.setdefault(i,i)
            while parent[i]!=i:
                parent[i]=parent[parent[i]]
                i=parent[i]
            return i
        for r in rows:
            if r["category"]=="review":
                parent[root(r["a"])]=root(r["b"])
        manual_groups=len({root(i) for i in parent})
        self.counts = {"manual_groups":manual_groups,"manual_tracks":len(parent),"tracks": len(self.tracks), "xml_tracks": sum(bool(t["october_xml"]) for t in self.tracks.values()),
                       "pairs": len(rows), "identical_cues": sum(r["cue_equal"] for r in rows),
                       "manual_preferred": sum(self.preferred(p)[1].startswith("Contains") for p in self.pairs.values()),
                       "ready": categories["ready"], "auto": categories["auto"], "review": categories["review"],
                       "auto_labels": dict(labels.most_common(8))}

    def detail(self, pair_id):
        p = self.pairs[pair_id]
        return {**self.descriptions[pair_id], "tracks": [
            {**self.tracks[i], "cues": self.cues[i], "cue_summary": self.cue_summary(i), "owner": self.owner(i)}
            for i in (p["a"], p["b"])
        ]}


def open_master(path):
    from sqlcipher3 import dbapi2 as cipher
    from pyrekordbox.masterdb.database import BLOB
    from pyrekordbox.utils import deobfuscate
    db = cipher.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)
    key = deobfuscate(BLOB).replace("'", "''")
    db.execute("PRAGMA key='" + key + "'")
    db.execute("PRAGMA query_only=ON")
    return db


def playlist_location_key(value):
    """Resolve file URIs without assuming the host OS or a case-insensitive Mac volume."""
    from export_references import decoded_path
    try:
        path = decoded_path(value)
    except ValueError:
        return None
    if path.startswith("//") or re.match(r"^[A-Za-z]:/", path):
        return ntpath.normcase(ntpath.normpath(path))
    # decoded_path accepts Windows separators. On POSIX a backslash belongs to the filename.
    if "\\" in value or "%5c" in value.lower():
        return unquote(urlsplit(value).path) if value.lower().startswith("file:") else value
    return path


def playlist_locations(locations):
    """Index unique locations. An empty ID cannot be a collection TrackID."""
    index = {}
    for identity, location in locations:
        key = playlist_location_key(location)
        if key is not None:
            index[key] = "" if key in index else identity
    return index


def restored_playlist_uri(path):
    """Encode a native-only track's path with the recorded platform's separators."""
    from urllib.parse import quote
    if path:
        if re.match(r"^[A-Za-z]:[\\/]", path):
            return "file://localhost/" + quote(path.replace("\\", "/"), safe="/:")
        if path.startswith(("//", "\\\\")):
            host, _, rest = path[2:].replace("\\", "/").partition("/")
            share, _, filename = rest.partition("/")
            if (re.fullmatch(r"[\w.-]+", host) and host.lower() not in (".", "..", "localhost")
                    and share and filename):
                return "file://" + host + "/" + quote(rest, safe="/")
        elif path.startswith("/"):
            return "file://localhost" + quote(path, safe="/:")
    raise ValueError("A restored playlist track needs a usable media path")


def parse_xml(path, progress):
    tracks, playlists = {}, []
    key_types, location_positions = [], []
    parser = expat.ParserCreate()
    section = ""
    current = None
    depth = 0
    version = ""
    def start(name, attrs):
        nonlocal section, current, depth, version
        depth += 1
        if depth==1 and name!='DJ_PLAYLISTS':raise ValueError('Expected a rekordbox DJ_PLAYLISTS XML root')
        if depth == 2:
            section = name
        if name == "PRODUCT":
            version = attrs.get("Version", "")
        if section == "COLLECTION":
            if name == "TRACK":
                if not attrs.get('TrackID'):raise ValueError('Every collection track needs a TrackID')
                current = attrs["TrackID"]
                if current in tracks:
                    raise ValueError("XML contains repeated TrackID values")
                tracks[current] = {"attrs": attrs, "marks": [], "tempo": 0, "grid_bpms": []}
            elif name == "POSITION_MARK":
                if current is None:raise ValueError('A cue must belong to a collection track')
                tracks[current]["marks"].append(attrs)
            elif name == "TEMPO":
                if current is None:raise ValueError('A tempo marker must belong to a collection track')
                tracks[current]["tempo"] += 1
                bpm=finite(attrs.get('Bpm'))
                if bpm and bpm not in tracks[current]['grid_bpms'] and len(tracks[current]['grid_bpms'])<32:
                    tracks[current]['grid_bpms'].append(bpm)
        elif section == "PLAYLISTS" and name == "NODE":
            key_types.append(attrs.get("KeyType", "0"))
        elif section == "PLAYLISTS" and name == "TRACK":
            if not attrs.get('Key'):raise ValueError('Every playlist track reference needs a Key')
            kind = key_types[-1] if key_types else "0"
            if kind == "1":
                if not tracks:
                    raise UserMessage("An XML playlist location is missing or ambiguous in the collection")
                location_positions.append(len(playlists))
            playlists.append(attrs["Key"] if kind in ("0", "1") else "")
    def end(name):
        nonlocal depth,current
        if section=='COLLECTION' and name=='TRACK':current=None
        if section == "PLAYLISTS" and name == "NODE":
            key_types.pop()
        depth -= 1
    def reject(*args):
        raise ValueError("XML declarations with DTD or entities are unsupported")
    parser.StartElementHandler, parser.EndElementHandler = start, end
    parser.StartDoctypeDeclHandler = reject
    parser.EntityDeclHandler = reject
    digest = sha256()
    total, done = path.stat().st_size, 0
    with path.open("rb") as stream:
        while chunk := stream.read(2 * 1024 * 1024):
            try:parser.Parse(chunk, False)
            except expat.ExpatError as error:raise ValueError('Invalid XML: '+str(error)) from error
            digest.update(chunk)
            done += len(chunk)
            # Every 2 MiB chunk is a Cancel checkpoint.
            progress(15 + int(20 * done / max(total, 1)), "Reading XML track and cue records")
        try:parser.Parse(b"", True)
        except expat.ExpatError as error:raise ValueError('Invalid XML: '+str(error)) from error
    if not tracks:
        raise ValueError("XML has no Collection tracks")
    if location_positions:
        locations = playlist_locations((i, t["attrs"].get("Location")) for i, t in tracks.items())
        for position in location_positions:
            playlists[position] = locations.get(playlist_location_key(playlists[position]), "")
    return tracks, playlists, version, digest.hexdigest()


def analyze(backup, xml, folder, progress, scratch=None):
    """Publish only a complete catalog; a retry never reuses partial SQL tables."""
    folder=Path(folder);folder.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory(prefix='.catalog-',dir=folder) as attempt:
        metadata=_analyze(backup,xml,Path(attempt),progress,scratch=scratch or folder)
        output=folder/'catalog.sqlite3'
        os.replace(metadata['source'],output)
        metadata['source']=str(output)
        return metadata


IMPORT_COLUMNS={
    'djmdContent':('ID','Title','ArtistID','FileSize','Length','Rating','Commnt','DeviceID','ServiceID',
                   'FolderPath','OrgFolderPath','AnalysisDataPath','ImagePath','DJPlayCount','rb_local_deleted'),
    'djmdArtist':('ID','Name'),
    'djmdCue':('ID','ContentID','rb_local_deleted'),
    'contentCue':('ContentID','Cues','rb_local_deleted'),
}


def validate_import_schema(database):
    """Check just the named fields consumed by paired import, before building a catalog."""
    missing=[]
    for table,wanted in IMPORT_COLUMNS.items():
        # All identifiers here are fixed program constants, never request values.
        have={str(row[1]).casefold() for row in database.execute('PRAGMA table_info("'+table+'")')}
        if not have:missing.append(table)
        else:missing.extend(table+'.'+field for field in wanted if field.casefold() not in have)
    if missing:
        raise ValueError('Unsupported backup schema; missing required import fields: '+', '.join(missing)+
                         '. No catalog was imported. Inspect this library with Source analyzer.')


def fingerprint_notice(parts):
    """Explain an empty or thin candidate list when the backup carried few waveform fingerprints.

    Workspace duplicate matching compares fingerprints read from the backup's
    analysis files. Without them no pair is considered, which is easy to
    misread as a library without duplicates. Returns None when at least one
    track in a hundred has a fingerprint, or when the parts were not recorded.
    """
    if not isinstance(parts, dict):
        return None
    tracks, found = parts.get('tracks') or 0, parts.get('fingerprinted_tracks') or 0
    if not tracks or found * 100 >= tracks:
        return None
    advice = ' To match by path, ISRC and metadata, capture the library in Source analyzer and open Duplicate review there.'
    if not parts.get('analysis_files'):
        return ('This backup ZIP contains no analysis files, so no track has a waveform fingerprint '
                'and duplicate matching in this workspace found nothing.' + advice)
    return (f'Waveform fingerprints were read for {found:,} of {tracks:,} tracks, '
            'so duplicate matching in this workspace covers little of the library.' + advice)


def _analyze(backup, xml, folder, progress, scratch=None):
    progress(5, "Reading backup directory")
    scratch=Path(scratch or folder);scratch.mkdir(parents=True,exist_ok=True)
    master = scratch / "master.db"
    with zipfile.ZipFile(backup) as archive:
        infos = archive.infolist()
        names = {i.filename for i in infos}
        contents_xml = "contents.xml" in names
        if "master.db" not in names:
            if any(name.lower().endswith(".edb") for name in names):
                raise ValueError("This appears to contain a legacy rekordbox v5-or-earlier database. Legacy records are not decoded by this importer. Source analyzer can identify the folder and measure its footprint; convert a separate copy with rekordbox for modern database analysis.")
            if any(name.lower().endswith(("export.pdb","exportlibrary.db")) for name in names):
                raise ValueError("This is a USB/device export, not a desktop Backup Library ZIP. Select the backup produced by rekordbox Library > Backup Library.")
            raise ValueError("Backup must contain master.db at its root")
        if any(n in names for n in ("master.db-wal", "master.db-journal")):
            raise ValueError("Backup has an active database journal. Create a fresh Backup Library ZIP.")
        if archive.getinfo("master.db").file_size > 4 * 1024**3:
            raise ValueError("Database exceeds the 4 GB prototype limit")
        with archive.open("master.db") as src, master.open("wb") as dst:
            while chunk := src.read(2 * 1024 * 1024):
                dst.write(chunk)
        progress(10, "Checking database integrity")
        with closing(open_master(master.resolve())) as native:
            if native.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise ValueError("Database integrity check failed")
            validate_import_schema(native)
            from resource_policy import xml_preflight
            xml_preflight(xml, xml.stat().st_size, progress, amount=10)
            xml_tracks, playlists, version, xml_hash = parse_xml(xml, progress)
            native.row_factory = __import__("sqlcipher3").Row
            rows = [dict(r) for r in native.execute("""SELECT c.*,a.Name AS artist_name FROM djmdContent c
                LEFT JOIN djmdArtist a ON a.ID=c.ArtistID WHERE c.rb_local_deleted=0""")]
            canonical={field.casefold():field for field in IMPORT_COLUMNS['djmdContent']}
            rows=[{canonical.get(key.casefold(),key):value for key,value in row.items()} for row in rows]
            by_id = {r["ID"]: r for r in rows}
            missing = set(xml_tracks) - by_id.keys()
            if missing:
                raise UserMessage("{count} XML track IDs are absent from the backup. Select a matching pair.",count=len(missing))
            mismatches = sum(int(x["attrs"].get("Size", "0")) != (by_id[i]["FileSize"] or 0) for i, x in xml_tracks.items())
            if mismatches:
                raise UserMessage("{count} XML file lengths differ from the backup. Select a matching pair.",count=mismatches)
            sampler_slots = native_sampler_slots(native)
            progress(40, "Fingerprinting saved preview waveforms")
            assets = {}
            heights = {}
            dats = analysis_dat_index(infos)
            for n, (key, member) in enumerate(dats.items()):
                if "/usbanlz/" not in "/" + key or member is None or member.file_size > MAX_CATALOG_DAT:
                    continue
                data = archive.read(member)
                assets[key] = analysis_fingerprints(data)
                heights[key] = preview_heights(data)
                if n % 1000 == 0:
                    progress(40 + int(35*n/max(len(dats), 1)), UserText("Fingerprinting analysis {done} / {total}",done=n,total=len(dats)))
            output = folder / "catalog.sqlite3"
            with closing(sqlite3.connect(output)) as db:
                db.executescript("""
                    CREATE TABLE source_track(track_id TEXT PRIMARY KEY,title TEXT,artist TEXT,october_xml INTEGER,
                        size_bytes INTEGER,duration_seconds INTEGER,rating INTEGER,comment TEXT,device_id TEXT,service_id INTEGER,
                        current_path TEXT,original_path TEXT,xml_location TEXT,analysis_path TEXT,image_path TEXT,
                        preview_sha256 TEXT,grid_sha256 TEXT,xml_tempo_entries INTEGER,xml_marks_json TEXT,play_count INTEGER,
                        xml_bpm REAL,grid_bpms_json TEXT,file_type INTEGER,sampler_slots INTEGER,native_bpm REAL);
                    CREATE TABLE preview_heights(track_id TEXT PRIMARY KEY,heights BLOB);
                    CREATE TABLE waveform_match(track_a TEXT,track_b TEXT,difference REAL,PRIMARY KEY(track_a,track_b));
                    CREATE TABLE grid_relation(track_a TEXT,track_b TEXT,relation TEXT,PRIMARY KEY(track_a,track_b));
                    CREATE TABLE source_cue(cue_id TEXT PRIMARY KEY,source_track_id TEXT,source_representation TEXT,cue_json TEXT);
                    CREATE TABLE match_candidate(donor_id TEXT,candidate_id TEXT,evidence_rank INTEGER,
                        PRIMARY KEY(donor_id,candidate_id));
                    CREATE TABLE same_cohort_review(track_a TEXT,track_b TEXT,evidence TEXT,PRIMARY KEY(track_a,track_b));
                """)
                for r in rows:
                    x = xml_tracks.get(r["ID"])
                    signal, grid = assets.get(asset_key(r["AnalysisDataPath"]), (None, None))
                    db.execute("INSERT INTO source_track VALUES (" + ",".join("?"*25) + ")", (
                        r["ID"],r["Title"] or "",r["artist_name"] or "",bool(x),r["FileSize"],r["Length"],
                        r["Rating"] or 0,r["Commnt"] or "",r["DeviceID"],r["ServiceID"],r["FolderPath"],r["OrgFolderPath"],
                        x["attrs"]["Location"] if x else None,r["AnalysisDataPath"],r["ImagePath"],signal,grid,
                        x["tempo"] if x else None,json.dumps(x["marks"] if x else []),r["DJPlayCount"],
                        finite(x['attrs'].get('AverageBpm')) if x else None,json.dumps(x['grid_bpms'] if x else []),
                        r.get("FileType"),None if sampler_slots is None else sampler_slots.get(r["ID"],0),
                        r["BPM"]/100 if isinstance(r.get("BPM"),(int,float)) and r["BPM"]>0 else None))
                    preview = heights.get(asset_key(r["AnalysisDataPath"]))
                    if preview:
                        db.execute("INSERT INTO preview_heights VALUES (?,?)", (r["ID"], preview))
                seen = set()
                for r in native.execute("SELECT * FROM djmdCue WHERE rb_local_deleted=0"):
                    c = dict(r)
                    cue_columns={field.casefold():field for field in IMPORT_COLUMNS['djmdCue']}
                    c={cue_columns.get(key.casefold(),key):value for key,value in c.items()}
                    if c["ContentID"] not in by_id:
                        continue
                    c["representation"] = "native"
                    seen.add(c["ID"])
                    db.execute("INSERT INTO source_cue VALUES (?,?,?,?)", (c["ID"],c["ContentID"],"native",json.dumps(c)))
                for r in native.execute("SELECT ContentID,Cues FROM contentCue WHERE rb_local_deleted=0"):
                    if r["ContentID"] not in by_id:
                        continue
                    for c in json.loads(r["Cues"] or "[]"):
                        if c["ID"] in seen:
                            continue
                        seen.add(c["ID"])
                        c["representation"] = "serialized_only"
                        db.execute("INSERT INTO source_cue VALUES (?,?,?,?)", (c["ID"],r["ContentID"],"serialized_only",json.dumps(c)))
                db.commit()
            progress(80, "Matching file dimensions and waveform fingerprints")
    # Match within and across device cohorts. Cue similarity is supporting evidence only.
    catalog = Catalog(output, {})
    signals = defaultdict(list)
    for t in catalog.tracks.values():
        if t.get("file_type") == SAMPLER_CAPTURE:
            continue
        if t["preview_sha256"] and (t["size_bytes"] or 0) > 0 and (t["duration_seconds"] or 0) > 0:
            signals[t["size_bytes"],t["duration_seconds"],t["preview_sha256"]].append(t["track_id"])
    with closing(sqlite3.connect(output)) as db:
        for ids in signals.values():
            if len(ids) > 50:
                continue
            for n, a in enumerate(sorted(ids)):
                for b in sorted(ids)[n+1:]:
                    ta,tb = catalog.tracks[a],catalog.tracks[b]
                    pa={path_key(ta[k]) for k in ("current_path","original_path","xml_location") if ta[k]}
                    pb={path_key(tb[k]) for k in ("current_path","original_path","xml_location") if tb[k]}
                    shared=bool(pa & pb)
                    if not shared and not (norm(ta["title"])==norm(tb["title"]) and norm(ta["artist"])==norm(tb["artist"]) and ta["title"] and ta["artist"]):
                        continue
                    db.execute("INSERT INTO match_candidate VALUES (?,?,?)",(a,b,1 if shared else 2))
        add_waveform_candidates(db, catalog)
        db.commit()
        progress(90, "Comparing the beat grids of duplicate candidates")
        record_grid_relations(db, backup, dats, catalog)
        db.commit()
    from file_workflow import pair_signature
    parts = {"contents_xml": contents_xml,
             "analysis_files": sum(1 for key, member in dats.items() if "/usbanlz/" in "/" + key and member is not None),
             "fingerprinted_tracks": sum(1 for t in catalog.tracks.values() if t["preview_sha256"]),
             "tracks": len(catalog.tracks)}
    return {"name": backup.name, "zip_path": str(backup), "xml_path": str(xml), "source": str(output),
            "backup_parts": parts,
            "pair_signature":pair_signature(backup,xml,xml_hash,master),
            "version": version, "xml_sha256": xml_hash, "zip_bytes": backup.stat().st_size,
            "unpacked_bytes": sum(i.file_size for i in infos), "file_count": len(infos),
            "input_check": "XML IDs and declared file sizes match the backup",
            "missing_xml_playlist_tracks": sum(i not in xml_tracks for i in playlists),"xml_playlist_ids":playlists}


def enrich_usage(catalog, backup, working, progress):
    master = working / "master.db"
    if not master.exists():
        progress(15, "Reading saved usage dates")
        with zipfile.ZipFile(backup) as archive, archive.open("master.db") as src, master.open("wb") as dst:
            while chunk := src.read(2 * 1024 * 1024):
                dst.write(chunk)
    with closing(open_master(master.resolve())) as db:
        for i, stock, created, play_count, analysed in db.execute("SELECT ID,StockDate,created_at,DJPlayCount,Analysed FROM djmdContent"):
            if i in catalog.tracks:
                catalog.tracks[i]["date_added"] = stock or created
                # rekordbox's XML import reaches the entry created first on a shared path (#255, #263).
                catalog.tracks[i]["created_at"] = created
                catalog.tracks[i]["play_count"] = play_count or 0
                catalog.tracks[i]["analysed"] = bool(analysed)
        # Use the date of an actual saved history. Database update time is unrelated.
        for i, date in db.execute("""SELECT s.ContentID,max(h.DateCreated) FROM djmdSongHistory s
            JOIN djmdHistory h ON h.ID=s.HistoryID
            WHERE s.rb_local_deleted=0 AND h.rb_local_deleted=0 GROUP BY s.ContentID"""):
            if i in catalog.tracks:
                catalog.tracks[i]["last_played"] = date or None
    with closing(open_master(master.resolve())) as db:
        for i,bitrate,sample,depth,bpm,year in db.execute("SELECT ID,BitRate,SampleRate,BitDepth,BPM,ReleaseYear FROM djmdContent"):
            if i in catalog.tracks:
                catalog.tracks[i].update(bitrate=bitrate,sample_rate=sample,bit_depth=depth,bpm=(bpm or 0)/100,year=year)
        from track_tags import native_colour,native_colour_support
        tables={r[0] for r in db.execute("SELECT name FROM sqlite_schema WHERE type='table'")}
        content_columns={r[1] for r in db.execute('PRAGMA table_info(djmdContent)')}
        if 'ISRC' in content_columns:
            for identity, isrc in db.execute('SELECT ID,ISRC FROM djmdContent'):
                if identity in catalog.tracks:
                    catalog.tracks[identity]['isrc'] = isrc or ''
        if 'djmdKey' in tables and 'KeyID' in content_columns:
            for identity,key in db.execute('SELECT c.ID,k.ScaleName FROM djmdContent c LEFT JOIN djmdKey k ON k.ID=c.KeyID'):
                if identity in catalog.tracks:catalog.tracks[identity]['tonality']=key or ''
        colours={};colour_columns=set()
        if 'djmdColor' in tables:
            colour_columns={r[1] for r in db.execute('PRAGMA table_info(djmdColor)')}
            if {'ID','ColorCode','SortKey','Commnt'}<=colour_columns:
                active=' WHERE coalesce(rb_local_deleted,0)=0' if 'rb_local_deleted' in colour_columns else ''
                colours={str(r[0]):dict(zip(('ID','ColorCode','SortKey','Commnt'),r)) for r in db.execute('SELECT ID,ColorCode,SortKey,Commnt FROM djmdColor'+active)}
        catalog.metadata['colour_edit_support']=native_colour_support(db,{'djmdContent':content_columns,'djmdColor':colour_columns},list(colours.values()))
        if 'ColorID' in content_columns:
            for identity,color_id in db.execute('SELECT ID,ColorID FROM djmdContent'):
                if identity in catalog.tracks:catalog.tracks[identity].update(native_colour(color_id,colours.get(str(color_id))))
        catalog.metadata["playlist_options"]=[{"id":i,"name":name} for i,name in db.execute("SELECT ID,Name FROM djmdPlaylist WHERE rb_local_deleted=0 AND coalesce(Attribute,0)!=1 ORDER BY Name")]
        for i,album,composer,genre,label in db.execute("""SELECT c.ID,al.Name,co.Name,g.Name,l.Name
            FROM djmdContent c LEFT JOIN djmdAlbum al ON al.ID=c.AlbumID LEFT JOIN djmdArtist co ON co.ID=c.ComposerID
            LEFT JOIN djmdGenre g ON g.ID=c.GenreID LEFT JOIN djmdLabel l ON l.ID=c.LabelID"""):
            if i in catalog.tracks:
                catalog.tracks[i].update(album=album or "",composer=composer or "",genre=genre or "",label=label or "",playlist_ids=[])
        for i,playlist in db.execute("SELECT ContentID,PlaylistID FROM djmdSongPlaylist WHERE rb_local_deleted=0"):
            if i in catalog.tracks:catalog.tracks[i]["playlist_ids"].append(playlist)
        catalog.metadata["playlist_total"]=db.execute("SELECT count(*) FROM djmdPlaylist WHERE rb_local_deleted=0 AND coalesce(Attribute,0)!=1").fetchone()[0]
        owners={asset_key(t["analysis_path"]).rsplit("/",1)[0] for t in catalog.tracks.values() if t["analysis_path"]}
        for path, in db.execute("SELECT Path FROM contentFile WHERE rb_local_deleted=0"):
            path=asset_key(path)
            if "/usbanlz/" in path:owners.add(path.rsplit("/",1)[0])
        broken=0
        for table, in db.execute("SELECT name FROM sqlite_schema WHERE type='table'"):
            columns={c[1] for c in db.execute('PRAGMA table_info("'+table+'")')}
            if "ContentID" not in columns:continue
            active="r.rb_local_deleted=0 AND " if "rb_local_deleted" in columns else ""
            broken+=db.execute('SELECT count(*) FROM "'+table+'" r LEFT JOIN djmdContent c ON c.ID=r.ContentID WHERE '+active+'r.ContentID IS NOT NULL AND (c.ID IS NULL OR c.rb_local_deleted!=0)').fetchone()[0]
        catalog.metadata["broken_database_links"]=broken
    with zipfile.ZipFile(backup) as archive:
        directories={asset_key(i.filename).rsplit("/",1)[0] for i in archive.infolist() if "/USBANLZ/" in i.filename and not i.is_dir()}
    catalog.metadata["orphan_analysis_folders"]=len(directories-owners)
    refs=catalog.metadata.get("xml_playlist_ids")
    if refs is None:
        try:
            with closing(sqlite3.connect(catalog.source)) as review:
                refs=[r[0] for r in review.execute("SELECT source_track_id FROM projected_xml_playlist_item")]
        except sqlite3.OperationalError:
            refs=[]
    catalog.metadata["broken_xml_targets"]=sorted({i for i in refs if i not in catalog.tracks or not catalog.tracks[i]["october_xml"]})
    catalog.refresh_counts()


MERGE_RULES = {"rating_rule": (None, "highest"), "donor_rule": (None, "newest"), "grid": (None, "donor", "keeper")}


def merge_options(choice, catalog=None, pair_id=None):
    """Keyword arguments of Catalog.merge for one staged decision (#255).

    The donor's grid comes with its cues unless the decision says ``"grid": "keeper"``, but only with
    the byte comparison stored in the decision. The workspace keeps that proof in step with the
    latest comparison of the pair; a stored proof that differs from the catalog's current one is not
    used, so the export and the inspector never disagree. A decision staged by an earlier version
    has no proof, so it keeps the keeper's grid as before.
    """
    proof = choice.get("file_proof")
    current = getattr(catalog, "file_proofs", None)
    if current is not None and proof != current.get(pair_id):
        proof = None
    return {"prefer_auto": bool(choice.get("prefer_auto", False)), "prefer_rating": bool(choice.get("prefer_rating", False)),
            "carry_grid": choice.get("grid", "donor") == "donor", "file_proof": proof,
            "rating_rule": choice.get("rating_rule"), "donor_rule": choice.get("donor_rule")}


def check_merge_rules(choice):
    """Refuse unknown merge rules and two rules for one rating before a decision is staged."""
    if any(choice.get(key) not in allowed for key, allowed in MERGE_RULES.items()):
        raise ValueError("Choose a supported merge rule")
    if choice.get("rating_rule") and choice.get("prefer_rating"):
        raise ValueError("Choose one rule for conflicting ratings")


def decision_map(catalog, decisions):
    mapping, results = {}, {}
    keepers=set()
    for pair_id, choice in decisions.items():
        if choice["action"] != "merge":
            continue
        pair=catalog.pairs[pair_id]
        keeper=choice["keeper"]
        donor=pair["b"] if keeper==pair["a"] else pair["a"]
        if keeper in mapping or donor in mapping or donor in keepers:
            raise ValueError("A staged group has conflicting keeper choices")
        result=catalog.merge(pair,keeper,accumulated=results.get(keeper),**merge_options(choice,catalog,pair_id))
        if result["conflicts"]:
            held = result["conflicts"][0]
            name = cue_slot_name(held.get("kind")) if held.get("type") in ("cue_slot", "cue_label") else None
            raise UserMessage("The staged merge of track {donor} into track {keeper} still has a held conflict ({conflict}). Review that pair in Duplicate review.",
                              donor=donor, keeper=keeper, conflict=held["type"] + (" " + name if name else ""))
        previous=results.get(keeper,{}).get("donors",[])
        result["donors"]=[*previous,donor]
        results[keeper]=result
        keepers.add(keeper)
        mapping[donor]=keeper
    return mapping, results


def export_xml(catalog, decisions, relocations, destination, progress):
    """Export supported XML metadata while keeping the source archive as evidence."""
    from lxml import etree
    from xml.sax.saxutils import quoteattr
    from metadata_overrides import plan as override_plan,apply_xml,change_summary
    xml = Path(catalog.metadata["xml_path"])
    backup = Path(catalog.metadata["zip_path"])
    mapping, results = decision_map(catalog, decisions)
    from export_references import validate_export,validate_reference,restore_note
    export_target=validate_export(catalog,relocations,'xml',mapping)
    field_edits=override_plan(catalog,mapping)
    in_xml = {i for i,t in catalog.tracks.items() if t["october_xml"]}
    result_ids = {mapping.get(i,i) for i in in_xml}
    # Keepers that take a donor's beat grid with its cues, because the files are byte-identical (#255).
    carried = {keeper: result["grid"]["track"] for keeper, result in results.items()
               if result.get("grid", {}).get("track", keeper) != keeper}
    source_tempo, source_bpm = {}, {}
    replacements = {donor:keeper for donor,keeper in mapping.items() if donor in in_xml and keeper not in in_xml}
    # Preserve references to native rows already present in the source XML playlists.
    needed = set()
    source_locations, location_refs, key_types = {}, {}, []
    scan = expat.ParserCreate()
    section = ""
    grid_source = None
    def inspect(name, attrs):
        nonlocal section, grid_source
        if name in ("COLLECTION","PLAYLISTS"):
            section = name
        elif section == "COLLECTION" and name == "TRACK":
            source_locations[attrs["TrackID"]] = attrs.get("Location")
            # The TEMPO list and BPM rekordbox itself wrote for a donor whose grid is carried.
            grid_source = attrs.get("TrackID") if attrs.get("TrackID") in carried.values() else None
            if grid_source:
                source_tempo[grid_source], source_bpm[grid_source] = [], attrs.get("AverageBpm")
        elif section == "COLLECTION" and name == "TEMPO" and grid_source:
            if len(source_tempo[grid_source]) >= MAX_CARRIED_TEMPO:
                raise ValueError("A donor's beat grid in the XML exceeds the size limit")
            source_tempo[grid_source].append(dict(attrs))
        elif section == "PLAYLISTS" and name == "NODE":
            key_types.append(attrs.get("KeyType", "0"))
        elif section == "PLAYLISTS" and name == "TRACK":
            kind = key_types[-1] if key_types else "0"
            if kind == "1":
                if not source_locations:
                    raise UserMessage("An XML playlist location is missing or ambiguous in the collection")
                location_refs[attrs["Key"]] = None
                return
            if kind != "0":
                raise UserMessage("Unsupported XML playlist key type")
            i = mapping.get(attrs["Key"], attrs["Key"])
            if i not in result_ids:
                if i not in catalog.tracks:
                    raise ValueError("Playlist references a track missing from both inputs")
                needed.add(i)
    def finish(name):
        if section == "PLAYLISTS" and name == "NODE":
            key_types.pop()
    scan.StartElementHandler, scan.EndElementHandler = inspect, finish
    scan.StartDoctypeDeclHandler = lambda *a: (_ for _ in ()).throw(ValueError("DTD is unsupported"))
    with xml.open("rb") as stream:
        while chunk := stream.read(2*1024*1024):
            scan.Parse(chunk,False)
        scan.Parse(b"",True)
    result_ids |= needed
    if location_refs:
        locations = playlist_locations(source_locations.items())
        for key in location_refs:
            identity = locations.get(playlist_location_key(key))
            if not identity:
                raise UserMessage("An XML playlist location is missing or ambiguous in the collection")
            location_refs[key] = identity
        del locations
    source_locations.clear()
    for i,value in relocations.items():
        if i not in catalog.tracks or not value.lower().startswith("file:"):
            raise ValueError("Relocation needs a file URI and a known track ID")
    namespace = lambda tag,attrs: "<" + tag + "".join(" "+k+"="+quoteattr(str(v)) for k,v in attrs.items()) + ">"
    working = destination.parent
    master = working / "export-master.db"
    with zipfile.ZipFile(backup) as archive:
        member_index = analysis_dat_index(archive.infolist())
        with archive.open("master.db") as src, master.open("wb") as dst:
            while chunk := src.read(2*1024*1024):
                dst.write(chunk)
        with closing(open_master(master.resolve())) as native:
            native.row_factory=__import__("sqlcipher3").Row
            native_tables={r[0]:{c[1] for c in native.execute('PRAGMA table_info("'+r[0].replace('"','""')+'")')}
                           for r in native.execute("SELECT name FROM sqlite_schema WHERE type='table'")
                           if r[0] in ("djmdArtist","djmdLabel","djmdColor")}
            def native_lookup(table,identity,columns="*"):
                if identity in (None,"") or table not in native_tables:return {}
                active=" AND coalesce(rb_local_deleted,0)=0" if "rb_local_deleted" in native_tables[table] else ""
                found=native.execute("SELECT "+columns+" FROM "+table+" WHERE ID=?"+active,(identity,)).fetchone()
                return dict(found) if found else {}

            def native_track_fields(row,location,donor):
                """Composer, remixer, label, colour, numbers and kind (#206); the replaced XML donor fills unknown values."""
                from track_tags import editable_colour,native_colour
                fields={attr:native_lookup(table,row.get(column),"Name").get("Name")
                        for attr,column,table in (("Composer","ComposerID","djmdArtist"),("Remixer","RemixerID","djmdArtist"),("Label","LabelID","djmdLabel"))}
                colour=None
                if row.get("ColorID") not in (None,"") and "djmdColor" in native_tables:
                    colour=editable_colour(native_colour(row["ColorID"],native_lookup("djmdColor",row["ColorID"])))
                fields["Colour"]="0x"+colour[1:] if colour else None
                for attr,column in (("TrackNumber","TrackNo"),("DiscNumber","DiscNo")):
                    number=row.get(column)
                    fields[attr]=str(number) if isinstance(number,int) and number>0 else None
                fields["Kind"]=NATIVE_FILE_KINDS.get(row.get("FileType"))
                for attr,value in fields.items():
                    if value:continue
                    if donor is not None and donor.get(attr) is not None and (
                            attr!="Kind" or file_suffix(donor.get("Location"))==file_suffix(location)):
                        fields[attr]=donor.get(attr)
                return {attr:value for attr,value in fields.items() if value is not None}

            def native_element(i,donor=None):
                row=dict(native.execute("""SELECT c.*,a.Name AS Artist,al.Name AS Album,g.Name AS Genre,k.ScaleName AS Tonality
                    FROM djmdContent c LEFT JOIN djmdArtist a ON a.ID=c.ArtistID
                    LEFT JOIN djmdAlbum al ON al.ID=c.AlbumID LEFT JOIN djmdGenre g ON g.ID=c.GenreID
                    LEFT JOIN djmdKey k ON k.ID=c.KeyID WHERE c.ID=?""",(i,)).fetchone())
                t=catalog.tracks[i]
                location=relocations.get(i) or t["xml_location"]
                if not location:
                    path=t["original_path"] or t["current_path"]
                    location=validate_reference(restored_playlist_uri(path), export_target)
                attrs=dict(TrackID=i,Name=row["Title"] or "",Artist=row["Artist"] or "",Album=row["Album"] or "",
                           Genre=row["Genre"] or "",Size=row["FileSize"] or 0,TotalTime=row["Length"] or 0,
                           AverageBpm=f'{(row["BPM"] or 0)/100:.2f}',Rating=(row["Rating"] or 0)*51,
                           DateAdded=(row["StockDate"] or "")[:10],Location=location,Comments=row["Commnt"] or "",
                           PlayCount=row["DJPlayCount"] or 0,SampleRate=row["SampleRate"] or 0,BitRate=row["BitRate"] or 0,
                           Tonality=row["Tonality"] or "")
                for attr,column in (('Size','FileSize'),('TotalTime','Length')):
                    if row[column] is None:attrs.pop(attr)
                attrs.update(native_track_fields(row,location,donor))
                element=etree.Element("TRACK",{k:str(v) for k,v in attrs.items()})
                if row.get('ReleaseYear'):element.set('Year',str(row['ReleaseYear']))
                left_out=[]
                if i not in carried:
                    for beat,bpm,ms in restored_grid_beats(archive,member_index,t["analysis_path"],left_out):
                        etree.SubElement(element,"TEMPO",Inizio=f"{ms/1000:.3f}",Bpm=f"{bpm/100:.2f}",Metro="4/4",Battito=str(beat))
                if left_out:
                    grid_beats_omitted[i]=left_out[0]
                apply_cues(element, results.get(i,{"cues":catalog.cues[i],"rating":row["Rating"] or 0}), i)
                apply_grid(element,i)
                apply_xml(element,field_edits.get(i,{}))
                return element

            colours_omitted=0
            # Beats before the start of the audio per rebuilt track, which XML cannot hold (#278).
            grid_beats_omitted={}
            grids_written=[]
            def apply_grid(element,keeper):
                """Put the donor's grid and BPM on a keeper whose merge carries them (#255).

                The donor's own TEMPO list from the input XML is copied as rekordbox wrote it. A donor
                without one in the XML gives the grid of its analysis file, as a rebuilt track does.
                """
                source=carried.get(keeper)
                if source is None:
                    return
                if source_tempo.get(source):
                    entries,bpm=source_tempo[source],source_bpm.get(source)
                else:
                    left_out=[]
                    entries=[dict(Inizio=f"{ms/1000:.3f}",Bpm=f"{tempo/100:.2f}",Metro="4/4",Battito=str(beat))
                             for beat,tempo,ms in restored_grid_beats(archive,member_index,catalog.tracks[source]["analysis_path"],left_out)]
                    if left_out:
                        grid_beats_omitted[keeper]=left_out[0]
                    found=native.execute("SELECT BPM FROM djmdContent WHERE ID=?",(source,)).fetchone()
                    bpm=f"{(found[0] or 0)/100:.2f}" if found else None
                if not entries:
                    raise UserMessage("The beat grid of track {track} could not be read from the inputs",track=source)
                for old in element.findall("TEMPO"):
                    element.remove(old)
                for index,attrs in enumerate(entries):
                    element.insert(index,etree.Element("TEMPO",attrs))
                if bpm is not None:
                    element.set("AverageBpm",bpm)
                grids_written.append(keeper)
            def apply_cues(element,result,keeper):
                nonlocal colours_omitted
                element.set("Rating",str(result["rating"]*51))
                for old in list(element.findall("POSITION_MARK")):
                    element.remove(old)
                group=(keeper,*result.get("donors",()))
                for cue in result["cues"]:
                    kind=cue["Kind"]
                    if kind not in HOT_NUMBERS and kind!=0:
                        raise ValueError("An unsupported cue kind needs native format review")
                    start,end=position(cue)
                    if start is None:
                        raise ValueError("Cue has no timestamp")
                    mark=cue_xml_mark(catalog,cue,group) or {}
                    # The input mark's type is kept while it agrees with the loop end (4 is a loop).
                    kept_type=mark.get("Type") if (mark.get("Type")=="4")==(end>=0) else None
                    attrs=dict(Name=cue.get("Comment") or "",Type=kept_type or ("4" if end>=0 else "0"),
                               Start=f"{start/1000:.3f}",Num=str(HOT_NUMBERS.get(kind,-1)))
                    if end>=0:
                        attrs["End"]=f"{end/1000:.3f}"
                    palette=confirmed_rgb(cue.get("ColorTableIndex"))
                    if all(mark.get(channel) is not None for channel in ("Red","Green","Blue")):
                        attrs.update(Red=mark["Red"],Green=mark["Green"],Blue=mark["Blue"])
                    elif palette:
                        # A palette index whose RGB matched rekordbox's own XML (#231).
                        attrs.update(palette)
                    elif palette_index(cue.get("ColorTableIndex")) or (isinstance(cue.get("Color"),int) and cue["Color"]>=0):
                        # djmdCue.Color is never decoded (#174); unconfirmed palette entries are not written.
                        colours_omitted+=1
                    etree.SubElement(element,"POSITION_MARK",**attrs)

            progress(15,"Writing edited XML and preserving track grids")
            # Stream one collection track or top-level playlist at a time.
            with destination.open("wb") as stream, xml.open("rb") as source_stream:
                stream.write(b'<?xml version="1.0" encoding="UTF-8"?>\n<DJ_PLAYLISTS Version="1.0.0">\n')
                stream.write(etree.tostring(etree.Element('PRODUCT',Name='rekordbox',Version=str(catalog.metadata.get('version','7.2.19')),Company='AlphaTheta'),encoding='UTF-8')+b'\n')
                stream.write(namespace("COLLECTION",{"Entries":len(result_ids)}).encode())
                emitted=set()
                changed_locations = {}
                for event,e in etree.iterparse(source_stream,events=("end",),resolve_entities=False,no_network=True,huge_tree=True):
                    parent=e.getparent()
                    if e.tag=="TRACK" and parent is not None and parent.tag=="COLLECTION":
                        original=e.get("TrackID")
                        i=mapping.get(original,original)
                        if i not in emitted and i in result_ids and (original not in mapping or i not in in_xml):
                            if original in replacements:
                                element=native_element(i,e)
                            else:
                                element=e
                                if i in results:
                                    apply_cues(element,results[i],i)
                                    apply_grid(element,i)
                            if i in relocations:
                                element.set("Location",relocations[i])
                            apply_xml(element,field_edits.get(i,{}))
                            if location_refs and (i in results or i in relocations):
                                changed_locations[i] = element.get("Location")
                            stream.write(etree.tostring(element,encoding="UTF-8"))
                            emitted.add(i)
                        e.clear()
                        while e.getprevious() is not None:
                            del parent[0]
                    elif e.tag=="COLLECTION":
                        for i in sorted(result_ids-emitted):
                            stream.write(etree.tostring(native_element(i),encoding="UTF-8"))
                            emitted.add(i)
                        stream.write(b"</COLLECTION>\n")
                        e.clear()
                    elif e.tag=="PLAYLISTS":
                        for ref in e.iter("TRACK"):
                            key = ref.get("Key")
                            playlist = next(ref.iterancestors("NODE"), None)
                            if playlist is not None and playlist.get("KeyType") == "1":
                                source = location_refs[key]
                                keeper = mapping.get(source, source)
                                if source != keeper or keeper in relocations:
                                    location = changed_locations.get(keeper)
                                    if not location:
                                        raise UserMessage("An XML playlist track needs a destination location")
                                    ref.set("Key", location)
                            elif key in mapping:
                                ref.set("Key", mapping[key])
                        stream.write(etree.tostring(e,encoding="UTF-8"))
                        e.clear()
                stream.write(b"\n</DJ_PLAYLISTS>")
    progress(85,"Validating exported XML IDs and playlist references")
    checked,playlists,_,digest=parse_xml(destination,lambda *_:None)
    if set(checked)!=result_ids or any(i not in checked for i in playlists):
        raise ValueError("Export failed track or playlist validation")
    for identity,fields in field_edits.items():
        if identity not in checked:continue
        expected=etree.Element('TRACK');apply_xml(expected,fields)
        for field in fields:
            from metadata_overrides import XML_FIELDS
            key=XML_FIELDS[field]
            if checked[identity]['attrs'].get(key)!=expected.get(key):raise ValueError('XML metadata verification failed: '+identity+' / '+field)
    return {"track_count":len(result_ids),"merges":len(mapping),"playlist_tracks_recovered":len(needed),
            "metadata_fields":sum(len(fields) for i,fields in field_edits.items() if i in result_ids),
            "metadata_tracks_outside_xml":len(field_edits.keys()-result_ids),
            "metadata_changes_by_field":change_summary({i:f for i,f in field_edits.items() if i in result_ids})["by_field"],
            "relocations":len(relocations),"cue_colours_omitted":colours_omitted,
            "grid_beats_omitted":{"beats":sum(grid_beats_omitted.values()),"tracks":sorted(grid_beats_omitted)[:GRID_OMISSION_EXAMPLES]},
            "grids_carried":{"tracks":len(grids_written),"examples":sorted(grids_written)[:GRID_OMISSION_EXAMPLES]},
            "sha256":digest,"export_target":export_target,"native_backup_status":restore_note(export_target)}

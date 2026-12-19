"""Inventory only user-selected media roots; content hashes are explicit."""
from collections import defaultdict
from pathlib import Path
from urllib.parse import quote
import os
import ntpath
import stat as stat_constants
from user_message import UserText

from engine import path_key

AUDIO = {".mp3",".flac",".wav",".aiff",".aif",".m4a",".aac",".ogg",".opus",".mp4",".avi",".alac"}
CLOUD_FLAGS = 0x1000 | 0x40000 | 0x400000


def cloud_placeholder(stat):
    return bool(getattr(stat,"st_file_attributes",0) & CLOUD_FLAGS or
                getattr(stat,"st_flags",0) & getattr(stat_constants,"SF_DATALESS",0x40000000))


def file_record(path):
    stat=path.stat()
    if not stat_constants.S_ISREG(stat.st_mode):raise OSError("Not a regular media file: "+str(path))
    return {"path":str(path),"size":stat.st_size,"mtime_ns":stat.st_mtime_ns,
            "cloud_only":cloud_placeholder(stat)}


def export_uri(mapping,relative):
    root=mapping.get("export_uri","").rstrip("/")
    if not root:
        return None
    if not root.lower().startswith("file:"):
        raise ValueError("Export root must be a file URI")
    return root+"/"+quote(relative.as_posix(),safe="/")


def scan(tracks,mappings,progress):
    if not 1<=len(mappings)<=20:
        raise ValueError("Choose between one and twenty media roots")
    files=[]
    warnings=[]
    indexes=defaultdict(list)
    exact=defaultdict(list)
    validated=[]
    entries=0
    def visited():
        # Every directory entry counts, so a folder of non-audio files still reaches Cancel checkpoints.
        nonlocal entries
        entries+=1
        if entries%500==0:progress(10,UserText('Indexed {count} media files',count=len(files)))
    for mapping in mappings:
        root=Path(mapping.get("root","")).expanduser().resolve()
        if not root.is_dir():
            warnings.append("Root unavailable: "+str(root))
            continue
        if root==Path(root.anchor):
            raise ValueError("Select a media folder rather than the entire system drive")
        mapping={**mapping,"root":str(root)}
        validated.append(mapping)
        if mapping.get("export_uri") and not mapping["export_uri"].lower().startswith("file:"):
            raise ValueError("Export root must be a file URI")
        def on_error(error):
            warnings.append(str(error))
        for directory,dirs,names in os.walk(root,followlinks=False,onerror=on_error):
            dirs[:]=[d for d in dirs if not Path(directory,d).is_symlink() and not Path(directory,d).is_junction()]
            visited()
            for name in names:
                visited()
                path=Path(directory,name)
                if path.suffix.casefold() not in AUDIO or path.is_symlink():
                    continue
                try:
                    record=file_record(path)
                except OSError as error:
                    warnings.append(str(error))
                    continue
                relative=path.relative_to(root)
                record["export_uri"]=export_uri(mapping,relative)
                files.append(record)
                indexes[name.casefold(),record["size"]].append(record)
                if mapping.get("recorded_prefix"):
                    recorded=mapping["recorded_prefix"].rstrip("/\\")+"/"+relative.as_posix()
                    exact[path_key(recorded),record["size"]].append(record)
    matches={};referenced=set()
    for n,(i,track) in enumerate(tracks.items()):
        recorded=[track.get(k) for k in ("current_path","original_path","xml_location") if track.get(k)]
        candidates=[]
        evidence=""
        for value in recorded:
            records=exact.get((path_key(value),track["size_bytes"]))
            if records:
                candidates.extend(records)
                evidence="mapped_path_and_size"
        if not candidates:
            for value in recorded:
                name=ntpath.basename(path_key(value))
                candidates.extend(indexes.get((name,track["size_bytes"]),[]))
            evidence="filename_and_size"
        unique={r["path"]:r for r in candidates}
        candidates=list(unique.values())
        referenced.update(unique)
        if len(candidates)==1:
            record=candidates[0]
            status="cloud_only" if record["cloud_only"] else "found"
        elif candidates:
            status="ambiguous"
        else:
            status="not_found" if not warnings and validated else "unverified"
        matches[i]={"status":status,"evidence":evidence if candidates else None,"candidates":candidates[:20],
                    "candidate_count":len(candidates)}
        if n%3000==0:
            progress(30+int(65*n/max(len(tracks),1)),UserText('Checked {done} / {total} library references',done=n,total=len(tracks)))
    from collections import Counter
    return {"roots":validated,"file_count":len(files),"warnings":warnings[:100],"matches":matches,
            "orphans":[r for r in files if r['path'] not in referenced],
            "counts":dict(Counter(r["status"] for r in matches.values())),
            "note":"Not found means absent from these scanned roots. Other drives and cloud sources may still contain the audio."}


def path_matched(match):
    """True when the entry's one candidate was found by its recorded path and size, not by name (#255)."""
    candidate=(match.get("candidates") or [{}])[0]
    listed=candidate.get("evidence")
    return "mapped_path_and_size" in (listed if isinstance(listed,list) else [match.get("evidence")])


def verify_pair(catalog,inventory,pair_id,progress):
    if pair_id not in catalog.pairs:
        raise ValueError("Unknown duplicate pair")
    records=[];by_path=[]
    for i in (catalog.pairs[pair_id]["a"],catalog.pairs[pair_id]["b"]):
        match=inventory.get("matches",{}).get(i,{})
        if match.get("status")!="found" or len(match.get("candidates",[]))!=1:
            raise ValueError("Both siblings need one local candidate before content verification")
        records.append(match["candidates"][0])
        by_path.append(path_matched(match))
    from audio_hash_io import MAX_AUDIO_READ, local_file_state, read_local_digest

    files = {}
    total = done = 0
    hashes = {}
    try:
        for record in records:
            path = Path(record["path"])
            before = path.lstat()
            if cloud_placeholder(before):
                raise ValueError("Cloud-only content is held for explicit download outside this scan")
            state = local_file_state(path, before)
            if (before.st_size, before.st_mtime_ns) != (record["size"], record["mtime_ns"]):
                raise ValueError("A file changed since the inventory. Scan the root again.")
            existing = files.get(record["path"])
            if existing is not None and existing[1] != state:
                raise ValueError("A file changed since the inventory. Scan the root again.")
            if existing is None:
                files[record["path"]] = (path, state)
                total += state[1]
                if total > MAX_AUDIO_READ:
                    raise ValueError("The selected files exceed the audio read budget for one comparison (8 GiB).")

        def checkpoint(size):
            nonlocal done
            done += size
            progress((95 * done) // total, "Reading local media for SHA-256 verification")

        for name, (path, state) in files.items():
            checkpoint(0)
            hashes[name] = read_local_digest(path, state, checkpoint).hex()
        for path, state in files.values():
            if local_file_state(path) != state:
                raise OSError("Audio changed")
    except InterruptedError:
        raise
    except OSError:
        raise ValueError("A media file became unavailable or changed during hashing. Scan the root again.") from None
    same=len(set(hashes.values()))==1
    # A proof that the two entries' audio is identical needs each entry's own file, found by its recorded
    # path: a file found by name and size may not be that entry's file. One file found by path for both
    # entries is literally the same file (#255).
    kind=None
    if same and all(by_path):
        kind="same_file" if len(files)==1 else "identical_bytes"
    return {"pair_id":pair_id,"same_file_bytes":same,"proof_kind":kind,
            "paths":[r["path"] for r in records],"sha256":hashes}

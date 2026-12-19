"""Experimental native backup writer for isolated rekordbox restore testing."""
from contextlib import closing
from copy import copy
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from time import monotonic
from uuid import uuid4
import json
import os
import zipfile
from xml.etree import ElementTree

from engine import decision_map, position
from hot_cue_banks import check_bank_merges, check_sampler_merges
from metadata_overrides import plan as override_plan,apply_native,change_summary

# Rekordbox indexes rb_local_deleted on its own and stores no planner statistics.
# Given "ContentID=? AND rb_local_deleted=0", SQLite can choose that index and
# visit nearly every row of a table for each merged track. The unary plus keeps
# the flag out of index selection, so the track's own index drives each lookup.
ACTIVE="+rb_local_deleted=0"


def mutable_copy(path):
    from sqlcipher3 import dbapi2 as cipher
    from pyrekordbox.masterdb.database import BLOB
    from pyrekordbox.utils import deobfuscate
    db=cipher.connect(str(path))
    key=deobfuscate(BLOB).replace("'","''")
    db.execute("PRAGMA key='"+key+"'")
    db.row_factory=__import__("sqlcipher3").Row
    return db


class RawMemberInfo(zipfile.ZipInfo):
    """Keep the central filename encoding consistent with the raw local header."""
    __slots__=()
    def __init__(self,source):
        super().__init__(source.filename,source.date_time)
        for attribute in zipfile.ZipInfo.__slots__:
            if hasattr(source,attribute):setattr(self,attribute,getattr(source,attribute))
    def _encodeFilenameFlags(self):
        return self.filename.encode('utf-8' if self.flag_bits&0x800 else 'cp437'),self.flag_bits


def copy_member_raw(source, target, info, end_offset, on_bytes=None):
    """Preserve compressed bytes, including Zip64 local headers and descriptors.

    zipfile has no public compressed-copy API. Only this helper uses its writer
    bookkeeping. Finalization by zipfile rebuilds the central directory offsets.
    """
    member=RawMemberInfo(info)
    target.fp.seek(target.start_dir)
    member.header_offset=target.fp.tell()
    source.fp.seek(info.header_offset)
    remaining=end_offset-info.header_offset
    if remaining<30:
        raise ValueError("Invalid ZIP member boundary")
    while remaining:
        chunk=source.fp.read(min(2*1024**2,remaining))
        if not chunk:
            raise ValueError("Truncated source ZIP member")
        target.fp.write(chunk)
        remaining-=len(chunk)
        if on_bytes:on_bytes(len(chunk))
    target.filelist.append(member)
    target.NameToInfo[member.filename]=member
    target.start_dir=target.fp.tell()
    target._didModify=True


class _ByteProgress:
    """Poll cooperative cancellation without emitting a notification per chunk."""
    def __init__(self,progress,start,end,total,message):
        self.progress=progress;self.start=start;self.end=end;self.total=max(1,total);self.message=message
        self.done=0;self.reported=0;self.when=monotonic()
        progress(start,message)

    def advance(self,count):
        self.done+=count;now=monotonic()
        if self.done-self.reported>=16*1024**2 or now-self.when>=.25:
            self.progress(self.start+(self.end-self.start)*min(self.done/self.total,1),self.message)
            self.reported=self.done;self.when=now

    def finish(self):self.progress(self.end,self.message)


def _rewrite_archive(source_path, temporary, replacements, progress):
    with zipfile.ZipFile(source_path) as source, zipfile.ZipFile(temporary,"w",allowZip64=True) as target:
        infos=sorted(source.infolist(),key=lambda i:i.header_offset)
        names=[i.filename for i in infos]
        if len(names)!=len(set(names)):
            raise ValueError("Backup contains repeated ZIP paths")
        ends=[i.header_offset for i in infos[1:]]+[source.start_dir]
        sizes={name:path.stat().st_size if isinstance(path,Path) else len(path) for name,path in replacements.items()}
        total=sum(sizes[info.filename] if info.filename in replacements else max(0,end-info.header_offset) for info,end in zip(infos,ends))
        copying=_ByteProgress(progress,35,90,total,"Copying backup data")
        for info,end in zip(infos,ends):
            if info.filename in replacements:
                replacement=replacements[info.filename]
                member=copy(info)
                # Clear flags managed by zipfile for the newly compressed entry.
                member.flag_bits=0
                if isinstance(replacement,Path):
                    with replacement.open("rb") as src,target.open(member,"w",force_zip64=True) as dst:
                        while chunk:=src.read(2*1024**2):
                            dst.write(chunk)
                            copying.advance(len(chunk))
                else:
                    target.writestr(member,replacement)
                    copying.advance(len(replacement))
            else:
                copy_member_raw(source,target,info,end,copying.advance)
        copying.finish()
    verifying=_ByteProgress(progress,90,99,2*sum(sizes.values()),"Verifying replaced backup data")
    with zipfile.ZipFile(temporary) as checked,zipfile.ZipFile(source_path) as original:
        if checked.namelist()!=[i.filename for i in sorted(original.infolist(),key=lambda i:i.header_offset)]:
            raise ValueError("Backup member list changed unexpectedly")
        for info in checked.infolist():
            if info.filename not in replacements:
                prior=original.getinfo(info.filename)
                if (info.CRC,info.file_size,info.compress_size)!=(prior.CRC,prior.file_size,prior.compress_size):
                    raise ValueError("An unrelated backup member changed")
        for name,replacement in replacements.items():
            expected=sha256()
            if isinstance(replacement,Path):
                with replacement.open("rb") as stream:
                    while chunk:=stream.read(2*1024**2):expected.update(chunk);verifying.advance(len(chunk))
            else:
                expected.update(replacement)
                verifying.advance(len(replacement))
            actual=sha256()
            with checked.open(name) as stream:
                while chunk:=stream.read(2*1024**2):actual.update(chunk);verifying.advance(len(chunk))
            if actual.digest()!=expected.digest():
                raise ValueError("Replaced backup member failed verification")
    verifying.finish()


def rewrite_archive(source_path, destination, replacements, progress):
    temporary=destination.with_suffix(".partial")
    try:
        _rewrite_archive(source_path,temporary,replacements,progress)
        os.replace(temporary,destination)
    except Exception:
        # A cancelled copy must never replace a previous validated destination.
        # The session cleanup also retries removal if the OS temporarily holds it.
        try:temporary.unlink(missing_ok=True)
        except OSError:pass
        raise


def export_native(catalog,decisions,relocations,destination,progress):
    mapping,results=decision_map(catalog,decisions)
    from export_verification import require_native_merge_grids
    # This writer changes master.db only; it cannot put a donor's grid in the keeper's analysis files (#255).
    require_native_merge_grids(catalog,results,'zip')
    from export_references import validate_export,restore_note
    export_target=validate_export(catalog,relocations,'zip',mapping)
    field_edits=override_plan(catalog,mapping)
    folder=destination.parent
    master=folder/"native-master.db"
    backup=Path(catalog.metadata["zip_path"])
    with zipfile.ZipFile(backup) as archive:
        try:contents=archive.read("contents.xml")
        except KeyError:
            from file_workflow import NO_CONTENTS
            raise ValueError(NO_CONTENTS) from None
        with archive.open("master.db") as src,master.open("wb") as dst:
            while chunk:=src.read(2*1024**2):dst.write(chunk)
    progress(5,"Applying decisions to an encrypted database copy")
    timestamp=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]+" +00:00"
    with closing(mutable_copy(master)) as db:
        tables={r[0]:{c[1] for c in db.execute('PRAGMA table_info("'+r[0]+'")')}
                for r in db.execute("SELECT name FROM sqlite_schema WHERE type='table'")}
        before=db.execute("SELECT count(*) FROM djmdContent WHERE rb_local_deleted=0").fetchone()[0]
        registry=db.execute("SELECT int_1 FROM agentRegistry WHERE registry_id='localUpdateCount'").fetchone()
        if registry is None:
            raise ValueError("Unsupported update registry; native export was stopped")
        usn=registry[0] or 0
        changed=0
        def next_usn():
            nonlocal usn,changed
            usn+=1;changed+=1
            return usn

        def update(table,where,params,values):
            nonlocal usn,changed
            count=db.execute('SELECT count(*) FROM "'+table+'" WHERE '+where,params).fetchone()[0]
            if not count:return
            usn+=1
            values=dict(values)
            if "rb_local_usn" in tables[table]:values["rb_local_usn"]=usn
            if "updated_at" in tables[table]:values["updated_at"]=timestamp
            if "rb_local_synced" in tables[table]:values["rb_local_synced"]=0
            fields=list(values)
            sql='UPDATE "'+table+'" SET '+",".join('"'+k+'"=?' for k in fields)+" WHERE "+where
            db.execute(sql,[values[k] for k in fields]+list(params))
            changed+=count

        with db:
            check_bank_merges(db, tables, mapping, results)
            check_sampler_merges(db, tables, mapping)
            for donor,keeper in mapping.items():
                keep_uuid=db.execute("SELECT UUID FROM djmdContent WHERE ID=?",(keeper,)).fetchone()[0]
                # Retire registration/gain rows belonging to discarded source assets.
                for table,columns in tables.items():
                    if "ContentID" not in columns or table=="djmdCue":
                        continue
                    if table in ("contentFile","contentCue","djmdMixerParam"):
                        if "rb_local_deleted" not in columns:
                            raise ValueError("Unsupported relation "+table)
                        update(table,"ContentID=? AND "+ACTIVE,(donor,),{"rb_local_deleted":1})
                    else:
                        values={"ContentID":keeper}
                        if "ContentUUID" in columns:values["ContentUUID"]=keep_uuid
                        update(table,"ContentID=?"+(" AND "+ACTIVE if "rb_local_deleted" in columns else ""),(donor,),values)
                for table,columns in tables.items():
                    for field in ("ContentID1","ContentID2"):
                        if field in columns:
                            update(table,'"'+field+'"=?',(donor,),{field:keeper})
                update("djmdContent","ID=?",(donor,),{"rb_local_deleted":1})

            final_cues={}
            for keeper,result in results.items():
                keep_uuid=db.execute("SELECT UUID FROM djmdContent WHERE ID=?",(keeper,)).fetchone()[0]
                donors=result.get("donors",[result["donor"]])
                selected_ids={c.get("ID") for c in result["cues"]}
                group_ids=[keeper,*donors]
                placeholders=",".join("?" for _ in group_ids)
                existing=list(db.execute("SELECT * FROM djmdCue WHERE ContentID IN ("+placeholders+") AND "+ACTIVE,group_ids))
                for c in existing:
                    if c["ID"] not in selected_ids:
                        update("djmdCue","ID=?",(c["ID"],),{"rb_local_deleted":1})
                for cue in result["cues"]:
                    row=db.execute("SELECT * FROM djmdCue WHERE ID=?",(cue.get("ID"),)).fetchone()
                    if row is None:
                        # A serialized-only cue can be reconstructed using its saved
                        # seek/frame fields. XML-only cues lack native seek metadata.
                        if cue.get("representation")=="xml":
                            raise ValueError("A staged XML-only cue needs native cue conversion validation")
                        source_cue=None
                        for cache in db.execute("SELECT Cues FROM contentCue WHERE ContentID IN ("+placeholders+")",group_ids):
                            source_cue=next((c for c in json.loads(cache[0] or "[]") if c.get("ID")==cue.get("ID")),None)
                            if source_cue:break
                        if not source_cue:
                            raise ValueError("Native cue metadata unavailable for "+str(cue.get("ID")))
                        values={k:v for k,v in source_cue.items() if k in tables["djmdCue"]}
                        values.update(ContentID=keeper,ContentUUID=keep_uuid,UUID=values.get("UUID") or str(uuid4()),
                                      created_at=values.get("created_at") or timestamp,updated_at=timestamp,rb_local_deleted=0)
                        usn+=1
                        values["rb_local_usn"]=usn
                        fields=list(values)
                        db.execute("INSERT INTO djmdCue ("+",".join('"'+f+'"' for f in fields)+") VALUES ("+",".join("?" for _ in fields)+")",[values[f] for f in fields])
                        changed+=1
                    values={k:v for k,v in cue.items() if k in tables["djmdCue"] and k not in ("ID","ContentUUID","UUID","ContentID","created_at","rb_local_usn","usn")}
                    values.update(ContentID=keeper,ContentUUID=keep_uuid,rb_local_deleted=0)
                    update("djmdCue","ID=?",(cue["ID"],),values)
                rows=[dict(c) for c in db.execute("SELECT * FROM djmdCue WHERE ContentID=? AND "+ACTIVE+" ORDER BY Kind,InMsec",(keeper,))]
                final_cues[keeper]=rows
                mirrored=json.dumps(rows,ensure_ascii=False,separators=(",",":"))
                existing_cache=db.execute("SELECT ID FROM contentCue WHERE ContentID=? AND "+ACTIVE,(keeper,)).fetchone()
                if existing_cache:
                    update("contentCue","ID=?",(existing_cache[0],),{"Cues":mirrored,"rb_cue_count":len(rows)})
                else:
                    usn+=1
                    db.execute("""INSERT INTO contentCue
                        (ID,ContentID,Cues,rb_cue_count,UUID,rb_local_deleted,rb_local_usn,created_at,updated_at)
                        VALUES (?,?,?,?,?,0,?,?,?)""",(str(uuid4()),keeper,mirrored,len(rows),str(uuid4()),usn,timestamp,timestamp))
                update("djmdContent","ID=?",(keeper,),{"Rating":result["rating"],"CueUpdated":1})
            for track,uri in relocations.items():
                from urllib.parse import urlsplit,unquote
                parsed=urlsplit(uri,allow_fragments=False)
                if parsed.scheme!="file":
                    raise ValueError("Native relocation requires a file URI")
                path=unquote(parsed.path)
                if parsed.netloc.lower() not in ("","localhost"):path="//"+parsed.netloc+path
                elif len(path)>2 and path[0]=="/" and path[2]==":":path=path[1:]
                row=db.execute("SELECT ServiceID FROM djmdContent WHERE ID=?",(track,)).fetchone()
                if row is None:raise ValueError("Unknown native relocation track")
                if row[0] not in (0,None):
                    raise ValueError("Cloud-associated references need a verified cloud relocation workflow")
                if track in mapping:raise ValueError("Relocate the chosen keeper rather than a retired donor")
                update("djmdContent","ID=?",(track,),{"FolderPath":path.replace("\\","/")})
            new_metadata_rows=apply_native(db,tables,field_edits,update,timestamp,next_usn)
            db.execute("UPDATE agentRegistry SET int_1=?,updated_at=? WHERE registry_id='localUpdateCount'",(usn,timestamp))

            after=db.execute("SELECT count(*) FROM djmdContent WHERE rb_local_deleted=0").fetchone()[0]
            if after!=before-len(mapping):raise ValueError("Native track count validation failed")
            for table,columns in tables.items():
                if "ContentID" in columns:
                    deleted="r.rb_local_deleted=0 AND " if "rb_local_deleted" in columns else ""
                    dangling=db.execute('SELECT count(*) FROM "'+table+'''"
                        r LEFT JOIN djmdContent c ON c.ID=r.ContentID WHERE '''+deleted+"""r.ContentID IS NOT NULL
                        AND (c.ID IS NULL OR c.rb_local_deleted!=0)""").fetchone()[0]
                    if dangling:raise ValueError("Active native relation points at retired content in "+table)
            for keeper,result in results.items():
                actual={(c["Kind"],c["InMsec"],c["OutMsec"] if c["OutMsec"] is not None and c["OutMsec"]>=0 else -1) for c in final_cues[keeper]}
                expected={(c["Kind"],*position(c)) for c in result["cues"]}
                if actual!=expected:raise ValueError("Native cue verification failed")
            if [tuple(r) for r in db.execute("PRAGMA integrity_check")]!=[("ok",)]:
                raise ValueError("Native database integrity check failed")
        if db.execute("PRAGMA cipher_integrity_check").fetchone():
            raise ValueError("Encrypted page verification failed")
    root=ElementTree.fromstring(contents)
    for value in root.iter("VALUE"):
        if value.get("name")=="CONTENT_NUM":value.set("val",str(after))
    contents=ElementTree.tostring(root,encoding="utf-8",xml_declaration=True)
    progress(30,"Database validated; copying compressed backup data")
    rewrite_archive(backup,destination,{"master.db":master,"contents.xml":contents},progress)
    return {"active_tracks_before":before,"active_tracks_after":after,"merges":len(mapping),"changed_rows":changed,
            "relocations":len(relocations),"metadata_fields":sum(len(v) for v in field_edits.values()),"new_metadata_rows":new_metadata_rows,
            "metadata_changes_by_field":change_summary(field_edits)["by_field"],
            "bytes":destination.stat().st_size,"local_update_count":usn,
            "format":"Experimental native rekordbox Backup Library ZIP",
            "export_target":export_target,"restore_validation":restore_note(export_target)}

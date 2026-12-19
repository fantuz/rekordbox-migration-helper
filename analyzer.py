"""Inspect a desktop library through private database copies, never source SQL."""
from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import time
import stat as stat_constants
from user_message import UserText

from engine import is_auto
from media import cloud_placeholder
from metadata_export import capture_database
from platform_paths import database_names
from report_files import save_json
from sync_state import cloud_sync_state
import cloud_twins
import rekordbox_unreadable


COMPATIBILITY=[
    {"version":"5 and earlier","format":"Legacy .edb database / collection XML","status":"XML statistics; native database file inventory",
     "detail":"Select a collection XML export for track counts, title, artist, BPM, duration and other exported fields. Native .edb track records are not decoded yet, so their item count is unavailable. Full native checks require a converted copy. This row describes tool support, not the condition of a v6/v7 library."},
    {"version":"6","format":"SQLCipher SQLite · master.db","status":"Schema-based read-only checks",
     "detail":"The reader targets this format family. Validation against a genuine v6 sample is pending."},
    {"version":"7","format":"SQLCipher SQLite · master.db","status":"Reader checked with v7.2.19 backup data",
     "detail":"Source-folder checks run on a private copy. A restore and live-library check in Windows rekordbox remain pending."},
    {"version":"USB / device export","format":"export.pdb or exportLibrary.db","status":"Detected separately",
     "detail":"Classic Device Library and OneLibrary (formerly Device Library Plus) are device formats. Their records are not decoded here."},
]


def quoted(name):
    return '"'+name.replace('"','""')+'"'


def file_stamp(path):
    try:
        value=path.stat()
        return {"bytes":value.st_size,"mtime_ns":value.st_mtime_ns,"inode":value.st_ino,
                "device":value.st_dev,"ctime_ns":value.st_ctime_ns}
    except FileNotFoundError:
        return None


def source_stamps(root,database_name='master.db'):
    return {'master.db'+suffix:file_stamp(root/(database_name+suffix)) for suffix in ('','-wal','-journal')}


def snapshot_database(root,destination,progress,database_name='master.db'):
    before=source_stamps(root,database_name)
    if not before["master.db"]:raise ValueError("The source master.db is unavailable")
    destination.mkdir(parents=True,exist_ok=True)
    copied=[]
    for name,stamp in before.items():
        if not stamp:continue
        source=root/(database_name+name[len('master.db'):])
        if source.is_symlink():raise ValueError('Select an ordinary database and journal, not linked files')
        if cloud_placeholder(source.stat()):
            raise ValueError("A source database or journal file is online-only. Make it available locally before capturing a snapshot.")
        digest=sha256()
        with source.open("rb") as src,(destination/name).open("xb") as out:
            while chunk:=src.read(2*1024**2):
                out.write(chunk)
                digest.update(chunk)
                progress(10,UserText('Copying {name} into the private analysis workspace',name=name))
        copied.append({"name":name,**stamp,"sha256":digest.hexdigest()})
        progress(15,UserText('Copied {name} into the private analysis workspace',name=name))
    if source_stamps(root,database_name)!=before:
        raise ValueError("The source database changed during capture. Close rekordbox, pause library sync and try again.")
    return copied,before


def analysis_folder(path):
    value=str(path or "").replace("\\","/").casefold()
    marker="usbanlz/"
    return marker+value.split(marker,1)[1].rsplit("/",1)[0] if marker in value else None


def inventory_message(entries,max_entries,location):
    """The progress text of the metadata walk, with its counts kept apart for the page (#196)."""
    if max_entries is None:
        return UserText('Source file inventory: {count} entries inspected · {location}',count=entries,location=location)
    return UserText('Source file inventory: {count} entries inspected (limit {limit}) · {location}',
                       count=entries,limit=max_entries,location=location)


def footprint(root,progress,recursive=False,max_entries=None,max_seconds=None,max_depth=16, *, analysis_folder_bytes=None):
    """A cancellable metadata walk. Ordinary captures never enter subdirectories."""
    deadline=time.monotonic()+max_seconds if max_seconds is not None else None
    totals=defaultdict(lambda:{"files":0,"bytes":0})
    directories=set();warnings=[];files=total=cloud=entries=skipped=unreadable=0
    folder_inventory = {} if recursive and analysis_folder_bytes is not None else None
    root_info=Path(root).stat();seen={(root_info.st_dev,root_info.st_ino)};folder_counts=Counter()
    pending=[(Path(root),0)];limit=None
    while pending and not limit:
        folder,depth=pending.pop()
        location=str(folder.relative_to(root))[:180]
        progress(30,inventory_message(entries,max_entries,location))
        try:
            with os.scandir(folder) as children:
                for item in children:
                    if max_entries is not None and entries>=max_entries:limit='entry_limit';break
                    if deadline is not None and time.monotonic()>=deadline:limit='time_limit';break
                    entries+=1
                    if entries%128==0:progress(30,inventory_message(entries,max_entries,location))
                    try:
                        info=item.stat(follow_symlinks=False)
                        if item.is_symlink() or getattr(info,'st_file_attributes',0)&0x400:
                            skipped+=1;continue
                        if stat_constants.S_ISDIR(info.st_mode):
                            if not recursive:continue
                            if depth>=max_depth or cloud_placeholder(info):skipped+=1;continue
                            # Windows DirEntry.stat can omit device/inode identity.
                            identity_info=os.stat(item.path,follow_symlinks=False) if os.name=='nt' else info
                            identity=(identity_info.st_dev,identity_info.st_ino)
                            if identity[0]!=root_info.st_dev or (identity[1] and identity in seen):skipped+=1;continue
                            if identity[1]:seen.add(identity)
                            pending.append((Path(item.path),depth+1));continue
                        if not stat_constants.S_ISREG(info.st_mode):skipped+=1;continue
                    except OSError as error:
                        unreadable+=1
                        if len(warnings)<20:warnings.append(str(error))
                        continue
                    path=Path(item.path);extension=path.suffix.lower() or "(no extension)"
                    totals[extension]['files']+=1;totals[extension]['bytes']+=info.st_size
                    files+=1;total+=info.st_size
                    relative=path.relative_to(root);folder_counts[relative.parts[0] if len(relative.parts)>1 else "."]+=1
                    if cloud_placeholder(info):cloud+=1
                    key=analysis_folder(relative)
                    if key:
                        directories.add(key)
                        if folder_inventory is not None:
                            physical = relative.parent.as_posix()
                            # Require the key to match whole directory components.
                            if ('/' + physical.casefold()).endswith('/' + key):
                                original, total_bytes = folder_inventory.get(key, (physical, 0))
                                observed = total_bytes + info.st_size if physical == original and total_bytes is not None else None
                                folder_inventory[key] = (original, observed)
        except InterruptedError:raise
        except OSError as error:
            unreadable+=1
            if len(warnings)<20:warnings.append(str(error))
    complete=not limit and not skipped and not unreadable
    if complete and folder_inventory is not None:
        analysis_folder_bytes.update({key: observed for key, (_, observed) in folder_inventory.items()})
    return {"files":files,"bytes":total,"cloud_placeholders":cloud,
            "scope":"recursive" if recursive else "top_level","complete":complete,"limit_reached":limit,
            "entries_inspected":entries,"entry_limit":max_entries,"skipped_entries":skipped,
            "max_depth":max_depth,"max_seconds":max_seconds,"files_by_top_level_folder":dict(folder_counts),
            "extensions":[{"extension":extension,**values} for extension,values in sorted(totals.items(),key=lambda row:row[1]['bytes'],reverse=True)],
            "warnings":warnings,"unreadable_entries":unreadable},directories if recursive and complete else None


def database_statistics(db,tables):
    """Planner statistics and free pages of the private copy, as information only (#253). Nothing here is a finding."""
    def number(sql):
        row=db.execute(sql).fetchone()
        return row[0] if row else None
    pages,free,size=number("PRAGMA page_count"),number("PRAGMA freelist_count"),number("PRAGMA page_size")
    flagged=[]
    for table in sorted(tables):
        if table.startswith("sqlite_"):continue
        try:
            if (db.execute("SELECT count(*) FROM "+quoted(table)).fetchone()[0] or 0)<100:continue
            for index in db.execute("PRAGMA index_list("+quoted(table)+")").fetchall():
                columns=db.execute("PRAGMA index_info("+quoted(index[1])+")").fetchall()
                if not columns or columns[0][2] is None:continue
                distinct=db.execute("SELECT count(DISTINCT "+quoted(columns[0][2])+") FROM "+quoted(table)).fetchone()[0]
                if distinct<=20:flagged.append({"table":table,"index":index[1],"column":columns[0][2],"distinct_values":distinct})
        except Exception:continue
    return {"page_count":pages,"page_size":size,"free_pages":free,
            "free_bytes":free*size if free is not None and size is not None else None,
            "planner_statistics_present":"sqlite_stat1" in tables,
            "low_cardinality_indexes":flagged}

def inspect_database(path,asset_folders):
    with path.open("rb") as stream:plaintext=stream.read(16)==b"SQLite format 3\x00"
    from research_capture import open_capture
    db=open_capture(path)
    with closing(db):
        # Opening the private copy permits its own journal recovery. No database
        # connection is ever made to the selected source path.
        db.execute("SELECT count(*) FROM sqlite_schema").fetchone()
        db.execute("PRAGMA query_only=ON")
        integrity=[row[0] for row in db.execute("PRAGMA integrity_check(20)")]
        tables={row[0] for row in db.execute("SELECT name FROM sqlite_schema WHERE type='table'")}
        columns={name:{row[1] for row in db.execute("PRAGMA table_info("+quoted(name)+")")} for name in tables}
        storage=database_statistics(db,tables)
        schema_digest=sha256(json.dumps({name:sorted(cols) for name,cols in sorted(columns.items())},sort_keys=True).encode()).hexdigest()
        result={"encryption":"Unencrypted SQLite" if plaintext else "SQLCipher SQLite",
                "integrity":integrity,"integrity_ok":integrity==["ok"],"table_count":len(tables),
                "schema_sha256":schema_digest,"sqlite_user_version":db.execute("PRAGMA user_version").fetchone()[0],
                "tables":sorted(tables),"storage_statistics":storage,"missing_core_columns":[],"counters":{},"health":{},"notes":[]}
        for field in ("ID","Title","FolderPath"):
            if field not in columns.get("djmdContent",set()):result["missing_core_columns"].append("djmdContent."+field)
        if result["missing_core_columns"]:
            result["notes"].append("This database does not expose the desktop track schema required for detailed checks.")
            return result

        def active(table,alias=""):
            return "coalesce("+(alias+"." if alias else "")+"rb_local_deleted,0)=0" if "rb_local_deleted" in columns[table] else "1=1"

        def rows(table,wanted):
            if table not in tables:return []
            fields=','.join(quoted(name) if name in columns[table] else "NULL AS "+quoted(name) for name in wanted)
            return [dict(zip(wanted,row)) for row in db.execute("SELECT "+fields+" FROM "+quoted(table)+" WHERE "+active(table))]

        tracks=rows("djmdContent",["ID","Title","FolderPath","OrgFolderPath","FileSize","Length","FileType","Rating","DJPlayCount","Analysed","AnalysisDataPath","ArtistID","AlbumID","DeviceID","ServiceID","BPM","KeyID","created_at"])
        ids={t["ID"] for t in tracks}
        cues=rows("djmdCue",["ContentID","Comment"])
        cue_groups=defaultdict(list)
        for cue in cues:
            if cue["ContentID"] in ids:cue_groups[cue["ContentID"]].append(cue)
        counters={"tracks":len(tracks),"rated":sum(bool(t["Rating"]) for t in tracks) if "Rating" in columns["djmdContent"] else None,
                  "analysed":sum(bool(t["Analysed"]) for t in tracks) if "Analysed" in columns["djmdContent"] else None,
                  "cue_rows":len(cues) if "djmdCue" in tables else None,"full_manual":None,"mixed":None,"only_auto":None,"no_cues":None,"no_cues_no_plays":None}
        if {"ContentID","Comment"}<=columns.get("djmdCue",set()):
            for name in ("full_manual","mixed","only_auto","no_cues","no_cues_no_plays"):counters[name]=0
            if "DJPlayCount" not in columns["djmdContent"]:counters["no_cues_no_plays"]=None
            for track in tracks:
                saved=cue_groups[track["ID"]]
                automated=sum(is_auto(cue) for cue in saved)
                other=len(saved)-automated
                counters["full_manual"]+=other>0 and automated==0
                counters["mixed"]+=other>0 and automated>0
                counters["only_auto"]+=automated>0 and other==0
                counters["no_cues"]+=not saved
                if counters["no_cues_no_plays"] is not None:counters["no_cues_no_plays"]+=not saved and not track["DJPlayCount"]
        metadata_records={}
        for name,table,field in (("artists","djmdArtist","ArtistID"),("albums","djmdAlbum","AlbumID")):
            records=rows(table,["ID","Name"])
            used={t[field] for t in tracks if t[field]}
            counters[name]=len({str(r["Name"]).strip().casefold() for r in records if r["ID"] in used and r["Name"] and str(r["Name"]).strip()}) if {"ID","Name"}<=columns.get(table,set()) else None
            metadata_records[name+"_rows"]=len(records) if table in tables else None
        playlists=rows("djmdPlaylist",["ID","Attribute"])
        counters["playlists"]=sum((p["Attribute"] or 0)!=1 for p in playlists) if "Attribute" in columns.get("djmdPlaylist",set()) else None
        links={}
        for table in tables:
            if "ContentID" not in columns[table]:continue
            count=db.execute("SELECT count(*) FROM "+quoted(table)+" r LEFT JOIN djmdContent c ON c.ID=r.ContentID WHERE "+active(table,"r")+" AND r.ContentID IS NOT NULL AND (c.ID IS NULL OR NOT ("+active("djmdContent","c")+"))").fetchone()[0]
            if count:links[table]=count
        paths=Counter(str(t["FolderPath"] or "").replace("\\","/").casefold() for t in tracks if t["FolderPath"])
        owners={key for t in tracks if (key:=analysis_folder(t["AnalysisDataPath"]))}
        owners|={key for row in rows("contentFile",["Path"]) if (key:=analysis_folder(row["Path"]))}
        health={"broken_track_links":sum(links.values()),"broken_links_by_table":links,
                "duplicate_recorded_path_groups":sum(count>1 for count in paths.values()),
                "tracks_in_duplicate_paths":sum(count for count in paths.values() if count>1),
                "analysis_folders_found":len(asset_folders) if asset_folders is not None else None,"unlinked_analysis_folders":len(asset_folders-owners) if asset_folders is not None and "AnalysisDataPath" in columns["djmdContent"] else None,
                "analysis_folders_not_found_here":len(owners-asset_folders) if asset_folders is not None and "AnalysisDataPath" in columns["djmdContent"] else None,"audio_availability":None}
        result.update(counters=counters,health=health,metadata_records=metadata_records)
        result["track_paths"]=[{"id":t["ID"],"current_path":t["FolderPath"],"original_path":t["OrgFolderPath"],"size":t["FileSize"]} for t in tracks]
        result["health"]["different_original_paths"]=sum(bool(t["OrgFolderPath"] and str(t["OrgFolderPath"]).replace("\\","/").casefold()!=str(t["FolderPath"] or "").replace("\\","/").casefold()) for t in tracks)
        result["cloud_related_columns_present"]=sorted(columns["djmdContent"] & {"CloudID","ServiceID","DeviceID","OrgFolderPath","FileID","MasterDBID"})
        if "DeviceID" in columns["djmdContent"]:
            # Cloud Library Sync shares entries between computers; DeviceID names the owner (#254).
            device_names={str(d["ID"]):d["Name"] for d in rows("djmdDevice",["ID","Name"])} if {"ID","Name"}<=columns.get("djmdDevice",set()) else {}
            devices=defaultdict(lambda:[0,0])
            for t in tracks:
                entry=devices["" if t["DeviceID"] is None else str(t["DeviceID"])];entry[0]+=1;entry[1]+=t["ServiceID"] not in (0,None)
            service="ServiceID" in columns["djmdContent"]
            result["owning_devices"]=sorted(({"device_id":key or None,"name":device_names.get(key),"tracks":count,"service_tracks":service_count if service else None}
                                             for key,(count,service_count) in devices.items()),key=lambda d:(-d["tracks"],d["device_id"] or ""))
            if len(devices)>1:result["notes"].append("Tracks belong to more than one device (djmdContent.DeviceID). Entries owned by another database or device keep its paths and can look missing here; rekordbox's own XML export only contains the tracks owned by the database it runs on. A cloned computer shares the database and device identity of its source.")
        if {"FileType","Length"}<=columns["djmdContent"]:
            unread=rekordbox_unreadable.summary(tracks)
            if unread["count"]:
                # Never read by rekordbox (#283): empty, cut short or not audio. The player names this cause too.
                result["rekordbox_unreadable"]=unread
                result["notes"].append(str(unread["count"])+" entr"+("y" if unread["count"]==1 else "ies")+" that rekordbox could not read (no file type and no length): the file may be empty, cut short by a failed conversion, or not audio. Check or replace the file, or remove the entry in rekordbox.")
        twins=cloud_twins.summary(tracks)
        if twins["pairs"]:
            # Two entries for one file (#263): the deck opens the local one here; XML import or removal by path reaches the older.
            result["cloud_twins"]=twins
            result["notes"].append(str(twins["pairs"])+" cloud twin(s): a cloud entry was uploaded from a file that a local entry still uses ("
                                   +str(twins["cloud_older"])+" with the cloud entry older). On this computer the deck opens the local entry; an XML import or a removal by path reaches the older one. Retire twins by selecting them, not by XML path.")
        sync=cloud_sync_state(db,columns)
        if sync is not None:
            # Read by an allow-list: the agentRegistry credential row is never selected (#269).
            result["cloud_sync"]=sync
            if sync["pending_rows"]:
                result["notes"].append(str(sync["pending_rows"])+" changed rows have not reached Cloud Library Sync yet (usn above agentRegistry lastUpdateCount). Let sync finish before changing this library on another computer.")
        if any(value is None for value in counters.values()):result["notes"].append("Some optional tables or columns are absent. Their statistics are shown as unavailable rather than zero.")
        result["notes"].extend(["Cue origin is inferred from CUE(Auto) and 1.1Bars labels; labels can be edited.",
            "Cue counters use active djmdCue rows. Mirrored cue JSON is not counted a second time.",
            "Album and artist counters count distinct names referenced by active tracks, not unused metadata rows.",
            "Repeated recorded paths are review candidates, not proof that files are identical.",
            "Analysis-folder absence is scoped to the selected folder; the analysis data may be stored elsewhere.",
            "Music-file existence and cloud download state are not established by database records."])
        if result["integrity_ok"]:
            result["metadata_snapshot"] = capture_database(db, columns)
        return result


def record_history(db,root,scratch,store_path,output,result):
    """Write history.json from the private copy (Library history); a failure never fails the capture."""
    import shutil
    try:
        import library_history
        from workbench_store import Store
        try:
            history=library_history.extract(db,root,scratch,Store(store_path),result['created'])
        finally:
            shutil.rmtree(scratch,ignore_errors=True)
        (output/'history.json').write_text(json.dumps(history,ensure_ascii=False,separators=(',',':')),encoding='utf-8')
        result['history_available']=True
    except Exception as error:
        result['messages'].append({'level':'warning','text':'Library history could not be read from this capture ('+type(error).__name__+').'})


def analyze_folder(source,output,progress,version_hint="",snapshot_root=None,recursive_inventory=False,history_store_path=None):
    root=Path(str(source).strip().strip('"')).expanduser()
    selected_database=None
    if root.is_absolute() and root.is_file() and root.suffix.lower()=='.xml':
        from xml_analysis import analyze_xml
        return analyze_xml(root.resolve(),output,progress)
    if root.is_absolute() and root.is_file() and root.name.casefold() in ('master.db','datafile.edb','extdata.edb'):
        if root.is_symlink():raise ValueError('Select the real database file rather than a link')
        selected_database=root.name;root=root.parent
    if not root.is_absolute() or not root.is_dir():raise ValueError("Choose the full path of a rekordbox data folder or collection XML export")
    if root.is_symlink() or root.is_junction():raise ValueError('Choose the real database folder rather than a link or junction')
    root=root.resolve()
    output=Path(output).resolve()
    if output.is_relative_to(root):raise ValueError("Choose the rekordbox data folder, not a parent of this application's workspace")
    if version_hint and not re.fullmatch(r"\d{1,2}(?:\.\d+){0,3}",version_hint):raise ValueError("Enter a version such as 7.2.19, or leave it blank")
    names=database_names(root);masters=[n for n in names if n.casefold()=='master.db']
    if selected_database and selected_database.casefold()=='master.db':masters=[selected_database]
    if len(masters)>1:raise ValueError('Several differently cased master.db files exist here. Select the intended database file explicitly.')
    database_name=masters[0] if masters else 'master.db'
    modern=bool(masters) and not (selected_database and selected_database.casefold().endswith('.edb'))
    legacy=[path for path in root.iterdir() if path.suffix.lower()==".edb" and path.is_file()]
    device=any((root/name).is_file() for name in ("export.pdb","exportLibrary.db","PIONEER/rekordbox/export.pdb","PIONEER/rekordbox/exportLibrary.db"))
    if not modern and not legacy and not device:raise ValueError("No master.db, legacy .edb or device export database was found. Select the folder containing the database.")
    output.mkdir(parents=True,exist_ok=True)
    private=Path(snapshot_root or output)/'snapshot'
    result={"id":output.name,"created":datetime.now(timezone.utc).isoformat(),"source":str(root),"version_hint":version_hint or None,
            "mode":"Read-only source-folder analysis","source_writes":False,"compatibility_matrix":COMPATIBILITY,
            "format":"Modern desktop master.db" if modern else "Legacy .edb candidate" if legacy else "USB / device export",
            "source_files":[],"database":None,"messages":[],"directory":str(output),"history_available":False}
    stamps=None
    if modern:
        result["source_files"],stamps=snapshot_database(root,private,progress,database_name)
        if stamps.get("master.db-wal") or stamps.get("master.db-journal"):
            result["messages"].append({"level":"info","text":"Database journal files were captured with the private copy. Close rekordbox and pause sync before capture for a stable snapshot."})
        if legacy:result["messages"].append({"level":"info","text":"Legacy .edb files are also present. This report inspects master.db; older files were not converted or merged."})
    analysis_folder_bytes = {} if recursive_inventory else None
    inventory,assets=footprint(root,progress,recursive=recursive_inventory,analysis_folder_bytes=analysis_folder_bytes)
    result["footprint"]=inventory
    if not recursive_inventory:
        result['messages'].append({'level':'info','text':'File footprint covers top-level files only. Subfolders and audio locations were not scanned. Analysis-folder availability is unknown; enable the optional recursive inventory to check the selected folder.'})
    elif not inventory['complete']:
        result['messages'].append({'level':'warning','text':'The optional folder inventory is partial: a limit, linked/online-only entry or unreadable location prevented a complete walk. Analysis-folder availability remains unknown.'})
    if modern:
        progress(60,"Checking database integrity and library relationships on the private copy")
        try:
            result["database"]=inspect_database(private/"master.db",assets)
            db=result["database"]
            metadata=db.pop("metadata_snapshot",None)
            result["metadata_available"]=metadata is not None
            if metadata is not None:
                (output/"metadata.json").write_text(
                    json.dumps(dict(metadata,version=version_hint or None),ensure_ascii=False,separators=(",",":")),encoding="utf-8")
                from research_capture import open_capture,capture_private_database
                with closing(open_capture(private/'master.db')) as captured:
                    comparison=capture_private_database(captured,'capture:'+output.name,base_snapshot=metadata,
                                                        analysis_folder_bytes=analysis_folder_bytes if assets is not None else None)
                    if history_store_path is not None:
                        record_history(captured,root,Path(snapshot_root or output)/'history-scratch',history_store_path,output,result)
                comparison.update(captured=result['created'],source_kind='Saved source-folder capture',source_captured=result['created'])
                (output/'comparison.json').write_text(json.dumps(comparison,ensure_ascii=False,separators=(',',':')),encoding='utf-8')
            paths=db.pop("track_paths",[])
            result["track_paths_available"]=bool(paths)
            if paths:(output/"track-paths.json").write_text(json.dumps(paths,ensure_ascii=False),encoding="utf-8")
            result["read_status"]="checked" if db["integrity_ok"] and not db["missing_core_columns"] else "needs_review"
            if not db["integrity_ok"]:result["messages"].append({"level":"warning","text":"The private database copy failed its integrity check. Review the report before attempting any conversion or restore."})
            if db["missing_core_columns"]:result["messages"].append({"level":"warning","text":"The schema differs from the recognized desktop format. Detailed library counters are unavailable."})
        except Exception as error:
            result["read_status"]="unsupported";result["read_error"]=type(error).__name__
            if isinstance(error,ImportError) and error.name:result["read_error_module"]=error.name
            result["messages"].append({"level":"warning","text":"The private database copy could not be read with the available database reader: "+str(error)})
        if version_hint.startswith("6"):
            result["messages"].append({"level":"info","text":"Version 6 was supplied by the user. This tool has not yet been validated against a genuine v6 library sample."})
        elif version_hint.startswith("5"):
            result["messages"].append({"level":"warning","text":"The supplied v5 version conflicts with the modern master.db format. Check which library folder is selected."})
        else:
            result["messages"].append({"level":"info","text":"master.db identifies the v6/v7 format family, not the exact application version. A fully recorded native restore checklist remains outstanding; see Compatibility for qualified user-reported results."})
        if source_stamps(root,database_name)!=stamps:
            raise ValueError("The source database changed while the report was running. Close rekordbox, pause sync and capture again.")
        result["source_unchanged"]=True
    else:
        result["read_status"]="inventory_only"
        result["messages"].append({"level":"warning","text":"Legacy/device database records are not decoded in this version. This report provides format detection and file footprint only; no conversion was performed."})
    if legacy:
        result['legacy_inspection']={'files':[{'name':p.name,**(file_stamp(p) or {})} for p in sorted(legacy) if not p.is_symlink()],
                                    'primary_present':any(p.name.casefold()=='datafile.edb' for p in legacy),
                                    'records_decoded':False,'track_count':None}
        if not modern:
            if not result['legacy_inspection']['primary_present']:
                result['messages'].append({'level':'warning','text':'No datafile.edb was found. ExtData.edb alone is not a complete legacy collection.'})
            result['messages'].append({'level':'info','text':'For v5 track and playlist inspection, export the collection as XML in rekordbox and select that XML in Source analyzer. To convert a native v5 library, use File > Library > Import your library from ver.5 (or earlier) in rekordbox 6 or 7. Converted and v5 libraries do not stay synchronized.'})
    if inventory["unreadable_entries"]:result["messages"].append({"level":"warning","text":"Some source-folder entries could not be inspected. Footprint counts are partial."})
    save_json(output/"report.json",result)
    progress(100,"Read-only report saved")
    return result

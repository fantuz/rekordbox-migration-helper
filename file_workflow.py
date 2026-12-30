"""Local input references and publication of validated XML/ZIP export sets."""
from copy import deepcopy
from datetime import datetime, timezone
from hashlib import sha256
import json
from user_message import UserMessage, UserText
from pathlib import Path
from metadata_overrides import change_summary
import shutil
import zipfile


def archive_index_digest(archive):
    """Match the stored JSON index without building a second copy of a large directory."""
    digest = sha256(b'[')
    for index, member in enumerate(archive.infolist()):
        if index:
            digest.update(b', ')
        row = (member.filename, member.file_size, member.CRC)
        digest.update(json.dumps(row, ensure_ascii=False).encode())
    digest.update(b']')
    return digest.hexdigest()


def pair_signature(backup,xml,xml_sha256=None,master=None):
    """Identity for reattaching originals after disposable uploads are removed."""
    def digest(stream):
        value=sha256()
        while chunk:=stream.read(2*1024**2):value.update(chunk)
        return value.hexdigest()
    if not xml_sha256:
        with Path(xml).open('rb') as stream:xml_sha256=digest(stream)
    with zipfile.ZipFile(backup) as archive:
        index=archive_index_digest(archive)
        if master:
            with Path(master).open('rb') as stream:native=digest(stream)
        else:
            with archive.open('master.db') as stream:native=digest(stream)
    return {'xml_sha256':xml_sha256,'master_sha256':native,'archive_index_sha256':index}


def select_inputs(values):
    paths={}
    for kind in ("zip","xml"):
        value=str(values.get(kind,"")).strip().strip('"')
        try:
            if '\x00' in value:raise UnicodeError()
            value.encode('utf-8')
        except UnicodeError:raise ValueError('File paths must contain valid Unicode without null characters') from None
        path=Path(value).expanduser()
        if not value or not path.is_absolute() or path.suffix.lower()!="."+kind:
            raise ValueError("Choose a full path to a ."+kind+" file on this computer")
        try:
            path=path.resolve(strict=True)
            if not path.is_file() or path.stat().st_size==0:raise OSError()
        except OSError:
            raise ValueError("The selected "+kind.upper()+" file is missing, empty or unreadable") from None
        paths[kind]=path
    return paths


MISSING_INPUT="The source {kind} file has moved or is unavailable. Restore its recorded location."


def fingerprint_inputs(metadata, *, content=False, progress=None):
    result={}
    for kind in ("zip","xml"):
        path=Path(metadata[kind+"_path"])
        try:
            stat=path.stat()
            if not path.is_file():raise OSError()
        except OSError:
            raise UserMessage(MISSING_INPUT,kind=kind.upper()) from None
        result[kind]={"path":str(path.resolve()),"bytes":stat.st_size,"mtime_ns":stat.st_mtime_ns}
        if content:
            value=sha256()
            with path.open('rb') as stream:
                while chunk:=stream.read(2*1024**2):
                    value.update(chunk)
                    if progress:progress(5,UserText('Verifying original {kind} content',kind=kind.upper()))
            after=path.stat()
            if (after.st_size,after.st_mtime_ns,after.st_ino,after.st_dev)!=(stat.st_size,stat.st_mtime_ns,stat.st_ino,stat.st_dev):
                raise ValueError('An input file changed during content verification. Import the pair again.')
            result[kind]['sha256']=value.hexdigest()
    return result


def check_inputs(metadata, *, content=False, progress=None):
    actual=fingerprint_inputs(metadata,content=content,progress=progress)
    expected=metadata.get("input_fingerprints")
    if expected and any(actual[k].get(f)!=v for k,fields in expected.items() for f,v in fields.items()
                        if f!='sha256' or content):
        raise ValueError("An input file has changed since this workspace was analyzed. Import the pair as a new workspace.")
    if content:
        # Older saved workspaces have an XML digest and a native pair identity.
        # Verify those before upgrading them to full-file SHA-256 fingerprints.
        xml_hash=metadata.get('xml_sha256') or (metadata.get('pair_signature') or {}).get('xml_sha256')
        if xml_hash and xml_hash!=actual['xml']['sha256']:
            raise ValueError('The original XML content changed. Import the pair as a new workspace.')
        if expected and not all(fields.get('sha256') for fields in expected.values()) and metadata.get('pair_signature'):
            if pair_signature(metadata['zip_path'],metadata['xml_path'])!=metadata['pair_signature']:
                raise ValueError('The original backup content changed. Import the pair as a new workspace.')
    elif expected:
        for kind in actual:
            if expected.get(kind,{}).get('sha256'):actual[kind]['sha256']=expected[kind]['sha256']
    return actual


NO_CONTENTS=("This backup ZIP has no contents.xml, so a native backup cannot be made from it. "
             "Create a fresh Backup Library ZIP in rekordbox. The XML export is still available.")


def require_contents(metadata):
    """Let the export request refuse a native export before a job starts when the backup has no contents.xml.

    rekordbox writes that manifest into every Backup Library ZIP. A repacked
    or partly extracted archive can lack it, and the writer would otherwise
    stop part-way with the archive library's own wording.

    A recorded "present" is trusted. A recorded "missing" is checked again in
    the archive while it is still there: 1.3.19 to 1.3.22 recorded every backup
    with cues as missing the manifest (#204). Returns True when that check
    found it, so the caller can correct and save the record once
    ``check_inputs`` has confirmed that the archive is the analysed one.
    """
    parts=metadata.get('backup_parts')
    recorded=parts['contents_xml'] if isinstance(parts,dict) and isinstance(parts.get('contents_xml'),bool) else None
    if recorded:return False
    try:
        with zipfile.ZipFile(metadata['zip_path']) as archive:present='contents.xml' in archive.namelist()
    except (KeyError,OSError,zipfile.BadZipFile) as error:
        # An import made before the parts were recorded has no other answer.
        if recorded is None:raise
        # A backup that is gone is reported as such, not as one to create again.
        if isinstance(error,OSError):raise UserMessage(MISSING_INPUT,kind='ZIP') from None
        present=False
    if not present:raise ValueError(NO_CONTENTS)
    return recorded is False


def prepare_export(catalog,decisions,relocations,snapshot,root,export_id,kind,progress,
                   xml_writer=None,native_writer=None,temporary_root=None):
    """Expose a completed set only after every requested writer has validated it."""
    if kind not in ("xml","zip","pair"):raise ValueError("Unknown export format")
    if xml_writer is None:
        from engine import export_xml
        xml_writer=export_xml
    if native_writer is None:
        from native_export import export_native
        native_writer=export_native
    decisions,relocations,snapshot=deepcopy((decisions,relocations,snapshot))
    from export_references import validate_relocations,target_info
    validate_relocations(catalog,relocations)
    reference_target=target_info(catalog,catalog.metadata.get('export_target','auto'))
    expected=check_inputs(catalog.metadata,content=True,progress=progress)
    metadata={**catalog.metadata,"input_fingerprints":expected}
    root=Path(root)
    root.mkdir(parents=True,exist_ok=True)
    pending=Path(temporary_root or root)/(".pending-"+export_id)
    final=root/export_id
    pending.mkdir(parents=True)
    requested=("xml","zip") if kind=="pair" else (kind,)
    validations={}
    try:
        from export_verification import freeze
        expectations=freeze(catalog,decisions,relocations,kind,pending)
        for index,format_name in enumerate(requested):
            check_inputs(metadata)
            destination=pending/("edited-collection.xml" if format_name=="xml" else "edited-library.zip")
            def update(amount,message,index=index,format_name=format_name):
                progress((index*100+min(99,max(0,amount)))/len(requested),
                         UserText.prefixed(format_name.upper()+" · ",message))
            writer=xml_writer if format_name=="xml" else native_writer
            validations[format_name]=writer(catalog,deepcopy(decisions),dict(relocations),destination,update)
            if not destination.is_file() or not destination.stat().st_size:
                raise UserMessage("{format} export did not produce a file",format=format_name.upper())
            validations[format_name]['independent_verification']=expectations.check(format_name,destination,update)
            check_inputs(metadata)
        if kind=="pair" and validations["xml"]["merges"]!=validations["zip"]["merges"]:
            raise ValueError("The XML and ZIP writers reported different merge plans")
        check_inputs(metadata,content=True,progress=lambda _,message:progress(99,message))
        for name in ("export-master.db","native-master.db"):
            (pending/name).unlink(missing_ok=True)
        created=datetime.now(timezone.utc).isoformat()
        applied_by_format={name:{key:checked[key] for key in ('metadata_fields','metadata_changes_by_field','metadata_tracks_outside_xml') if key in checked}
                           for name,checked in validations.items()}
        recap={**change_summary(catalog.metadata.get('field_overrides',{}),snapshot.get('metadata_override_evidence')),
               'count_scope':'staged',
               'scope_note':'Staged working edits frozen for this export. See applied_by_format for fields applied after merging and XML scope limits.',
               'applied_by_format':applied_by_format}
        review={"export_reference":reference_target,"metadata_change_recap":recap,"session":snapshot,"decisions":decisions,"reference_edits":relocations,"inputs":expected,
                "metadata_overrides":deepcopy(catalog.metadata.get('field_overrides',{}))}
        digest=sha256(json.dumps(review,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
        report={**review,"review_sha256":digest,"export_id":export_id,"created":created,"format":kind,"validation":validations}
        (pending/"report.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
        files=[]
        for name in (*requested,"report"):
            filename={"xml":"edited-collection.xml","zip":"edited-library.zip","report":"report.json"}[name]
            files.append({"kind":name,"name":filename,"bytes":(pending/filename).stat().st_size,
                          "download":"/api/download/"+export_id+"/"+name})
        record={"export_reference":reference_target,"id":export_id,"status":"complete","format":kind,"created":created,"session_id":snapshot["id"],
                "session_name":snapshot.get("name",snapshot["id"]),"directory":str(final.resolve()),
                "review_sha256":digest,"merges":next(iter(validations.values()))["merges"],
                "metadata_fields":recap["fields"],"metadata_tracks":recap["tracks"],"metadata_changes_by_field":recap["by_field"],
                "metadata_count_scope":"staged","applied_by_format":applied_by_format,"files":files}
        (pending/"export.json").write_text(json.dumps(record,ensure_ascii=False,indent=2),encoding="utf-8")
        pending.rename(final)
    except Exception:
        shutil.rmtree(pending,ignore_errors=True)
        raise
    return {**record,"validation":validations if kind=="pair" else validations[kind],
            "download":files[0]["download"],"report":"/api/download/"+export_id+"/report"}


def list_exports(root):
    records=[]
    root=Path(root)
    if not root.is_dir():return records
    for manifest in root.glob("*/export.json"):
        try:
            record=json.loads(manifest.read_text(encoding="utf-8"))
            if record.get("status")=="complete" and all((manifest.parent/f["name"]).is_file() for f in record["files"]):
                # The folder moves with the data folder; the recorded one may be an earlier location.
                records.append({**record,"directory":str(manifest.parent.resolve())})
        except (OSError,ValueError,KeyError):
            continue
    return sorted(records,key=lambda r:r["created"],reverse=True)[:20]

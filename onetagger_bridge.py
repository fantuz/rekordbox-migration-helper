"""Explicit local playlist handoff, tag read-back and reviewed sidecar edits."""
from hashlib import sha256
from datetime import date
import json
import os
from pathlib import Path
import re
import shutil
import stat
from threading import Lock
from urllib.parse import quote
from uuid import uuid4
from user_message import UserText

from flask import jsonify,request,send_file
from werkzeug.exceptions import Conflict,NotFound

from audio_paths import mappings_for,signature
from file_health import local_request
from media import cloud_placeholder
from metadata_concurrency import require_revision,revision
from metadata_overrides import comparable,validate
import onetagger_cli
import onetagger_picker
from onetagger_catalog_ids import catalog_ids_for_tracks
from track_identity import beatport_id_query,library_id_query
from onetagger_results import IDENTITY,MAX_BYTES,decode_report,validate_report,selection_download,FIELDS as V1_FIELDS,EXTENDED_FIELDS
from track_playback import available_audio
from stored_json import unpack
from workbench_store import Store,encoded,now

FIELDS=EXTENDED_FIELDS
LIMIT=500
CLI_PATH_KEY='onetagger_cli_path'
TAGGABLE={'.mp3','.flac','.aif','.aiff','.m4a','.wav','.ogg','.opus'}
SCALAR_LIST_FORMATS={'.mp3','.aif','.aiff','.m4a','.wav'}


def file_state(value):
    return [value.st_dev,value.st_ino,value.st_size,value.st_mtime_ns,value.st_ctime_ns]


def stamp(path):
    return file_state(path.stat())


def opened_matches(details,expected):
    state=file_state(details)
    # Windows descriptor timestamps can round differently from path stat.
    return state[:3]==expected[:3] if os.name=='nt' else state==expected


def read_tags(path):
    from tinytag import TinyTag,TinyTagException
    before=stamp(path)
    try:tag=TinyTag.get(path,duration=False,image=False)
    except TinyTagException as error:raise ValueError('Could not read file tags: '+str(error)) from error
    values={};warnings=[]
    extension=path.suffix.lower()
    lists=tag.as_dict() if extension in SCALAR_LIST_FORMATS else {}
    for field in FIELDS:
        raw=getattr(tag,field,None)
        if field=='label':
            label_values=tag.other.get('label' if extension=='.m4a' else 'publisher',[])
            raw=(', '.join(label_values) if extension in SCALAR_LIST_FORMATS else label_values[0]) if label_values else None
        elif field!='year' and isinstance(lists.get(field),list):
            raw=', '.join(lists[field])
        # Absent tags do not silently erase captured library metadata.
        if raw in (None,''):continue
        # OneTagger's report reads the year component of stored release dates.
        try:
            if field=='year' and isinstance(raw,str):
                match=re.fullmatch(r'([0-9]{4})(?:([-/])([0-9]{2})(?:\2([0-9]{2})(?:[T ].*)?)?)?',raw.strip())
                if match:
                    year,_,month,day=match.groups()
                    raw=date(int(year),int(month or 1),int(day or 1)).year
            values[field]=validate(field,raw)
        except ValueError as error:warnings.append({'field':field,'reason':str(error)})
    if stamp(path)!=before:raise Conflict('An audio file changed while its tags were being read. Rescan it.')
    return values,before,warnings


class ReadBatch:
    """Reuse read-back only within one operation; validate every reuse by stat."""
    def __init__(self):self.files={}
    def read(self,path):
        cached=self.files.get(path)
        if cached is not None:
            if stamp(path)!=cached[1]:raise Conflict('An audio file changed while its tags were being read. Rescan it.')
            return cached
        result=read_tags(path);self.files[path]=result
        return result


def verified_tags(path,reads,fields,evidence):
    tags,file_stamp,warnings=reads.read(path)
    tags={field:value for field,value in tags.items() if field in fields}
    if evidence:
        expected,state=evidence['after'],evidence['file_state']
        if expected is None or state is None or evidence['after_error']:
            raise ValueError('OneTagger could not verify the final tags; rescan the file before reviewing changes')
        if (state['size'],state['modified_ns'])!=(file_stamp[2],str(file_stamp[3])):
            raise Conflict('Audio file changed after the OneTagger report. Rescan or create a new report.')
        expected={field:validate(field,value) for field,value in expected.items() if value not in (None,'')}
        if any(comparable(field,expected.get(field))!=comparable(field,tags.get(field)) for field in fields):
            raise Conflict('Audio tags differ from the report. Rescan and review the current file.')
    return tags,file_stamp,warnings


def changes_for(track,tags,edit_state):
    overrides=edit_state['overrides'].get(track['id'],{})
    changes=[]
    for field,value in tags.items():
        saved=overrides.get(field)
        before=saved['value'] if saved else track.get(field)
        if comparable(field,before)!=comparable(field,value):
            changes.append({'field':field,'library_value':track.get(field),'working_value':before,'value':value,'replaces_staged_edit':saved is not None})
    return changes


def build_scan(generation,rows,edit_state,imported=None,**extra):
    scan={'generation':generation,'created':now(),'rows':rows,'edit_revision':edit_state['edit_revision'],**extra}
    if imported:scan['report']={key:value for key,value in imported.items() if key!='rows'}
    scan['summary']={'tracks':len(rows),'verified':sum(row['status']=='read' for row in rows),
                     'unreadable':sum(row['status']=='unreadable' for row in rows),
                     'not_written':sum(row['status']=='reported' for row in rows),
                     'changes':sum(len(row['changes']) for row in rows)}
    scan['review_revision']=sha256(encoded(scan).encode()).hexdigest()
    return scan


def open_checked(path,expected):
    if path.is_symlink() or path.is_junction():raise Conflict('An audio file changed during OneTagger enrichment. Try again.')
    flags=os.O_RDONLY|getattr(os,'O_BINARY',0)|getattr(os,'O_NOFOLLOW',0)|getattr(os,'O_NONBLOCK',0)
    stream=os.fdopen(os.open(path,flags),'rb')
    try:
        details=os.fstat(stream.fileno())
        if (not stat.S_ISREG(details.st_mode) or cloud_placeholder(details) or
                not opened_matches(details,expected) or stamp(path)!=expected):
            raise Conflict('An audio file changed during OneTagger enrichment. Try again.')
        return stream
    except BaseException:
        stream.close()
        raise


def copy_audio(path,target,expected,checkpoint):
    remaining=expected[2]
    with open_checked(path,expected) as source,target.open('xb') as output:
        while remaining:
            checkpoint()
            chunk=source.read(min(remaining,1024*1024))
            if not chunk:break
            output.write(chunk)
            remaining-=len(chunk)
        if remaining or not opened_matches(os.fstat(source.fileno()),expected) or stamp(path)!=expected:
            raise Conflict('An audio file changed during OneTagger enrichment. Try again.')


def playlist(manifest, *, legacy_percent=False):
    # Plain entries are literal paths in current OneTagger, not file URIs.
    paths=[row['local_path'] for row in manifest['tracks']]
    if any(not path or path.startswith('#') or any(ord(c)<32 for c in path) for path in paths):
        raise ValueError('A selected filename cannot be represented safely in an M3U playlist')
    if legacy_percent:
        # Historical OneTagger builds decoded every entry. This format is opt-in.
        paths=[quote(path,safe='/:\\') for path in paths]
    return '#EXTM3U\n'+'\n'.join(paths)+'\n'


def register(owner,unlocked):
    cli_gate=Lock()
    cli_latest=None
    def store():return Store(owner.DATA/'workbench-sidecar.sqlite3')
    def local():
        if not local_request():raise ValueError('The OneTagger bridge requires the local application')
    def body():
        local();value=request.get_json(silent=True)
        if not isinstance(value,dict):raise ValueError('Choose a OneTagger bridge action')
        return value
    def valid_manifest(manifest,identity):
        return (isinstance(manifest,dict) and manifest.get('id')==identity
                and isinstance(manifest.get('tracks'),list)
                and all(isinstance(manifest.get(key),str) for key in ('snapshot','scope_key','created')))

    def record(saved,identity):
        if not re.fullmatch('[0-9a-f]{32}',identity):raise ValueError('Choose an existing OneTagger selection')
        try:
            result=saved.setting('onetagger:'+identity)
        except (TypeError,ValueError):
            result=None
        if not valid_manifest(result,identity):raise NotFound('Choose an existing OneTagger selection')
        return result
    def context(saved,manifest):
        snapshot=saved.snapshot(manifest['snapshot'])
        if snapshot['scope_key']!=manifest['scope_key'] or sha256(encoded(snapshot).encode()).hexdigest()!=manifest['snapshot_digest']:
            raise Conflict('The source snapshot changed. Create a new OneTagger selection.')
        mappings=mappings_for(saved,snapshot)
        if signature(mappings)!=manifest['mapping_revision']:
            raise Conflict('Audio folders changed. Create a new OneTagger selection.')
        return snapshot,mappings,{t['id']:t for t in snapshot['tracks']}
    def path_for(track,row,mappings):
        path=available_audio(track,mappings)
        if path is None or str(path)!=row['local_path']:
            raise Conflict('The selected audio file moved or became unavailable. Create a new selection.')
        return path
    def summary(manifest):
        return {k:manifest[k] for k in ('id','snapshot','created')}|{'tracks':len(manifest['tracks']),'scanned':manifest.get('scan') is not None}
    def cli_options(saved):
        path=saved.setting(CLI_PATH_KEY)
        return {**onetagger_cli.cli_status(path,allowed_roots=onetagger_cli.cli_installation_roots(owner.DATA)),
                'path':path or '', 'can_browse':onetagger_picker.available()}

    @owner.app.post('/api/onetagger/cli',endpoint='onetagger_configure_cli')
    def configure_cli():
        value=body()
        if set(value)!={'path'} or not isinstance(value['path'],str) or len(value['path'])>4096:
            raise ValueError('Enter the absolute path to the OneTagger CLI')
        if not cli_gate.acquire(blocking=False):
            raise Conflict('Wait until the OneTagger operation finishes before changing the executable')
        try:
            saved=store();path=value['path'].strip()
            executable=onetagger_cli.resolve_browser_cli_path(path,onetagger_cli.cli_installation_roots(owner.DATA)) if path else None
            saved.set_setting(CLI_PATH_KEY,str(executable) if executable else None)
            return jsonify(**cli_options(saved))
        finally:cli_gate.release()


    @owner.app.post('/api/onetagger/cli/browse',endpoint='onetagger_browse_cli')
    def browse_cli():
        if body():
            raise ValueError('Open the local OneTagger executable picker without a path')
        if not onetagger_picker.available():
            raise ValueError('No file dialog is available on this desktop. Enter the CLI path manually.')
        if not cli_gate.acquire(blocking=False):
            raise Conflict('Wait until the current OneTagger operation finishes')
        try:
            try:
                selection=onetagger_picker.choose_executable()
            except OSError:
                raise ValueError('Could not open the file dialog. Enter the CLI path manually.') from None
            if selection is None:
                return jsonify(path=None)
            executable=onetagger_cli.resolve_browser_cli_path(selection,onetagger_cli.cli_installation_roots(owner.DATA))
            return jsonify(path=str(executable))
        finally:
            cli_gate.release()

    @owner.app.post('/api/onetagger/catalog-lookup',endpoint='onetagger_catalog_lookup')
    def catalog_lookup():
        value=body()
        if set(value)!={'snapshot','track_id','catalog_track_id'}:
            raise ValueError('Choose a library track and a Beatport track ID')
        saved=store();snapshot=saved.snapshot(value['snapshot'])
        if not any(t['id']==value['track_id'] for t in snapshot['tracks']):
            raise ValueError('Choose a track in this snapshot')
        if not cli_gate.acquire(blocking=False):
            raise Conflict('Wait until the current OneTagger operation finishes')
        try:
            candidate=onetagger_cli.run_catalog_lookup(value['catalog_track_id'],cli_path=saved.setting(CLI_PATH_KEY),
                                                       allowed_roots=onetagger_cli.cli_installation_roots(owner.DATA))
            return jsonify(candidate=candidate)
        finally:
            cli_gate.release()

    @owner.app.get('/api/onetagger',endpoint='onetagger_selections')
    def selections():
        local();saved=store()
        requested=request.args.get('snapshot','')
        requested_scope=request.args.get('scope','')
        if (len(requested)>64 or len(requested_scope)>200
                or any(ord(char)<32 for char in requested+requested_scope)):
            raise ValueError('Choose a valid library snapshot or collection scope')
        query=request.args.get('q','').strip().casefold()
        try:offset=int(request.args.get('offset',0))
        except (TypeError,ValueError):raise ValueError('Choose a valid selection page') from None
        if not 0<=offset<=250000 or len(query)>200:raise ValueError('Choose a valid selection page and search')

        choices=saved.snapshots();identity='';tracks=[];total=0;jobs=[]
        # The dropdown is limited to recent snapshots. Choose from the full
        # index without reading other snapshots' large metadata payloads.
        columns='SELECT id,label,created,source_kind,scope_key,digest,payload FROM snapshots'
        with saved.connection() as db:
            row=db.execute(columns+' WHERE id=?',(requested,)).fetchone() if requested else None
            if row is None and requested_scope:
                row=db.execute(columns+''' WHERE id=(
                    SELECT id FROM snapshots WHERE scope_key=? ORDER BY created DESC,id DESC LIMIT 1
                    )''',(requested_scope,)).fetchone()
        if row is not None:
            choice=dict(row)
            snapshot=json.loads(unpack(choice.pop('payload')))
            identity=choice['id']
            if identity!=requested:offset=0
            if not any(item['id']==identity for item in choices):choices.append(choice)
            library_id=library_id_query(query);beatport_id=beatport_id_query(query)
            scope=snapshot['scope_key']
            if library_id is not None:
                matching=[t for t in snapshot['tracks'] if t['id'].casefold()==library_id]
            elif beatport_id is not None:
                ids=catalog_ids_for_tracks(saved,scope)
                matching=[t for t in snapshot['tracks'] if ids.get(t['id'],{}).get('beatport',{}).get('track_id')==beatport_id]
            else:
                matching=[t for t in snapshot['tracks'] if not query or query in ' '.join(str(t.get(k) or '') for k in ('id','title','artist')).casefold()]
            page=matching[offset:offset+50]
            ids=catalog_ids_for_tracks(saved,scope,[row['id'] for row in page])
            total=len(matching)
            tracks=[{k:t.get(k) for k in ('id','title','artist')}|{'catalog_ids':ids.get(t['id'],{})} for t in page]
            with saved.connection() as db:
                for row in db.execute("SELECT name,value FROM settings WHERE name LIKE 'onetagger:%'"):
                    try:
                        manifest=json.loads(row['value'])
                    except (TypeError,ValueError):
                        continue
                    if valid_manifest(manifest,row['name'].split(':',1)[1]) and manifest['snapshot']==identity:
                        jobs.append(summary(manifest))
        return jsonify(snapshots=choices,snapshot=identity,tracks=tracks,total=total,selections=sorted(jobs,key=lambda r:r['created'],reverse=True)[:20],limit=LIMIT,cli=cli_options(saved))

    @owner.app.post('/api/onetagger/export',endpoint='onetagger_handoff')
    def handoff():
        b=body();saved=store();snapshot=saved.snapshot(b.get('snapshot',''));ids=b.get('track_ids')
        if not isinstance(ids,list) or not 1<=len(ids)<=LIMIT or any(not isinstance(i,str) for i in ids) or len(set(ids))!=len(ids):
            raise ValueError('Select between 1 and 500 distinct tracks')
        tracks={t['id']:t for t in snapshot['tracks']}
        if any(i not in tracks for i in ids):raise ValueError('Select tracks from this snapshot')
        mappings=mappings_for(saved,snapshot);selected=[]
        for identity in ids:
            track=tracks[identity];path=available_audio(track,mappings)
            if path is None:raise ValueError('Some selected audio is unavailable. Check Audio folders and select accessible tracks.')
            if path.suffix.lower() not in TAGGABLE:raise ValueError('A selected audio format is not supported by this OneTagger tag-readback bridge')
            if any(ord(c)<32 for c in str(path)):raise ValueError('A selected filename cannot be represented safely in an M3U playlist')
            selected.append({'track_id':identity,'local_path':str(path),
                             'recorded_references':{k:track.get(k) for k in ('current_path','xml_location','original_path')},
                             'library_tags':{k:track.get(k) for k in FIELDS}})
        manifest={'schema':1,'results_version':2,'id':uuid4().hex,'created':now(),'snapshot':snapshot['id'],
                  'snapshot_digest':sha256(encoded(snapshot).encode()).hexdigest(),'scope_key':snapshot['scope_key'],
                  'mapping_revision':signature(mappings),'tracks':selected,'scan':None,'scan_generation':None,
                  'audio_files_modified':False,'note':'Local paths are access aliases. Recorded references and track IDs are preserved. OneTagger edits the selected audio files separately.'}
        if signature(mappings_for(saved,snapshot))!=manifest['mapping_revision']:raise Conflict('Audio folders changed. Create the selection again.')
        selection_download(manifest,minimal=True)  # Refuse an unusable selection before saving or offering it.
        saved.set_setting('onetagger:'+manifest['id'],manifest)
        return jsonify(**summary(manifest),playlist='/api/onetagger/'+manifest['id']+'/playlist',manifest='/api/onetagger/'+manifest['id']+'/manifest')

    @owner.app.get('/api/onetagger/<identity>/<kind>',endpoint='onetagger_download')
    def download(identity,kind):
        local();manifest=record(store(),identity)
        if kind=='playlist':
            format=request.args.get('format','literal')
            if format not in ('literal','legacy-percent'):
                raise ValueError('Unknown OneTagger playlist format')
            legacy=format=='legacy-percent'
            content=playlist(manifest,legacy_percent=legacy);mime='audio/x-mpegurl'
            filename='onetagger-selection-legacy-percent.m3u' if legacy else 'onetagger-selection.m3u'
        elif kind=='manifest':
            content=selection_download(manifest)
            mime='application/json';filename='onetagger-selection.json'
        elif kind=='review':
            scan=manifest.get('scan')
            with owner.lock:
                if scan and scan.get('mode')=='cli':
                    retained=(cli_latest is not None and cli_latest[0]==scan['generation']==manifest['scan_generation']
                              and cli_latest[1].is_dir())
                    rows=[]
                    for number,row in enumerate(scan['rows']):
                        public={k:v for k,v in row.items() if k not in ('copy_file','copy_stamp')}
                        if retained and row.get('copy_file'):
                            public['download']=f"/api/onetagger/{identity}/copy/{scan['generation']}/{number}"
                        rows.append(public)
                    scan={**scan,'rows':rows}
            result=jsonify(id=identity,snapshot=manifest['snapshot'],scan=scan,writeback=manifest.get('writeback'),
                           edit_revision=store().edit_state(manifest['scope_key'])['edit_revision'])
            if request.args.get('download')=='1':result.headers['Content-Disposition']='attachment; filename="onetagger-review.json"'
            return result
        else:raise ValueError('Choose the playlist, manifest or scanned review')
        return owner.app.response_class(content,mimetype=mime,headers={'Content-Disposition':'attachment; filename="'+filename+'"'})

    def scan_selection(identity,imported=None):
        saved=store();manifest=record(saved,identity);snapshot,mappings,tracks=context(saved,manifest)
        generation=uuid4().hex
        with owner.lock:
            manifest=record(saved,identity);manifest['scan_generation']=generation
            saved.set_setting('onetagger:'+identity,manifest)
        edit_state=saved.edit_state(snapshot['scope_key'])
        def work(progress):
            output=[];reads=ReadBatch()
            fields=V1_FIELDS if imported and imported['version']==1 else FIELDS
            for n,row in enumerate(manifest['tracks']):
                progress(95*n/len(manifest['tracks']),UserText('Reading OneTagger tags: {done} / {total}',done=n+1,total=len(manifest['tracks'])))
                track=tracks[row['track_id']]
                evidence=imported['rows'][track['id']] if imported else None
                try:
                    if evidence and evidence['status']!='written':
                        output.append({'track_id':track['id'],'title':track.get('title'),'status':'reported',
                                       'verification':'not_written','report':evidence,'changes':[]});continue
                    path=path_for(track,row,mappings)
                    tags,file_stamp,warnings=verified_tags(path,reads,fields,evidence)
                    changes=changes_for(track,tags,edit_state)
                    output.append({'track_id':track['id'],'title':track.get('title'),'status':'read','verification':'verified',
                                   'tags':tags,'file_stamp':file_stamp,'warnings':warnings,'changes':changes,**({'report':evidence} if evidence else {})})
                except (OSError,ValueError,Conflict) as error:
                    output.append({'track_id':track['id'],'title':track.get('title'),'status':'unreadable','verification':'not_verified',
                                   'error':str(error),'changes':[],**({'report':evidence} if evidence else {})})
            scan=build_scan(generation,output,edit_state,imported)
            with owner.lock:
                current=record(saved,identity);context(saved,current)
                if current['scan_generation']!=generation:raise Conflict('A newer rescan replaced this request')
                current['scan']=scan;current.pop('writeback',None);saved.set_setting('onetagger:'+identity,current)
            return {'id':identity,'tracks':len(output),'changes':sum(len(r['changes']) for r in output),'unreadable':sum(r['status']=='unreadable' for r in output)}
        return jsonify(job=owner.launch(work,'Reading tags after OneTagger'),id=identity)

    @owner.app.post('/api/onetagger/<identity>/rescan',endpoint='onetagger_rescan')
    def rescan(identity):
        body();return scan_selection(identity)

    @owner.app.post('/api/onetagger/<identity>/import-results',endpoint='onetagger_import_results')
    def import_results(identity):
        local()
        if not request.is_json:raise ValueError('Choose a OneTagger results JSON report')
        if request.content_length is not None and request.content_length>MAX_BYTES:
            raise ValueError('Choose a results report smaller than 8 MiB')
        data=request.stream.read(MAX_BYTES+1)
        if len(data)>MAX_BYTES:raise ValueError('Choose a results report smaller than 8 MiB')
        value=decode_report(data)
        saved=store();manifest=record(saved,identity);context(saved,manifest)
        imported=validate_report(value,manifest)
        imported['digest']=sha256(data).hexdigest()
        imported['digest_basis']='uploaded_json_bytes'
        return scan_selection(identity,imported)

    @owner.app.post('/api/onetagger/<identity>/enrich',endpoint='onetagger_enrich')
    def enrich(identity):
        b=body();provider=b.get('provider');overwrite=b.get('overwrite',False)
        if set(b)-{'provider','overwrite','acknowledged'} or not isinstance(provider,str) or provider not in onetagger_cli.PROVIDERS or type(overwrite) is not bool:
            raise ValueError('Choose a supported OneTagger provider and tag policy')
        if b.get('acknowledged') is not True:
            raise ValueError('Confirm the OneTagger provider lookup before enriching copies')
        saved=store();manifest=record(saved,identity)
        if not 1<=len(manifest['tracks'])<=onetagger_cli.MAX_TRACKS:
            raise ValueError('Select up to 100 tracks for OneTagger CLI enrichment')

        if not cli_gate.acquire(blocking=False):raise Conflict('A OneTagger operation is already active')
        reserved=True

        def finished(_status):
            nonlocal reserved
            with owner.lock:
                if reserved:
                    reserved=False
                    cli_gate.release()

        def copy_and_review(progress):
            nonlocal cli_latest
            generation=uuid4().hex
            snapshot,mappings,tracks=context(saved,manifest)
            rows=manifest['tracks'];sources={};states={}
            progress(0,'Checking the selected audio')
            for row in rows:
                path=path_for(tracks[row['track_id']],row,mappings)
                sources[row['track_id']]=path
                if path not in states:states[path]=stamp(path)
            total=sum(value[2] for value in states.values())
            if not 0<total<=onetagger_cli.MAX_AUDIO_BYTES:
                raise ValueError('Choose up to 16 GiB of accessible audio for OneTagger enrichment')

            root=owner.TEMPORARY.folder('onetagger-cli').resolve(strict=True)
            for prior in root.iterdir():
                # A Windows download may still have an old copy open. Retry its cleanup
                # before allocating another set so failed deletions cannot accumulate.
                if re.fullmatch('[0-9a-f]{32}',prior.name) and prior.is_dir() and not (prior.is_symlink() or prior.is_junction()):
                    if cli_latest is None or prior!=cli_latest[1]:
                        try:shutil.rmtree(prior)
                        except OSError as error:raise Conflict('Finish downloading the previous OneTagger copies before starting another run') from error
            if shutil.disk_usage(root).free<total:
                raise ValueError('Free space in the Workbench temporary folder before enriching copies')

            directory=root/generation;directory.mkdir(mode=0o700)
            published=False
            try:
                audio=directory/'audio';audio.mkdir(mode=0o700)
                copies={};before={};unreadable={}
                for number,(path,expected) in enumerate(states.items(),1):
                    amount=30*(number-1)/len(states)
                    def checkpoint(amount=amount):progress(amount,'Copying selected audio for OneTagger')
                    copy=audio/(f'{number:04d}'+path.suffix.lower())
                    copy_audio(path,copy,expected,checkpoint)
                    try:before[path]=read_tags(copy)[0]
                    except ValueError as error:
                        unreadable[path]=str(error)
                        copy.unlink()
                    else:copies[path]=copy
                if not copies:raise ValueError('None of the selected audio copies could be read for OneTagger enrichment')
                copy_manifest={key:manifest[key] for key in IDENTITY}
                copy_manifest.update(schema=1,results_version=2,id=generation,tracks=[
                    {'track_id':row['track_id'],'local_path':str(copies[sources[row['track_id']]])}
                    for row in rows if sources[row['track_id']] in copies])
                runner_options={'cli_path':configured_path,'allowed_roots':installation_roots} if configured_path is not None else {}
                imported=onetagger_cli.run_autotagger(directory,copy_manifest,provider,overwrite,
                                                      lambda amount,message:progress(30+amount*.55,message),**runner_options)
                edit_state=saved.edit_state(snapshot['scope_key']);output=[];reads=ReadBatch();retained={}
                fields=V1_FIELDS if imported['version']==1 else FIELDS
                for number,row in enumerate(rows):
                    progress(85+13*number/len(rows),'Checking enriched audio copies')
                    track=tracks[row['track_id']];path=sources[track['id']]
                    result={'track_id':track['id'],'title':track.get('title'),'changes':[]}
                    if path in unreadable:
                        output.append({**result,'status':'unreadable','verification':'not_verified','error':unreadable[path]});continue
                    copy=copies[path]
                    evidence=imported['rows'][track['id']]
                    result['report']=evidence
                    if evidence['status']!='written':
                        output.append({**result,'status':'reported','verification':'not_written'});continue
                    try:
                        if copy.is_symlink() or copy.is_junction() or not copy.is_file():
                            raise ValueError('A OneTagger audio copy is unavailable')
                        tags,copy_stamp,warnings=verified_tags(copy,reads,fields,evidence)
                        changed={field:value for field,value in tags.items()
                                 if field in onetagger_cli.ENRICH_FIELDS and comparable(field,value)!=comparable(field,before[path].get(field))}
                        # An already-tagged file can differ from stale library tags even
                        # when the CLI changed nothing. Only offer actual tag changes.
                        if changed:
                            retained[copy]=copy_stamp[2]
                            result.update(copy_file=copy.name,copy_stamp=copy_stamp)
                        output.append({**result,'status':'read','verification':'verified','tags':tags,'file_stamp':states[path],
                                       'warnings':warnings,'changes':changes_for(track,changed,edit_state)})
                    except (ValueError,Conflict,OSError) as error:
                        message=str(error) if not isinstance(error,OSError) else 'A OneTagger audio copy is unavailable'
                        output.append({**result,'status':'unreadable','verification':'not_verified','error':message})
                if sum(retained.values())>onetagger_cli.MAX_AUDIO_BYTES:
                    raise ValueError('The enriched audio copies exceed the 16 GiB limit')
                for copy in set(copies.values())-retained.keys():copy.unlink(missing_ok=True)
                scan=build_scan(generation,output,edit_state,imported,mode='cli',provider=provider)
                progress(99,'Saving the OneTagger review')
                with owner.lock:
                    current=record(saved,identity);context(saved,current)
                    if current['scan_generation']!=manifest['scan_generation']:
                        raise Conflict('A newer rescan replaced this request')
                    for row in rows:
                        path=path_for(tracks[row['track_id']],row,mappings)
                        if stamp(path)!=states[path]:raise Conflict('An audio file changed during OneTagger enrichment. Try again.')
                    current.update(scan=scan,scan_generation=generation)
                    current.pop('writeback',None)
                    saved.set_setting('onetagger:'+identity,current)
                    previous=cli_latest
                    cli_latest=(generation,directory) if retained else None
                    published=bool(retained)
                if previous:shutil.rmtree(previous[1],ignore_errors=True)
                return {'id':identity,**scan['summary']}
            finally:
                if not published:shutil.rmtree(directory,ignore_errors=True)

        def work(progress):
            try:return copy_and_review(progress)
            except InterruptedError:raise
            except OSError as error:raise ValueError('Could not read or copy selected audio for OneTagger enrichment') from error

        try:
            configured_path=saved.setting(CLI_PATH_KEY)
            installation_roots=onetagger_cli.cli_installation_roots(owner.DATA)
            if not onetagger_cli.cli_status(configured_path,allowed_roots=installation_roots)['available']:
                raise ValueError('Install or select a compatible OneTagger CLI before enriching files')
            job=owner.launch(work,'Enriching audio copies with OneTagger',on_finished=finished,local_only=True)
        except Exception:
            finished('error')
            raise
        return jsonify(id=identity,job=job)

    def copy_path(manifest,generation,number):
        scan=manifest.get('scan')
        if (not scan or scan.get('mode')!='cli' or scan['generation']!=generation or
                manifest['scan_generation']!=generation or cli_latest is None or cli_latest[0]!=generation or
                type(number) is not int or not 0<=number<len(scan['rows'])):
            raise Conflict('This OneTagger audio copy is no longer available. Enrich a new selection.')
        row=scan['rows'][number];filename=row.get('copy_file','')
        if not re.fullmatch(r'[0-9]{4}\.[a-z0-9]+',filename) or Path(filename).suffix not in TAGGABLE or row['status']!='read':
            raise ValueError('Choose a verified OneTagger audio copy')
        path=cli_latest[1]/'audio'/filename
        if (path.is_symlink() or path.is_junction() or path.parent.is_symlink() or path.parent.is_junction() or
                not path.is_file() or not path.resolve().is_relative_to(cli_latest[1])):
            raise Conflict('This OneTagger audio copy is no longer available. Enrich a new selection.')
        return path

    @owner.app.get('/api/onetagger/<identity>/copy/<generation>/<int:number>',endpoint='onetagger_enriched_copy')
    def enriched_copy(identity,generation,number):
        local()
        with owner.lock:
            manifest=record(store(),identity);path=copy_path(manifest,generation,number)
            try:stream=open_checked(path,manifest['scan']['rows'][number]['copy_stamp'])
            except OSError as error:raise Conflict('This OneTagger audio copy is no longer available. Enrich a new selection.') from error
        try:
            name=Path(manifest['tracks'][number]['local_path']).name
            result=send_file(stream,mimetype='application/octet-stream',as_attachment=True,download_name=name,conditional=False)
            result.headers['Cache-Control']='no-store'
            return result
        except Exception:
            stream.close()
            raise

    @owner.app.post('/api/onetagger/<identity>/stage',endpoint='onetagger_stage')
    def stage(identity):
        b=body();saved=store();manifest=record(saved,identity);snapshot,mappings,tracks=context(saved,manifest);unlocked(snapshot)
        scan=manifest.get('scan');choices=b.get('changes')
        if b.get('reviewed') is not True:raise ValueError('Review and select the tag fields before staging them')
        if not scan or scan['generation']!=manifest['scan_generation'] or b.get('review_revision')!=scan['review_revision']:
            raise Conflict('Tag review changed. Rescan and review the selection again.')
        if not isinstance(choices,list) or not 1<=len(choices)<=LIMIT*len(FIELDS) or any(not isinstance(c,dict) for c in choices):
            raise ValueError('Select the tag fields to stage')
        pairs=[(c.get('track_id'),c.get('field')) for c in choices]
        if any(not isinstance(i,str) or f not in FIELDS for i,f in pairs) or len(set(pairs))!=len(pairs):
            raise ValueError('Select distinct tag fields from this review')
        proposals={(r['track_id'],c['field']):c for r in scan['rows'] for c in r['changes']}
        if any(pair not in proposals for pair in pairs):raise ValueError('Choose fields present in this tag review')
        selected_rows={r['track_id']:r for r in manifest['tracks']}
        checked={r['track_id']:r for r in scan['rows']}
        reads=ReadBatch()
        fields=V1_FIELDS if scan.get('report',{}).get('version')==1 else FIELDS
        for track_id in {i for i,_ in pairs}:
            path=path_for(tracks[track_id],selected_rows[track_id],mappings)
            if scan.get('mode')=='cli':
                if stamp(path)!=checked[track_id]['file_stamp']:
                    raise Conflict('Original audio changed since the OneTagger review. Enrich the selection again.')
                continue
            tags,file_stamp,_=reads.read(path)
            tags={f:v for f,v in tags.items() if f in fields}
            if file_stamp!=checked[track_id]['file_stamp'] or tags!=checked[track_id]['tags']:
                raise Conflict('Audio tags changed since the review. Rescan before staging them.')
        with owner.lock,saved.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            require_revision(db,snapshot['scope_key'],b.get('edit_revision'))
            if b.get('edit_revision')!=scan['edit_revision']:raise Conflict('Staged metadata changed since the tag review. Rescan first.')
            # Do not let a concurrent mapping/rescan supersede reviewed evidence.
            current_row=db.execute('SELECT value FROM settings WHERE name=?',('onetagger:'+identity,)).fetchone()
            current=json.loads(current_row[0])
            if current['scan_generation']!=scan['generation']:raise Conflict('A newer rescan replaced this review')
            if current['scan']['review_revision']!=scan['review_revision']:
                raise Conflict('Tag review changed. Rescan and review the selection again.')
            live_maps=db.execute('SELECT value FROM settings WHERE name=?',('audio_paths:'+snapshot['scope_key'],)).fetchone()
            if signature(json.loads(live_maps[0]) if live_maps else [])!=manifest['mapping_revision']:raise Conflict('Audio folders changed. Create a new selection.')
            for track_id,field in pairs:
                baseline=tracks[track_id].get(field);value=proposals[(track_id,field)]['value']
                old=db.execute('SELECT value,baseline FROM overrides WHERE scope_key=? AND track_id=? AND field=?',(snapshot['scope_key'],track_id,field)).fetchone()
                if old and comparable(field,json.loads(old['baseline']))!=comparable(field,baseline):raise Conflict('The library baseline changed. Capture and review again.')
                report_origin={}
                if scan.get('report'):
                    evidence=checked[track_id]['report']
                    report_origin={'report':scan['report'],'attempts':evidence['attempts']}
                    if 'outcome' in evidence:report_origin['outcome']=evidence['outcome']
                source='OneTagger CLI' if scan.get('mode')=='cli' else 'OneTagger bridge'
                origin=encoded({**report_origin,'provider':source,'selection_id':identity,'review_revision':scan['review_revision'],'scanned_at':scan['created'],'reviewed_at':now()})
                db.execute('INSERT INTO override_history(id,scope_key,track_id,field,previous,current,created) VALUES (?,?,?,?,?,?,?)',(uuid4().hex,snapshot['scope_key'],track_id,field,old['value'] if old else None,encoded(value),now()))
                db.execute('INSERT OR REPLACE INTO overrides(scope_key,track_id,field,value,baseline,origin,updated) VALUES (?,?,?,?,?,?,?)',(snapshot['scope_key'],track_id,field,encoded(value),encoded(baseline),origin,now()))
            # If files changed while staging, roll back values, history and revisions.
            for track_id in {i for i,_ in pairs}:
                path=path_for(tracks[track_id],selected_rows[track_id],mappings)
                if stamp(path)!=checked[track_id]['file_stamp']:
                    raise Conflict('Audio tags changed while staging the review. Rescan before staging them.')
            stamp_value=revision(db,snapshot['scope_key'])
        return jsonify(staged=len(pairs),edit_revision=stamp_value,audio_files_modified=False,recorded_references_modified=False)

    from onetagger_write_routes import register_writeback
    register_writeback(owner,store,record,context,path_for,body,copy_path,cli_gate)

    from onetagger_catalog_routes import register_catalog_ids
    register_catalog_ids(owner,store,body,cli_gate)

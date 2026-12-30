"""Run with .venv/bin/python app.py. Open http://127.0.0.1:8765."""
from concurrent.futures import ThreadPoolExecutor
from copy import copy, deepcopy
from datetime import datetime, timezone
from pathlib import Path
from hashlib import sha256
from threading import RLock
from functools import wraps
from uuid import uuid4
from time import monotonic
import argparse
import json
import stored_json
import mimetypes
import os
import secrets
import resource_policy
import shared_library
import sqlite3
import sys

from report_files import atomic_write, save_json
from flask import Flask, g, has_request_context, jsonify, request, send_file, send_from_directory
from engine import Catalog, analyze, enrich_usage, decision_map, fingerprint_notice, check_merge_rules, merge_options, PROOF_KINDS
from media import scan as scan_media, verify_pair
from file_workflow import require_contents
from file_workflow import select_inputs, fingerprint_inputs, check_inputs, prepare_export, list_exports,pair_signature
from analyzer import analyze_folder, COMPATIBILITY, source_stamps
from platform_paths import default_data_directory, discover_cloud_roots, database_names, keep_private
from discovery import suggestions as discover_locations,scan_roots as discover_scan
from storage_audit import scan_storage, verify_group
from metadata_export import capture_catalog, export_metadata, list_metadata_exports
from task_control import TaskControl, OperationCancelled, IndependentReport
from cloud_progress import CloudProgress
import localization
import storage_errors
import documentation
from workspace_safety import transaction
from onetagger_catalog_ids import catalog_ids_for_tracks
from track_identity import library_id_query
from workbench_store import Store

ROOT = Path(__file__).resolve().parent
PROJECT = ROOT.parent
DATA = Path(os.environ.get("LIBRARY_WORKBENCH_DATA_DIR",str(default_data_directory(ROOT)))).expanduser().resolve()
DATA.mkdir(mode=0o700, parents=True, exist_ok=True)
if keep_private(DATA)=='open':
    print('Other users of this computer can read the data folder, and its permissions could not be changed:',DATA,file=sys.stderr)


def application_version():
    candidates=[ROOT/"VERSION",ROOT.parent/"VERSION"]
    if getattr(sys,"frozen",False):candidates.insert(0,Path(sys.executable).parent.parent/"Resources/VERSION")
    for path in candidates:
        if path.is_file():return path.read_text(encoding="utf-8").strip()
    return "development"


import data_folder
# Refuses a data folder written by a newer release before anything is written into it.
try:data_folder.prepare(DATA,application_version())
except sqlite3.Error as error:
    print('The working database in the data folder could not be checked:',error,file=sys.stderr)
from temporary_files import TemporaryWorkspace
from shutdown_cleanup import ShutdownController
TEMPORARY=TemporaryWorkspace(DATA)
from import_artifacts import sweep_stale_attempts
try:
    import resource_policy
    from workbench_store import Store as _Store
    _gib=_Store(DATA/'workbench-sidecar.sqlite3').setting('memory_budget_gib')
    if isinstance(_gib,int) and not isinstance(_gib,bool) and 1<=_gib<=16:resource_policy.choose(_gib)
except Exception:pass  # A missing or unreadable setting leaves the default.
sweep_stale_attempts(DATA,__import__('logging').getLogger('werkzeug'))
INPUTS=DATA/"inputs"
INPUTS.mkdir(exist_ok=True)
# Windows takes these types from its registry, which other software can change. Responses
# forbid type sniffing, so a wrong type would stop the interface from loading.
for kind,suffix in (('text/javascript','.js'),('text/css','.css'),('application/json','.json')):mimetypes.add_type(kind,suffix)
app = Flask(__name__, static_folder="static")
app.config.update(MAX_CONTENT_LENGTH=48*1024**3, TRUSTED_HOSTS=["127.0.0.1","localhost"])
localization.register(app,ROOT/'static')
documentation.register(app)
TOKEN = secrets.token_urlsafe(32)
executor = ThreadPoolExecutor(max_workers=1)
# An extra slot for explicitly audited reports, with no backlog behind it.
report_executor = ThreadPoolExecutor(max_workers=1,thread_name_prefix="workbench-report")
# Read-only checks (file health, storage comparison, byte verification, quick exports) change no shared
# workspace state, so two of them may run beside the one job that can (#191).
read_executor = ThreadPoolExecutor(max_workers=2,thread_name_prefix="workbench-read")
# Unfinished jobs of each pool, in the order they were submitted.
pool_jobs = {}
lock = RLock()
sessions, tasks = {}, {}
task_controls = {}
active = None
MAX_COMPLETED_TASKS=256
TASK_RETENTION_SECONDS=3600


def prune_tasks():
    """Bound terminal results; active jobs and persisted reports stay available."""
    now=monotonic()
    with lock:
        completed=sorted((task.setdefault('_completed_at',now),identity)
                         for identity,task in tasks.items() if task['status']!='running' and identity not in task_controls)
        for index,(finished,identity) in enumerate(completed):
            if now-finished>TASK_RETENTION_SECONDS or index<len(completed)-MAX_COMPLETED_TASKS:
                tasks.pop(identity,None)


def clean_provider_cache():
    # Deletes the cached provider answers in place; never rewrites the whole database (#281).
    import provider_cache
    provider_cache.clear(DATA/'workbench-sidecar.sqlite3')


def cancel_lab_jobs():
    """Stop Library lab lookups at shutdown. ``lab_routes.register`` replaces this with its own function."""


shutdown=ShutdownController(TEMPORARY,lambda:cancel_lab_jobs(),clean_provider_cache,lambda:app.config['SHUTDOWN_CALLBACK']())
app.config['REQUEST_SHUTDOWN']=shutdown.request


def persist(session):
    dest = DATA / session["id"] / "state.json"
    dest.parent.mkdir(parents=True,exist_ok=True)
    payload = {k:v for k,v in session.items() if k not in ("catalog","inventory","_state_commit")}
    atomic_write(dest,json.dumps(payload,ensure_ascii=False,indent=2))
    session['_state_commit']=uuid4().hex


def log(session, text):
    with lock, transaction(session):
        session["events"].append({"time":datetime.now(timezone.utc).isoformat(),"text":text})
        persist(session)


def atomic_workspace(view):
    @wraps(view)
    def wrapped(*args,**kwargs):
        with lock:
            with transaction(current()):return view(*args,**kwargs)
    return wrapped


def set_task_message(task, text):
    """Show ``text`` as a job's status. A UserMessage also names its catalogue key and values, so the
    page can translate a text with counts; any other text clears an earlier key (#196)."""
    from user_message import fields
    task.pop('message_key',None);task.pop('message_params',None);task.pop('message_prefix',None)
    task.update(message=str(text),**fields(text,'message'))


def task_progress(job, amount, text):
    if shutdown.requested.is_set():
        if tasks.get(job,{}).get("_pool") != id(report_executor):
            raise InterruptedError('Stopping: temporary analysis copies are being cleaned')
        if amount < 100:
            raise OperationCancelled('Operation cancelled; completed reports and decisions are kept')
    task_controls[job].checkpoint(amount)
    with lock:
        tasks[job]['progress']=amount
        set_task_message(tasks[job],text)
        if getattr(text, 'key', None) == resource_policy.XML_MEMORY_WARNING:
            tasks[job]['xml_memory_warning'] = dict(text.params)
        if isinstance(text, CloudProgress):
            detail=text.detail.copy()
            if detail.get('unit')=='entries':
                detail['entries']=detail['completed']
            else:
                previous=tasks[job].get('cloud_progress',{})
                if 'pages' in previous:
                    detail.update(pages=previous['pages'],entries=previous['entries'])
            tasks[job]['cloud_progress'] = detail
        else:
            tasks[job].pop('cloud_progress', None)


def waiting(job):
    """What a job that has not started is waiting for: the jobs ahead of it on its pool, or None.

    Most jobs share one worker, so a job submitted during another stays at 0%
    for as long as the other takes. Its status says so and names that job.
    """
    with lock:
        task=tasks.get(job)
        line=pool_jobs.get(task.get('_pool'),()) if task else ()
        if not task or not task.get('_waiting') or job not in line:return None
        # A pool with two workers starts the first two jobs of its line at once.
        workers=2 if task['_pool']==id(read_executor) else 1
        ahead=line.index(job)-workers+1
        if ahead<=0:return None
        return {'queued':True,'ahead':ahead,'waiting_for':tasks[line[0]]['_title']}


def conclude(job, on_finished):
    """Settle a job that finished, failed, or was cancelled before it started."""
    try:
        # Also notify owners when cancellation happens before work starts.
        if on_finished:on_finished(tasks[job]['status'])
    finally:
        with lock:
            task_controls.pop(job,None)
            tasks[job].pop('cloud_progress',None)
            tasks[job].pop('_waiting',None);tasks[job].pop('_future',None);tasks[job].pop('_on_finished',None)
            line=pool_jobs.get(tasks[job].get('_pool'))
            if line and job in line:
                line.remove(job)
                if not line:pool_jobs.pop(tasks[job]['_pool'],None)
            tasks[job]['_completed_at']=monotonic()
            prune_tasks()


PLANNED_JOB_ERRORS=(ValueError,InterruptedError)
# The progress title of each export; the page translates these (#196).
EXPORT_TITLES={'pair':'Preparing matching XML + ZIP','xml':'Preparing XML','zip':'Preparing ZIP'}


def unexpected_message(reference):
    return ('Library Workbench could not complete this request because of an unexpected error. '
            'Quote reference '+reference+' when reporting it.')


def unexpected_job_failure(title, error):
    """Log an unplanned job failure under a short reference. The page gets no path, value or exception text."""
    reference=secrets.token_hex(4)
    app.logger.error('Unexpected error %s in background job %s',reference,title,exc_info=error)
    return {'message':unexpected_message(reference),'reference':reference}


def job_failure(title, error):
    """The status fields of a failed job: a planned error keeps its own message."""
    from werkzeug.exceptions import HTTPException
    if isinstance(error,(*PLANNED_JOB_ERRORS,HTTPException)):
        from user_message import fields
        return {'message':str(error),**fields(error,'message')}
    return unexpected_job_failure(title,error)


def launch(work, message, pool=None, on_finished=None, cancel_event=None, *, local_only=False, committed_on_return=False, read_only=False):
    job = uuid4().hex
    chosen = pool or (read_executor if read_only else executor)
    independent_report = chosen is report_executor
    with lock:
        if shutdown.requested.is_set():raise ValueError('The application is stopping')
        if independent_report and pool_jobs.get(id(chosen)):
            from werkzeug.exceptions import Conflict
            raise Conflict('An independent report is already running. Try again when it finishes.')
        prune_tasks()
        tasks[job] = {"id":job,"status":"running","progress":0,"message":message,
                      "_title":str(message),"_pool":id(chosen),"_waiting":True,"_on_finished":on_finished}
        if local_only:tasks[job]['_local_only']=True
        task_controls[job] = TaskControl()
        if cancel_event is not None:task_controls[job].event=cancel_event
        pool_jobs.setdefault(id(chosen),[]).append(job)
    def run():
        try:
            with lock:tasks[job].pop('_waiting',None)
            task_controls[job].checkpoint()
            if independent_report and shutdown.requested.is_set():
                raise OperationCancelled('Operation cancelled; completed reports and decisions are kept')
            with TEMPORARY.operation():
                if independent_report and shutdown.requested.is_set():
                    raise OperationCancelled('Operation cancelled; completed reports and decisions are kept')
                result=work(lambda n,s:task_progress(job,n,s))
            with lock:
                # A Cancel the person requested while the work was finishing wins, unless the work had
                # already reported its result as published (100%). Work launched with its own
                # cancel_event handles Stop itself. A new paired import publishes state before
                # returning, so a cancel arriving after the durable commit cannot hide the workspace.
                if cancel_event is None and not committed_on_return and tasks[job].get('cancel_requested'):
                    task_controls[job].checkpoint(tasks[job].get('progress') or 0)
                tasks[job].update(status="complete",progress=100,result=result)
                set_task_message(tasks[job],"Complete")
        except OperationCancelled as error:
            with lock:
                tasks[job]['status']="cancelled"
                set_task_message(tasks[job],error)
        except Exception as error:
            # A full or read-only data disk is named, not hidden behind a reference (#221).
            storage=storage_errors.describe(error,DATA)
            if storage:app.logger.warning('Storage problem in background job %s: %s',tasks[job]['_title'],error)
            failure={'message':storage} if storage else job_failure(tasks[job]['_title'],error)
            with lock:
                tasks[job].pop('message_key',None);tasks[job].pop('message_params',None);tasks[job].pop('message_prefix',None)
                tasks[job].update(status="error",progress=0,**failure)
        finally:
            conclude(job,on_finished)
    try:
        future=chosen.submit(run)
        with lock:
            # Lets a job that is still waiting be withdrawn from its pool.
            # A cancelled Future can remain in ThreadPoolExecutor's queue until it is drained.
            # The report lane retains its slot until the worker observes cooperative cancellation.
            if not independent_report and job in tasks and tasks[job].get('_waiting'):tasks[job]['_future']=future
    except Exception:
        with lock:
            tasks.pop(job,None);task_controls.pop(job,None)
            line=pool_jobs.get(id(chosen))
            if line and job in line:
                line.remove(job)
                if not line:pool_jobs.pop(id(chosen),None)
        raise
    return job


def launch_report(work, message, operation):
    if not isinstance(operation,IndependentReport):
        raise ValueError('Choose a supported independent report')
    return launch(work,message,pool=report_executor)


def load_session(metadata, sid, progress):
    global active
    metadata=deepcopy(metadata)
    metadata["input_fingerprints"]=check_inputs(metadata,content=True,progress=progress)
    catalog=Catalog(metadata["source"],metadata)
    session_dir=DATA/sid
    session_dir.mkdir(parents=True,exist_ok=True)
    enrich_usage(catalog,Path(metadata["zip_path"]),TEMPORARY.folder(sid),progress)
    if not metadata.get('pair_signature'):metadata['pair_signature']=pair_signature(Path(metadata['zip_path']),Path(metadata['xml_path']),metadata.get('xml_sha256'),TEMPORARY.folder(sid)/'master.db')
    state=session_dir/"state.json"
    saved=json.loads(state.read_text(encoding="utf-8")) if state.exists() else {}
    inventory=saved.get("inventory")
    # Found in this data folder even when the folder has moved since the search.
    inventory_path=data_folder.inventory_file(DATA,sid,saved.get("inventory_path"))
    if inventory_path:
        inventory=json.loads(inventory_path.read_text(encoding="utf-8"))
    catalog.policy=saved.get("policy","newest")
    # Review setting of #263; workspaces saved before it keep the cloud-first suggestion on.
    catalog.cloud_first=saved.get("cloud_first_keeper",True) is not False
    catalog.file_proofs={pair:proof for pair in saved.get("media_verifications",{}) if (proof:=file_proof(saved,pair))}
    catalog.refresh_counts()
    # Fields that a later release added are kept, so saving this workspace again does not drop them.
    session={key:value for key,value in saved.items() if key not in ("catalog","inventory","_state_commit") and not key.startswith("_")}
    session.update({"id":sid,"_workspace_generation":uuid4().hex,"metadata":metadata,"catalog":catalog,"decisions":saved.get("decisions",{}),
             "export_target":saved.get("export_target","auto"),"relocations":saved.get("relocations",{}),"events":saved.get("events",[]),"policy":catalog.policy,"cloud_first_keeper":catalog.cloud_first,"last_batch":saved.get("last_batch",[]),"batches":saved.get("batches",[]),"held_pairs":saved.get("held_pairs",{}),"inventory":inventory,"inventory_path":str(inventory_path) if inventory_path else saved.get("inventory_path"),"name":saved.get("name",metadata["name"]),"media_verifications":saved.get("media_verifications",{}),"backup_acknowledged":saved.get("backup_acknowledged")})
    with lock:
        log(session,f"Loaded {len(catalog.tracks):,} tracks and {len(catalog.pairs):,} candidate pairs")
        notice=fingerprint_notice(metadata.get('backup_parts'))
        if notice:log(session,notice)
        # Publish only after log() persisted the new session. Resume reloads older
        # workspaces from their folders. In-flight readers keep their own references.
        sessions.clear()
        sessions[sid]=session
        active=sid
    return {"session":sid}


def current():
    with lock:
        if not active or active not in sessions:
            raise ValueError("Load a backup and XML first")
        from workspace_safety import require
        return require(sys.modules[__name__], sessions[active])


def summary(session,metadata_state=None):
    decisions=session["decisions"]
    from workbench_store import Store
    if metadata_state is None:
        metadata_state=Store(DATA/'workbench-sidecar.sqlite3').edit_state('session:'+session['id']) if (DATA/'workbench-sidecar.sqlite3').is_file() else {'overrides':{},'edit_revision':'0'}
    fields=metadata_state['overrides']
    from workspace_safety import revision
    from export_references import target_info
    stamp=metadata_state['edit_revision']
    if has_request_context() and request.method!='GET' and getattr(g,'workspace_session',None) is session:
        stamp=g.workspace_edit_revision
    return {"id":session["id"],"revision":revision(session,DATA,stamp),"name":session.get("name",session["metadata"]["name"]),"metadata":session["metadata"],"counts":session["catalog"].counts,
            "export_reference":target_info(session["catalog"],session.get("export_target","auto")),
            "duplicate_notice":fingerprint_notice(session["metadata"].get("backup_parts")),
            "metadata_override_fields":sum(len(v) for v in fields.values()),
            "metadata_override_tracks":len(fields),"metadata_override_by_field":{f:sum(f in v for v in fields.values()) for f in {f for v in fields.values() for f in v}},
            "policy":session["policy"],"cloud_first_keeper":session.get("cloud_first_keeper",True) is not False,
            "backup_acknowledged":session.get("backup_acknowledged"),"staged":sum(d["action"]=="merge" for d in decisions.values()),
            "skipped":sum(d["action"]=="skip" for d in decisions.values()),
            "relocations":len(session["relocations"]),"events":session["events"][-60:]}


def configured_example():
    path=Path(os.environ.get("LIBRARY_WORKBENCH_EXAMPLE",str(DATA/"example.json")))
    try:
        metadata=json.loads(path.read_text(encoding="utf-8"))
        if all(Path(metadata[key]).is_file() for key in ("source","zip_path","xml_path")):
            return {**metadata,"import_mode":"example"}
    except (OSError,ValueError,KeyError):pass
    return None


@app.before_request
def protect():
    if shutdown.requested.is_set() and request.path not in ('/api/cleanup','/api/desktop/stop','/api/status') and request.path!='/api/tasks' and not request.path.startswith('/api/tasks/'):
        return jsonify(error='The app is stopping and cleaning its temporary copies'),503
    if request.method in ("POST","PUT","PATCH","DELETE") and request.headers.get("X-Workbench-Token")!=TOKEN:
        return jsonify(error="Reload the local page to authorize this action"),403


# Pages run only the app's own script files: an inline handler that slips past esc() in a library value is
# refused, and so are plugins, other origins and a changed <base>. Media and images may also come from blob: and data:.
CONTENT_SECURITY_POLICY=("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
                         "media-src 'self' blob:; connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")


@app.after_request
def response_protection(response):
    # Another site must not show this app in a frame and steer clicks onto its buttons.
    response.headers.setdefault('Content-Security-Policy',CONTENT_SECURITY_POLICY)
    response.headers.setdefault('X-Frame-Options','DENY')
    response.headers.setdefault('X-Content-Type-Options','nosniff')
    response.headers.setdefault('Referrer-Policy','no-referrer')
    return response


from workspace_safety import register as register_workspace_safety
register_workspace_safety(sys.modules[__name__])


from werkzeug.exceptions import HTTPException
@app.errorhandler(HTTPException)
def http_error(error):
    from workspace_safety import WorkspaceConflict
    return jsonify(error=error.description,conflict='workspace' if isinstance(error,WorkspaceConflict) else 'resource'),error.code


@app.errorhandler(ValueError)
def bad(error):
    from user_message import fields
    return jsonify(error=str(error),**fields(error,'error')),400


OUT_OF_MEMORY='Library Workbench ran short of memory. It released its caches; try again. Closing other programs helps.'


def release_memory():
    """Drop what is kept in memory between requests; everything dropped is read again when needed (#282)."""
    import gc
    shared_library.clear()
    for name in ('clear_insight_cache','clear_chart_cache','clear_cloud_source_cache','clear_quality_upgrade_cache','clear_history_cache'):
        callback=globals().get(name)
        if callback:
            try:callback()
            except Exception:pass  # Freeing memory must not raise another error.
    gc.collect()


@app.errorhandler(MemoryError)
def out_of_memory(error):
    reference=secrets.token_hex(4)
    release_memory()
    try:
        app.logger.error('Out of memory %s on %s %s; process memory %.0f MiB after releasing caches; %s',reference,request.method,request.path,
                         resource_policy.process_memory()['rss']/resource_policy.MIB,resource_policy.summary())
    except Exception:
        pass  # The reply below still tells the person; the log line is a convenience.
    return jsonify(error=OUT_OF_MEMORY,error_key=OUT_OF_MEMORY,error_params={},reference=reference),503


@app.errorhandler(Exception)
def unexpected(error):
    """Log an unplanned failure under a short reference. The reply names no path, value or exception text.

    A full or read-only data disk is not unplanned: the reply says so and names the data folder."""
    message=storage_errors.describe(error,DATA)
    if message:
        app.logger.warning('Storage problem on %s %s: %s',request.method,request.path,error)
        return jsonify(error=message,**storage_errors.fields(message,'error'),storage=storage_errors.storage(DATA)),507
    reference=secrets.token_hex(4)
    app.logger.error('Unexpected error %s on %s %s',reference,request.method,request.path,exc_info=error)
    return jsonify(error=unexpected_message(reference),reference=reference),500


from dropbox_http import DropboxError
@app.errorhandler(DropboxError)
def dropbox_error(error):
    # Only allowlisted provider codes and a validated request ID are public.
    # Authorization headers and raw provider responses never reach the UI.
    return jsonify(error=str(error),**error.public_fields()),400


@app.get("/")
def home():
    return send_from_directory(ROOT/"static","index.html")


def status_summary(session):
    """The workspace summary, or one without staged metadata edits when the working database cannot be read."""
    try:
        return summary(session)
    except (sqlite3.Error,OSError) as error:
        storage_errors.report_once('status','Workspace status without staged metadata edits: %s',error)
        return {**summary(session,{'overrides':{},'edit_revision':'0'}),'degraded':True}


@app.get("/api/resources")
def resources():
    """The memory budget for kept libraries and path caches, and what is held now (#188)."""
    import resource_policy,shared_library,cloud_file_status,metadata_sidecars
    return jsonify({**resource_policy.describe(),
                   'kept':{'libraries_bytes':shared_library.LIBRARIES.kept_bytes(),'workspaces':len(sessions)},
                   'path_cache':{'parsed':cloud_file_status._parsed.info(),'names':metadata_sidecars._leaf.info()}})


@app.post("/api/resources")
def choose_resources():
    import resource_policy
    value=request.get_json(silent=True)
    gib=value.get('memory_gib') if isinstance(value,dict) else None
    if gib is not None and (isinstance(gib,bool) or not isinstance(gib,int)):raise ValueError('Choose a memory budget from 1 to 16 GiB')
    resource_policy.choose(gib)
    from workbench_store import Store
    Store(DATA/'workbench-sidecar.sqlite3').set_setting('memory_budget_gib',gib)
    return resources()


@app.get("/api/status")
def status():
    # The token, Stop and the disk notice must reach the page even when the data disk is full.
    return jsonify(app_id="library-workbench",version=application_version(),token=TOKEN,desktop=bool(app.config.get("SHUTDOWN_CALLBACK")),example_available=bool(configured_example()),cleanup=shutdown.status(),storage=storage_errors.storage(DATA),session=status_summary(sessions[active]) if active in sessions and not shutdown.requested.is_set() else None)


@app.get('/api/cleanup')
def cleanup_info():return jsonify(shutdown.status(inventory=True))


@app.get("/api/workspace")
def workspace():
    files=[]
    for path in sorted(INPUTS.iterdir()):
        if path.suffix.lower() in (".zip",".xml") and path.is_file():
            files.append({"name":path.name,"path":str(path.resolve()),"kind":path.suffix.lower()[1:],"bytes":path.stat().st_size})
    session=sessions.get(active)
    return jsonify(root=str(DATA),inputs=str(INPUTS),temporary_root=str(TEMPORARY.path),exports_root=str(DATA/"exports"),files=files,
                   session_directory=str(DATA/session["id"]) if session else None,exports=list_exports(DATA/"exports"))


@app.get("/api/analyzer")
def analyzer_info():
    reports=[]
    for path in (DATA/"analyzers").glob("*/report.json"):
        try:
            record=json.loads(path.read_text(encoding="utf-8"))
            reports.append({**{key:record.get(key) for key in ("id","created","source","name","format","read_status")},
                            "track_paths_available":(path.parent/"track-paths.json").is_file(),
                            "metadata_available":stored_json.find(path.parent,"metadata.json") is not None})
        except (OSError,ValueError):continue
    discovery=discover_locations()
    return jsonify(compatibility=COMPATIBILITY,suggestions=[row["path"] for row in discovery["found"]],discovery=discovery,
                   reports=sorted(reports,key=lambda row:row["created"],reverse=True)[:20],directory=str(DATA/"analyzers"))


@app.get('/api/discovery')
def discovery_suggestions():
    return jsonify(discover_locations())


@app.post('/api/discovery/refresh')
def discovery_refresh():
    # Dropping the cache is a change of state, so it takes the action token like every other change.
    from cloud_locations import clear_cache
    clear_cache()
    return jsonify(discover_locations())


@app.get('/api/cloud-locations/report')
def cloud_locations_report():
    payload=discover_locations()['cloud_locations']
    return app.response_class(json.dumps(payload,ensure_ascii=False,indent=2),mimetype='application/json',
        headers={'Content-Disposition':'attachment; filename="cloud-locations.json"'})


@app.post('/api/discovery/scan')
def discovery_search():
    body=request.get_json() or {};roots=deepcopy(body.get('roots',[]));kind=body.get('kind','both');depth=body.get('depth',8)
    def work(progress):
        result=discover_scan(roots,progress,kind,depth)
        report_id=uuid4().hex;result['id']=report_id;result['created']=datetime.now(timezone.utc).isoformat()
        result['download']='/api/discovery/'+report_id+'/report'
        progress(99,'Saving the discovery report')
        output=DATA/'discovery';output.mkdir(exist_ok=True)
        save_json(output/(report_id+'.json'),result)
        progress(100,'Discovery report saved')
        return result
    return jsonify(job=launch_report(work,'Searching selected folders for library databases and analysis trees',
                                     IndependentReport.DISCOVERY))


@app.get('/api/discovery/<identity>/report')
def discovery_report(identity):
    if not re_uuid(identity):return jsonify(error='Report not found'),404
    path=DATA/'discovery'/(identity+'.json')
    if not path.is_file():return jsonify(error='Report not found'),404
    return send_file(path,as_attachment=True,download_name='location-discovery.json')


@app.post("/api/analyzer")
def start_analyzer():
    body=request.get_json() or {}
    source=str(body.get("path","")).strip()
    version=str(body.get("version","")).strip()
    recursive=body.get('recursive_inventory',False)
    if not isinstance(recursive,bool):raise ValueError('Recursive inventory must be true or false')
    report_id=uuid4().hex
    return jsonify(job=launch(lambda progress:analyze_folder(source,DATA/"analyzers"/report_id,progress,version,snapshot_root=TEMPORARY.folder('analyzers',report_id),recursive_inventory=recursive,history_store_path=DATA/'workbench-sidecar.sqlite3'),
                             "Capturing a read-only source-folder snapshot",on_finished=lambda status:journal_capture(status,DATA/"analyzers"/report_id)),report_id=report_id)


def journal_capture(status, folder, trigger='manual', automatic=False):
    """After a finished capture, record it in Library history's journal; a failure never affects the capture."""
    if status!='complete':return
    try:
        import history_journal
        history_journal.after_capture(sys.modules[__name__],folder,trigger,automatic)
    except Exception as error:
        app.logger.warning('Library history journal skipped for %s: %s',Path(folder).name,type(error).__name__)


@app.get("/api/analyzer/<report_id>/journal-status")
def analyzer_journal_status(report_id):
    """Metadata-only WAL/journal change detection on an already selected capture.

    Never open an active encrypted database connection, parse WAL frames, alter
    checkpoints or classify these stamps as committed transactions.
    """
    if not re_uuid(report_id):return jsonify(error="Report not found"),404
    path=DATA/"analyzers"/report_id/"report.json"
    if not path.is_file() or path.is_symlink():return jsonify(error="Report not found"),404
    report=json.loads(path.read_text(encoding="utf-8"))
    if report.get("format")!="Modern desktop master.db":
        return jsonify(supported=False,changed=False,message="Live monitoring requires a saved modern desktop database capture")
    root=Path(report["source"])
    if not root.is_dir() or root.is_symlink() or root.is_junction():
        return jsonify(supported=False,changed=False,message="The saved source directory is unavailable or is a link")
    names=[name for name in database_names(root) if name.casefold()=="master.db"]
    if len(names)!=1:
        return jsonify(supported=False,changed=False,message="Exactly one source master.db must be present")
    name=names[0]
    for suffix in ("","-wal","-journal"):
        if (root/(name+suffix)).is_symlink():
            return jsonify(supported=False,changed=False,message="Linked database or journal files cannot be monitored")
    current=source_stamps(root,name)
    if current['master.db'] is None:return jsonify(supported=False,changed=False,message='Source master.db is no longer available')
    baseline={row["name"]:{key:row[key] for key in ("bytes","mtime_ns","inode","device","ctime_ns") if key in row}
              for row in report.get("source_files",[])}
    # Older captures contain only size/mtime/inode. Compare their recorded
    # fields; new captures also compare device and change-time metadata where
    # the platform exposes it. On Windows, ctime can mean creation time.
    def changed_file(name,stamp):
        previous=baseline.get(name)
        if stamp is None or previous is None:return stamp!=previous
        return any(stamp[key]!=value for key,value in previous.items())
    changed=any(changed_file(key,stamp) for key,stamp in current.items())
    signature=sha256(json.dumps(current,sort_keys=True).encode()).hexdigest()
    return jsonify(supported=True,changed=changed,signature=signature,
                   wal_present=current.get("master.db-wal") is not None,
                   journal_present=current.get("master.db-journal") is not None,
                   message="File changes may include checkpoints or uncommitted writes; only a consistent private snapshot is presented")


@app.get("/api/analyzer/<report_id>")
@app.get("/api/analyzer/<report_id>/report")
def analyzer_report(report_id):
    if not re_uuid(report_id):return jsonify(error="Report not found"),404
    path=DATA/"analyzers"/report_id/"report.json"
    if not path.is_file():return jsonify(error="Report not found"),404
    if request.path.endswith("/report"):return send_file(path,as_attachment=True,download_name="read-only-library-report.json")
    # The report names the folder it was saved in, which moves with the data folder.
    return jsonify({**json.loads(path.read_text(encoding="utf-8")),"directory":str(path.parent)})


@app.get("/api/quick-export")
def quick_export_info():
    from workbench_store import Store
    sources=[]
    for path in (DATA/"analyzers").glob("*/report.json"):
        if not stored_json.find(path.parent,"metadata.json"):continue
        try:
            report=json.loads(path.read_text(encoding="utf-8"))
            counters=(report.get('database') or report.get('xml') or {}).get('counters',{})
            sources.append({"id":report["id"],"created":report["created"],"tracks":counters.get('tracks')})
        except (OSError,ValueError,KeyError,TypeError):continue
    return jsonify(directory=str(DATA/"quick-exports"),sources=sorted(sources,key=lambda r:r["created"],reverse=True)[:20],snapshots=Store(DATA/'workbench-sidecar.sqlite3').snapshots(),
                   exports=list_metadata_exports(DATA/"quick-exports"))


def quick_snapshot(body):
    """Freeze one explicit metadata state for preview and generation alike."""
    from workbench_store import Store
    if not isinstance(body,dict):raise ValueError('Provide an offline summary request')
    source=body.get('source','session');scope=body.get('scope','all')
    if source=='session':
        with lock:
            session=current();snapshot=capture_catalog(session['catalog'],scope)
            snapshot['scope_key']='session:'+str(session.get('id') or active or 'current')
    elif isinstance(source,str) and source.startswith('lab:'):
        snapshot=Store(DATA/'workbench-sidecar.sqlite3').snapshot(source[4:])
        if scope!='all':raise ValueError('Choose all captured tracks for a saved snapshot')
    else:
        if not isinstance(source,str) or not re_uuid(source):raise ValueError('Choose a loaded workspace or saved source snapshot')
        if scope!='all':raise ValueError('XML collection scope is available only for an imported XML/ZIP workspace')
        path=stored_json.find(DATA/'analyzers'/source,'metadata.json')
        if path is None:raise ValueError('This report has no metadata snapshot. Run Source analyzer again to enable quick export.')
        snapshot=stored_json.load(path)
        if isinstance(snapshot,dict):snapshot.setdefault('scope_key','capture:'+source)
    if not isinstance(snapshot,dict) or not isinstance(snapshot.get('tracks'),list) or any(
            not isinstance(track,dict) or not isinstance(track.get('id'),str) or
            not isinstance(track.get('playlists',[]),list) or any(not isinstance(name,str) for name in track.get('playlists',[]))
            for track in snapshot['tracks']):
        raise ValueError('This source has no usable metadata snapshot. Capture it again.')
    if body.get('working') is True:snapshot=Store(DATA/'workbench-sidecar.sqlite3').effective(snapshot)
    snapshot['data_state']='working' if body.get('working') is True else 'captured'
    return snapshot


def sharing_options(body):
    return {key:body[key] for key in ('preset','fields','track_ids','playlist') if key in body}


@app.post('/api/quick-export/preview')
def preview_quick_export():
    from metadata_export import disclosure
    body=request.get_json(silent=True)
    return jsonify(disclosure(quick_snapshot(body),include_paths=body.get('include_paths') is True,
                              allow_empty_selection=True,**sharing_options(body)))


def upload_name(value):
    """Clean the file name a browser sends with an upload. It labels the source and is never used as a path."""
    import ntpath
    from urllib.parse import unquote
    try:name=unquote(value or '',errors='strict')
    except UnicodeDecodeError:return None
    name=ntpath.basename(name.replace('/','\\'))
    name=''.join(c for c in name if c.isprintable()).strip()[:255]
    return name or None


@app.put('/api/quick-export/xml')
def quick_xml_upload():
    """XML-only metadata entry; no native backup is needed for a summary."""
    name=upload_name(request.headers.get('X-Workbench-Filename')) or 'Uploaded collection XML'
    limit=resource_policy.caps()['xml_input_bytes']
    if request.content_length and request.content_length>limit:raise ValueError('XML exceeds the 4 GB analysis limit')
    identity=uuid4().hex;folder=TEMPORARY.folder('xml-summaries',identity)
    partial=folder/'collection.part';final=folder/'collection.xml';done=0
    try:
        with TEMPORARY.operation(),partial.open('xb') as stream:
            while chunk:=request.stream.read(2*1024**2):
                if shutdown.requested.is_set():raise InterruptedError('Upload cancelled for temporary-file cleanup')
                done+=len(chunk)
                if done>limit:raise ValueError('XML exceeds the 4 GB analysis limit')
                stream.write(chunk)
        if not done:raise ValueError('File is empty')
        os.replace(partial,final)
    except Exception:
        partial.unlink(missing_ok=True);raise
    from xml_analysis import analyze_xml
    return jsonify(job=launch(lambda p:analyze_xml(final,DATA/'analyzers'/identity,p,name),'Reading XML metadata for an offline summary',read_only=True),source=identity)


@app.post("/api/quick-export")
def quick_export():
    body=request.get_json(silent=True)
    snapshot=quick_snapshot(body)
    export_id=uuid4().hex
    title=body.get("title") or "My library"
    include_paths=body.get("include_paths") is True
    return jsonify(job=launch_report(
        lambda progress:export_metadata(snapshot,DATA/"quick-exports",export_id,ROOT/"static",progress,
                                        title=title,include_paths=include_paths,temporary_root=TEMPORARY.folder('exports'),
                                        **sharing_options(body)),
        "Building your offline metadata explorer",IndependentReport.FROZEN_OFFLINE_EXPORT))


@app.get("/api/quick-export/<export_id>/<kind>")
def quick_download(export_id,kind):
    if not re_uuid(export_id) or kind not in ("html","zip","report"):return jsonify(error="Offline export not found"),404
    folder=DATA/"quick-exports"/export_id
    if not (folder/"export.json").is_file():return jsonify(error="Offline export not found"),404
    path=folder/{"html":"library.html","zip":"metadata-explorer.zip","report":"export.json"}[kind]
    if not path.is_file():return jsonify(error="Offline export not found"),404
    return send_file(path,as_attachment=True)


def save_storage(audit):
    folder=DATA/"storage"/audit["id"]
    folder.mkdir(parents=True,exist_ok=True)
    atomic_write(folder/"audit.json",json.dumps(audit,ensure_ascii=False))
    summary={key:audit[key] for key in ("id","created","policy_hint","file_locations","totals")}
    summary["source_report"]=audit.get("source_report")
    save_json(folder/"summary.json",summary)


def load_storage(audit_id):
    if not re_uuid(audit_id):raise ValueError("Unknown storage audit")
    path=DATA/"storage"/audit_id/"audit.json"
    if not path.is_file():raise ValueError("Storage audit is unavailable")
    return json.loads(path.read_text(encoding="utf-8"))


@app.get("/api/storage")
def storage_info():
    reports=[]
    for path in (DATA/"storage").glob("*/summary.json"):
        try:reports.append(json.loads(path.read_text(encoding="utf-8")))
        except (OSError,ValueError):continue
    return jsonify(suggestions=discover_cloud_roots(),reports=sorted(reports,key=lambda row:row["created"],reverse=True)[:20])


@app.post("/api/storage/scan")
def start_storage():
    body=request.get_json() or {}
    roots=deepcopy(body.get("roots",[]))
    policy=body.get("policy","unknown")
    report_id=str(body.get("source_report") or "")
    if report_id and not re_uuid(report_id):raise ValueError("Unknown source report")
    audit_id=uuid4().hex
    def work(progress):
        paths=DATA/"analyzers"/report_id/"track-paths.json" if report_id else None
        if paths and not paths.is_file():raise ValueError("This source report has no track-path index. Capture it again, or choose folder comparison without a source report.")
        track_paths=json.loads(paths.read_text(encoding="utf-8")) if paths and paths.is_file() else []
        audit=scan_storage(roots,progress,policy,track_paths)
        audit.update(id=audit_id,source_report=report_id or None)
        if track_paths and not audit["matched_database_tracks"]:
            audit["warnings"].append("No database paths matched these folders. Set recorded-prefix mappings if this copy uses different drive paths.")
            audit["warning_count"]+=1
        save_storage(audit)
        return {"id":audit_id,"totals":audit["totals"]}
    return jsonify(job=launch(work,"Comparing local and cloud-visible folders without reading audio",read_only=True))


@app.get("/api/storage/<audit_id>")
def storage_details(audit_id):
    audit=load_storage(audit_id)
    rows=audit["groups"]
    if request.args.get("scope")=="cloud_local":rows=[row for row in rows if row["cloud_local"]]
    offset=max(0,int(request.args.get("offset",0)))
    from result_order import ordered
    rows=ordered(rows,request.args.get('sort',''),request.args.get('direction','asc'),('physical_files','id'))
    return jsonify(sort_scope='collection',**{key:value for key,value in audit.items() if key!="groups"},groups=rows[offset:offset+30],group_total=len(rows),offset=offset)


@app.get("/api/storage/<audit_id>/report")
def storage_report(audit_id):
    if not re_uuid(audit_id):return jsonify(error="Report not found"),404
    path=DATA/"storage"/audit_id/"audit.json"
    if not path.is_file():return jsonify(error="Report not found"),404
    return send_file(path,as_attachment=True,download_name="cloud-local-storage-report.json")


@app.post("/api/storage/<audit_id>/verify")
def verify_storage(audit_id):
    if not re_uuid(audit_id):raise ValueError("Unknown storage audit")
    group=str((request.get_json() or {}).get("group",""))
    def work(progress):
        audit=load_storage(audit_id)
        result=verify_group(audit,group,progress)
        save_storage(audit)
        return result
    return jsonify(job=launch(work,"Verifying explicitly selected local file bytes",read_only=True))


@app.post("/api/example")
def example():
    metadata=configured_example()
    if not metadata:
        raise ValueError("The example catalog is unavailable. Import a backup and XML.")
    return jsonify(job=launch(lambda p:load_session(metadata,"october",p),"Loading the configured local example"))


@app.get("/api/tasks")
def active_tasks():
    """Running jobs, so a reloaded page can follow the ones it started. The page asks with ``?active=1``;
    finished jobs are never listed. Answered while the app is stopping, like the status of one job."""
    from file_health import local_request
    local=local_request()
    with lock:
        prune_tasks()
        rows=[{'id':identity,'status':task['status'],'progress':task.get('progress',0),
               'cancel_requested':task.get('cancel_requested',False)}
              for identity,task in tasks.items() if task['status']=='running' and (local or not task.get('_local_only'))]
    response=jsonify(tasks=rows)
    response.headers['Cache-Control']='no-store'
    return response


@app.get("/api/tasks/<job>")
def task(job):
    with lock:
        prune_tasks()
        if job not in tasks:
            return jsonify(error="Task not found or expired; completed reports and exports remain saved"),404
        if tasks[job].get('_local_only'):
            from file_health import local_request
            if not local_request():return jsonify(error="Open this task on the computer running Library Workbench."),403
        value={k:v for k,v in tasks[job].items() if not k.startswith('_')}
        value.update(storage_errors.fields(value.get('message'),'message'))
        held=waiting(job) if value.get('status')=='running' else None
        if held:value.update(held,message='Waiting for: '+held['waiting_for'])
        if 'cloud_progress' in value:
            from file_health import local_request
            if not local_request():value.pop('cloud_progress')
        response=jsonify(value)
        response.headers['Cache-Control']='no-store'
        return response


@app.post('/api/tasks/<job>/cancel')
def cancel_task(job):
    with lock:
        prune_tasks()
        if job not in tasks:return jsonify(error='Task not found'),404
        if tasks[job].get('_local_only'):
            from file_health import local_request
            if not local_request():return jsonify(error="Open this task on the computer running Library Workbench."),403
        control=task_controls.get(job)
        withdrawn=False
        if control and tasks[job]['status']=='running':
            control.cancel()
            tasks[job]['cancel_requested']=True
            # A job that has not started is taken out of its pool, so it ends now and not
            # when the job ahead of it finishes.
            future=tasks[job].get('_future')
            if tasks[job].get('_waiting') and future is not None and future.cancel():
                withdrawn=True
                tasks[job].update(status='cancelled',message='Operation cancelled before it started')
                finished=tasks[job].get('_on_finished')
    if withdrawn:conclude(job,finished)
    with lock:
        if job not in tasks:return jsonify(status='cancelled',cancel_requested=True,message='Operation cancelled before it started')
        return jsonify(status=tasks[job]['status'],cancel_requested=tasks[job].get('cancel_requested',False),
                       message='Operation cancelled before it started' if withdrawn else
                               'Cancellation takes effect at the next safe checkpoint; completed outputs are kept')


def media_evidence(session,row):
    matches=(session.get("inventory") or {}).get("matches",{})
    check=session.get("media_verifications",{}).get(row["id"])
    return {**row,"evidence":{**row["evidence"],
            "files_found_both":all(matches.get(i,{}).get("status")=="found" for i in (row["a"],row["b"])),
            "content_hash_agrees":bool(check and check["same_file_bytes"]),
            "content_hash_differs":bool(check and not check["same_file_bytes"])}}


def duration_in_range(value,minimum,maximum):
    return minimum==0 and maximum==float('inf') if value is None else minimum<=value<=maximum


def in_scope(session,row,values,include_evidence=True):
    cat=session["catalog"]
    track=cat.tracks[row["keeper"]]
    try:
        minimum=float(values.get("min") or 0)*60
        maximum=float(values["max"])*60 if values.get("max") else float("inf")
    except ValueError:
        raise ValueError("Enter valid track lengths")
    if minimum<0 or maximum<minimum:raise ValueError("Invalid length range")
    if not duration_in_range(track["duration_seconds"],minimum,maximum):return False
    if values.get("cohort")=="xml" and not all(cat.tracks[i]["october_xml"] for i in (row["a"],row["b"])):return False
    cue=cat.cue_summary(track["track_id"])
    feature=values.get("feature","all")
    tests={"all":True,"only_auto":cue["total"]>0 and cue["other"]==0,"mixed":cue["other"]>0 and cue["auto"]>0,
           "full_manual":cue["other"]>0 and cue["auto"]==0,"rated":track["rating"]>0,
           "unplayed":cue["total"]==0 and (track["play_count"] or 0)==0}
    if feature not in tests:raise ValueError("Unknown cue selector")
    if not tests[feature]:return False
    for field in ("album","artist","genre","label"):
        value=str(values.get(field,"")).strip().casefold()
        if value and value not in str(track.get(field,"")).casefold():return False
    extension=str(values.get("format","")).lower()
    if extension and extension!=Path((track.get("current_path") or "").replace("\\","/")).suffix.lower().lstrip("."):return False
    for name,field,scale in (("bpm_min","bpm",1),("bpm_max","bpm",-1),("bitrate_min","bitrate",1)):
        value=values.get(name)
        if value not in (None,""):
            try:bound=float(value)
            except ValueError:raise ValueError("Enter numeric BPM and bitrate limits")
            actual=track.get(field)
            if actual is None or scale*actual<scale*bound:return False
    playlist=values.get("playlist")
    if playlist and playlist not in track.get("playlist_ids",[]):return False
    available=values.get("availability")
    if available:
        status=(session.get("inventory") or {}).get("matches",{}).get(track["track_id"],{}).get("status","unverified")
        if status!=available:return False
    requested=values.get("evidence","")
    requested=requested.split(",") if isinstance(requested,str) else requested
    if include_evidence and any(key and not row["evidence"].get(key,False) for key in requested):
        return False
    raw_query=values.get("q","")
    library_id=library_id_query(raw_query)
    if library_id is not None:
        return library_id in (row["a"],row["b"])
    query=str(raw_query).casefold()
    return not query or query in (row["title"]+" "+row["artist"]+" "+row["id"]).casefold()


@app.get("/api/pairs")
def pairs():
    from pair_query import page
    return jsonify(page(current(),request.args,in_scope,media_evidence))


def session_catalog_rows(session, rows):
    saved=Store(DATA/'workbench-sidecar.sqlite3')
    catalog=catalog_ids_for_tracks(saved, 'session:'+session['id'], [row['track_id'] for row in rows])
    return [{**row, 'catalog_ids': catalog.get(row['track_id'], {})} for row in rows]


@app.get("/api/pair/<pair_id>")
def detail(pair_id):
    session=current()
    if pair_id not in session["catalog"].pairs:
        return jsonify(error="Pair not found"),404
    value=session["catalog"].detail(pair_id)
    value["tracks"]=session_catalog_rows(session, value["tracks"])
    value["group_note"]=session.get("held_pairs",{}).get(pair_id)
    value["media_verification"]=session.get("media_verifications",{}).get(pair_id)
    value["staged_result"]=staged_result(session,pair_id)
    return jsonify(**value,decision=session["decisions"].get(pair_id))


def file_proof(session,pair_id):
    """The proof that a pair's two files hold the same audio, from Verify local file bytes, else None (#255).

    Only a comparison of each entry's own file, found by its recorded path, counts: its kind is
    ``identical_bytes`` for two files, or ``same_file`` when both entries' paths lead to one file.
    The proof names that kind, the shared SHA-256 and the files read.
    """
    check=(session.get("media_verifications") or {}).get(pair_id) or {}
    digests=set((check.get("sha256") or {}).values())
    if check.get("same_file_bytes") is not True or len(digests)!=1 or check.get("proof_kind") not in PROOF_KINDS:
        return None
    return {"kind":check["proof_kind"],"sha256":digests.pop(),"paths":list(check.get("paths") or [])}


def sync_staged_proofs(session,pairs=None):
    """Keep each staged merge's grid proof in step with the latest byte comparison of its pair (#255).

    A merge whose grid box was unticked keeps the keeper's grid. Each change is logged, and changes
    the decisions, so the workspace revision changes with it.
    """
    for pair_id,choice in list(session["decisions"].items()):
        if (pairs is not None and pair_id not in pairs) or choice.get("action")!="merge" or choice.get("grid")=="keeper":
            continue
        proof=file_proof(session,pair_id)
        if proof and choice.get("file_proof")!=proof:
            session["decisions"][pair_id]={**choice,"grid":"donor","file_proof":proof}
            log(session,"Beat grid proof stored in the staged merge "+pair_id)
        elif not proof and "file_proof" in choice:
            session["decisions"][pair_id]={key:value for key,value in choice.items() if key not in ("file_proof","grid")}
            log(session,"Beat grid proof removed from the staged merge "+pair_id)


def record_verification(session,pair_id,result):
    """Save a byte comparison; the inspector and any staged merge of the pair then use the same proof."""
    session.setdefault("media_verifications",{})[pair_id]=result
    refresh_file_proofs(session,[pair_id])
    sync_staged_proofs(session,[pair_id])


def clear_verifications(session):
    """A new media scan drops every byte comparison, and with them every staged grid proof."""
    previous=list(session.get("media_verifications") or {})
    session["media_verifications"]={}
    refresh_file_proofs(session,previous)
    sync_staged_proofs(session)


def refresh_file_proofs(session,pairs=None):
    """Give the catalog the byte comparisons that proved files identical, and describe those pairs again."""
    catalog=session["catalog"]
    catalog.file_proofs={pair:proof for pair in session.get("media_verifications") or {} if (proof:=file_proof(session,pair))}
    for pair in (catalog.pairs if pairs is None else pairs):
        if pair in catalog.pairs and pair in catalog.descriptions:
            catalog.descriptions[pair]=catalog.describe(catalog.pairs[pair])


def staged_result(session,pair_id):
    """The accumulated merge result of a staged pair's keeper, with the rules that decided its values (#255)."""
    choice=session["decisions"].get(pair_id)
    if not choice or choice.get("action")!="merge":return None
    chain={i:d for i,d in session["decisions"].items() if d.get("action")=="merge" and d.get("keeper")==choice["keeper"]}
    try:
        _,results=decision_map(session["catalog"],chain)
    except ValueError:
        return None
    result=results.get(choice["keeper"])
    if not result:return None
    return {"keeper":choice["keeper"],"donors":result.get("donors",[]),"rating":result["rating"],
            "grid":result["grid"],"decided":result["decided"],"warnings":result["warnings"]}


OTHER_OWNER_HOLD="Track {track} belongs to another computer's library. Retiring it removes it there too after the next sync. Choose Retire anyway to stage it, or keep that track."


def stage(session,pair_id,choice,group_state=None):
    cat=session["catalog"]
    if pair_id not in cat.pairs:
        raise ValueError("Pair does not exist")
    if choice["action"] not in ("merge","skip","undo"):
        raise ValueError("Unknown decision")
    if choice["action"]=="undo":
        session["decisions"].pop(pair_id,None)
        # Re-evaluate the remaining group on the next staging action.
        return
    if choice["action"]=="merge":
        check_merge_rules(choice)
        keeper=choice.get("keeper") or cat.preferred(cat.pairs[pair_id])[0]
        pair=cat.pairs[pair_id]
        # The byte comparison behind a carried grid comes from this workspace, never from the request (#255).
        choice={key:value for key,value in choice.items() if key!="file_proof"}
        proof=file_proof(session,pair_id)
        if proof and choice.get("grid","donor")=="donor":
            choice.update(grid="donor",file_proof=proof)
        if keeper not in (pair["a"],pair["b"]):raise ValueError("Unknown keeper")
        donor=pair["b"] if keeper==pair["a"] else pair["a"]
        if group_state is None:
            prior={i:d for i,d in session["decisions"].items() if i!=pair_id}
            mapping,results=decision_map(cat,prior)
        else:
            mapping,results=group_state
        if keeper in mapping or donor in mapping or donor in results:
            raise ValueError("This sibling already has another keeper. Undo the overlapping decision first.")
        result=cat.merge(pair,keeper,accumulated=results.get(keeper),**merge_options(choice,cat,pair_id))
        held=next((c for c in result["conflicts"] if c["type"]=="sampler_slot"),None)
        if held:
            raise ValueError("A Sampler slot uses track "+held["track"]+". Keep that track, or leave this pair unmerged.")
        other=next((c for c in result["conflicts"] if c["type"]=="other_owner"),None)
        if other and not choice.get("retire_other_owner"):
            # #254: removing a synced entry removes it on the computer that owns it too.
            from user_message import UserMessage
            raise UserMessage(OTHER_OWNER_HOLD,track=other["track"])
        result["conflicts"]=[c for c in result["conflicts"] if c["type"]!="other_owner"]
        if result["conflicts"]:
            raise ValueError("Review the remaining cue or rating conflict before staging this merge")
        choice={**choice,"keeper":keeper}
        mapping[donor]=keeper
        result["donors"]=[*results.get(keeper,{}).get("donors",[]),donor]
        results[keeper]=result
    session["held_pairs"].pop(pair_id,None)
    session["decisions"][pair_id]=choice


@app.post("/api/decision")
@atomic_workspace
def decide():
    body=request.get_json()
    with lock:
        session=current()
        stage(session,body["pair"],body)
        log(session,body["action"].capitalize()+" · "+session["catalog"].descriptions[body["pair"]]["title"])
        return jsonify(session=summary(session))


@app.post("/api/bulk")
@atomic_workspace
def bulk():
    body=request.get_json()
    if body.get("mode") not in ("ready","auto"):
        raise ValueError("Choose ready pairs or automatic cue differences")
    with lock:
        session=current()
        count=blocked=covered=0
        batch_ids=[]
        previous_held=dict(session.get("held_pairs",{}))
        group_state=decision_map(session["catalog"],session["decisions"])
        field={"newest":"date_added","last_played":"last_played","play_count":"play_count"}[session["policy"]]
        def ranking(item):
            t=session["catalog"].tracks[item[1]["keeper"]]
            return (bool(session["catalog"].cue_summary(t["track_id"])["other"]),
                    (t.get(field) or 0) if field=="play_count" else str(t.get(field) or ""),
                    bool(t["october_xml"]),bool(t["rating"]),-int(t["track_id"]) if t["track_id"].isdigit() else 0)
        for i,r in sorted(session["catalog"].descriptions.items(),key=ranking,reverse=True):
            r=media_evidence(session,r)
            if r["category"]!=body["mode"] or i in session["decisions"] or not in_scope(session,r,body):
                continue
            mapping,_=group_state
            if mapping.get(r["a"],r["a"])==mapping.get(r["b"],r["b"]):
                covered+=1
                continue
            try:
                stage(session,i,{"action":"merge","keeper":r["keeper"],"prefer_auto":body["mode"]=="auto","prefer_rating":False},group_state)
                count+=1
                batch_ids.append(i)
            except ValueError as error:
                blocked+=1
                session["held_pairs"][i]=str(error)
        session["last_batch"]=batch_ids
        session.setdefault("batches",[]).append({"decisions":batch_ids,"previous_held":previous_held})
        log(session,f"Batch staged {count:,} {body['mode']} merges; {covered:,} comparisons already covered; {blocked:,} group choices held for review")
        return jsonify(session=summary(session),count=count,blocked=blocked,covered=covered)


@app.post("/api/bulk/undo")
@atomic_workspace
def undo_batch():
    with lock:
        session=current()
        count=0
        batch=session.get("batches",[]).pop() if session.get("batches") else session.get("last_batch",[])
        previous_decisions={}
        if isinstance(batch,dict):
            session["held_pairs"]=batch["previous_held"]
            previous_decisions=batch.get('previous_decisions',{})
            batch=batch["decisions"]
        for i in batch:
            if i in session["decisions"]:
                session["decisions"].pop(i)
                count+=1
        session['decisions'].update(previous_decisions)
        session["last_batch"]=session["batches"][-1]["decisions"] if session.get("batches") and isinstance(session["batches"][-1],dict) else []
        log(session,f"Undid the last batch of {count:,} decisions")
        return jsonify(session=summary(session),count=count)


@app.get("/api/merges/xml-only-cues")
def xml_only_cue_merge_count():
    """Count the staged merges a native backup export refuses, with a few keeper titles."""
    from export_verification import keeper_titles,xml_only_cue_merges
    with lock:
        session=current()
        found=xml_only_cue_merges(session["catalog"],session["decisions"])
        return jsonify(count=len(found["pairs"]),keepers=len(found["keepers"]),titles=keeper_titles(session["catalog"],found["keepers"],5))


@app.post("/api/merges/undo")
@atomic_workspace
def undo_merges():
    """Unstage the merges that carry XML-only cues, or the listed staged merges, with one state write."""
    from export_verification import xml_only_cue_merges
    body=request.get_json(silent=True)
    selection,listed=(body.get("selection"),body.get("pairs")) if isinstance(body,dict) else (None,None)
    if (selection is None)==(listed is None) or selection not in (None,"xml_only_cues") or not (listed is None or isinstance(listed,list) and all(isinstance(i,str) for i in listed)):
        raise ValueError("Choose the merges with XML-only cues or a list of pair IDs to unstage")
    with lock:
        session=current()
        decisions=session["decisions"]
        wanted=xml_only_cue_merges(session["catalog"],decisions)["pairs"] if listed is None else list(dict.fromkeys(listed))
        staged=[i for i in wanted if decisions.get(i,{}).get("action")=="merge"]
        for i in staged:decisions.pop(i)
        missing=len(wanted)-len(staged)
        if staged:
            counted=lambda number,noun:f"{number:,} {noun}{'' if number==1 else 's'}"
            text="Unstaged "+counted(len(staged),"merge")+" with XML-only cues" if listed is None else "Unstaged "+counted(len(staged),"selected merge")
            # The only write of the request: one activity entry saves the whole state.
            log(session,text+("; "+counted(missing,"listed pair")+" had no staged merge" if missing else ""))
        return jsonify(session=summary(session),count=len(staged),not_staged=missing)


@app.get("/api/merges/carried-grids")
def carried_grid_merge_count():
    """Count the staged merges that carry a donor's beat grid, which a native export refuses (#255)."""
    from export_verification import carried_grid_merges,keeper_titles
    with lock:
        session=current()
        found=carried_grid_merges(session["catalog"],session["decisions"])
        return jsonify(count=len(found["pairs"]),keepers=len(found["keepers"]),titles=keeper_titles(session["catalog"],found["keepers"],5))


@app.post("/api/merges/keep-grid")
@atomic_workspace
def keep_keeper_grids():
    """Let every staged merge that carries a donor's beat grid keep the keeper's grid instead, with one state write."""
    from export_verification import carried_grid_merges
    body=request.get_json(silent=True)
    if body!={"selection":"carried_grids"}:
        raise ValueError("Choose the merges that carry a donor's beat grid")
    with lock:
        session=current()
        pairs=carried_grid_merges(session["catalog"],session["decisions"])["pairs"]
        for pair in pairs:
            choice=session["decisions"][pair]
            session["decisions"][pair]={**{key:value for key,value in choice.items() if key!="file_proof"},"grid":"keeper"}
        if pairs:
            log(session,f"Kept the keeper's beat grid in {len(pairs):,} staged merge"+("" if len(pairs)==1 else "s"))
        return jsonify(session=summary(session),count=len(pairs))


@app.post("/api/policy")
def policy():
    body=request.get_json(silent=True)
    body=body if isinstance(body,dict) else {}
    session=current()
    value=body.get("policy",session["policy"] if "cloud_first_keeper" in body else None)
    if value not in ("newest","last_played","play_count"):
        raise ValueError("Unknown keeper preference")
    # Suggest the cloud twin created first as the keeper (#263); on unless turned off.
    cloud_first=body.get("cloud_first_keeper",session.get("cloud_first_keeper",True) is not False)
    if not isinstance(cloud_first,bool):
        raise ValueError("Unknown keeper preference")
    def change(progress):
        with lock, transaction(session):
            changed_policy=session["policy"]!=value
            session["policy"]=value
            session["cloud_first_keeper"]=cloud_first
            session["catalog"].policy=value
            session["catalog"].cloud_first=cloud_first
            session["catalog"].refresh_counts()
            if changed_policy or "cloud_first_keeper" not in body:
                log(session,"Keeper tie-breaker changed to "+value)
            if "cloud_first_keeper" in body:
                log(session,"Cloud entry created first suggested as keeper: "+("on" if cloud_first else "off"))
        return {"session":session["id"]}
    return jsonify(job=launch(change,"Updating keeper suggestions"))



def reference_catalog(session):
    from workbench_store import Store
    catalog=copy(session["catalog"])
    catalog.metadata=deepcopy(catalog.metadata)
    catalog.metadata['export_target']=session.get('export_target','auto')
    catalog.metadata['_audio_access_mappings']=Store(DATA/'workbench-sidecar.sqlite3').setting('audio_paths:session:'+session['id'],[])
    return catalog


@app.post("/api/export-target")
@atomic_workspace
def export_target():
    from export_references import target_info
    session=current()
    body=request.get_json(silent=True)
    if not isinstance(body,dict):raise ValueError('Choose an export target.')
    selected=body.get('target')
    target_info(session['catalog'],selected)
    session['export_target']=selected
    log(session,'Export reference target: '+selected)
    return jsonify(session=summary(session))


@app.post("/api/relocation")
@atomic_workspace
def relocation():
    from urllib.parse import urlsplit
    body=request.get_json()
    i=body.get("track_id")
    uri=(body.get("uri") or "").strip()
    session=current()
    if i not in session["catalog"].tracks:
        raise ValueError("Unknown track")
    if uri and (urlsplit(uri).scheme!="file" or not urlsplit(uri).path):
        raise ValueError("Enter a file URI such as file://localhost/D:/Music/track.mp3")
    if uri:
        from export_references import relocation_conflict,validate_relocations
        conflict=relocation_conflict(session["catalog"],i,uri)
        if conflict:raise conflict
        validate_relocations(reference_catalog(session),{i:uri})
        session["relocations"][i]=uri
    else:
        session["relocations"].pop(i,None)
    log(session,("Staged reference for " if uri else "Cleared reference for ")+session["catalog"].tracks[i]["title"])
    return jsonify(session=summary(session))


@app.get("/api/report")
def report():
    session=current()
    mapping,results=decision_map(session["catalog"],session["decisions"])
    payload={**summary(session),"decisions":session["decisions"],"reference_edits":session["relocations"],
             "merge_map":mapping,"cue_changes":{i:r["changes"] for i,r in results.items()},
             "format":"Offline review plan v1","native_backup_writer":"Native ZIP export requires an isolated restore test on the selected Windows/macOS target"}
    return app.response_class(json.dumps(payload,ensure_ascii=False,indent=2),mimetype="application/json",
                              headers={"Content-Disposition":'attachment; filename="library-review-report.json"'})


@app.post("/api/export")
def export():
    kind=(request.get_json(silent=True) or {}).get("format","xml")
    if kind not in ("xml","zip","pair"):
        raise ValueError("Unknown export format")
    with lock:
        session=current()
        if not session.get("backup_acknowledged"):
            raise ValueError("Keep a separate, untouched rekordbox Backup Library backup before transforming files, then acknowledge it on Prepare export.")
        catalog=reference_catalog(session)
        if kind in ("zip","pair") and str(catalog.metadata.get("version","")).split(".")[0]!="7":
            raise ValueError("Native ZIP generation is currently available for v7 inputs only. Older libraries can be inspected with Source analyzer; native round-trip validation for v6 is pending.")
        stale_contents=kind in ("zip","pair") and require_contents(session["metadata"])
        check_inputs(catalog.metadata)
        if stale_contents:
            # A workspace saved by 1.3.19 to 1.3.22 can record a present contents.xml as missing (#204).
            # It is corrected only now that the archive that has it is known to be the analysed one.
            session["metadata"]["backup_parts"]["contents_xml"]=True
            catalog.metadata["backup_parts"]=deepcopy(session["metadata"]["backup_parts"])
            persist(session)
        from lab_routes import workspace_overrides
        from workbench_store import Store
        from workspace_safety import revision,WorkspaceConflict
        edits=Store(DATA/'workbench-sidecar.sqlite3').edit_state('session:'+session['id'],history=True)
        if request.headers.get('X-Workbench-Revision')!=revision(session,DATA,edits['edit_revision']):
            raise WorkspaceConflict('Staged metadata changed. Reload and review the export again.')
        catalog.metadata['field_overrides']=workspace_overrides(DATA,session,edits['overrides'])
        decisions=deepcopy(session["decisions"])
        relocations=dict(session["relocations"])
        from export_references import validate_export
        from export_verification import require_native_merge_cues
        retired, merge_results = decision_map(catalog, decisions)
        require_native_merge_cues(catalog, merge_results, kind)
        validate_export(catalog,relocations,kind,retired)
        snapshot=deepcopy(summary(session,edits))
        snapshot['metadata_overrides']=deepcopy(catalog.metadata['field_overrides'])
        snapshot['revision']=revision(session,DATA,edits['edit_revision'])
        snapshot['metadata_edit_revision']=edits['edit_revision']
        snapshot['metadata_override_evidence']=edits['overrides']
        snapshot['metadata_edit_history']=edits['history']
    export_id=uuid4().hex
    def work(progress):
        result=prepare_export(catalog,decisions,relocations,snapshot,DATA/"exports",export_id,kind,progress,temporary_root=TEMPORARY.folder('exports'))
        log(session,f"Exported {('XML + ZIP' if kind=='pair' else kind.upper())} with {result['merges']:,} staged merges")
        return result
    return jsonify(job=launch(work,EXPORT_TITLES[kind]))


@app.post("/api/backup/acknowledge")
@atomic_workspace
def acknowledge_backup():
    session=current()
    confirmed=(request.get_json() or {}).get("confirmed") is True
    session["backup_acknowledged"]=datetime.now(timezone.utc).isoformat() if confirmed else None
    log(session,"Separate untouched backup acknowledged" if confirmed else "Backup acknowledgement cleared")
    return jsonify(session=summary(session))


@app.get("/api/download/<export_id>")
@app.get("/api/download/<export_id>/<kind>")
def download(export_id,kind="xml"):
    if not re_uuid(export_id) or kind not in ("xml","zip","report"):
        return jsonify(error="Export not found"),404
    file=DATA/"exports"/export_id/({"xml":"edited-collection.xml","zip":"edited-library.zip","report":"report.json"}[kind])
    return send_file(file,as_attachment=True)


def re_uuid(value):
    return len(value)==32 and all(c in "0123456789abcdef" for c in value)


@app.post("/api/import")
def start_import():
    body=request.get_json()
    if not isinstance(body,dict):raise ValueError('Choose one ZIP library backup and one XML collection')
    for key,ext in (("zip",".zip"),("xml",".xml")):
        if not str(body.get(key,"")).lower().endswith(ext):
            raise ValueError("Choose one ZIP library backup and one XML collection")
    target=str(body.get('resume_session') or '')
    if target:resume_state(target)
    import ntpath
    names={key:ntpath.basename(str(body[key]).replace('/','\\')) for key in ('zip','xml')}
    try:
        if any('\x00' in name for name in names.values()):raise UnicodeError()
        for name in names.values():name.encode('utf-8')
    except UnicodeError:raise ValueError('Filenames must contain valid Unicode without null characters') from None
    sid=uuid4().hex
    folder=TEMPORARY.folder(sid)
    # Upload bytes always use fixed session paths; these names are display metadata.
    info={**names,'resume_session':target}
    (folder/"upload.json").write_text(json.dumps(info,ensure_ascii=False),encoding="utf-8")
    return jsonify(session=sid)


@app.post("/api/import/local")
def import_local():
    body=request.get_json() or {};paths=select_inputs(body)
    target=str(body.get('resume_session') or '')
    if target:resume_state(target)
    sid=uuid4().hex
    folder=DATA/sid
    inputs={"zip_path":str(paths["zip"]),"xml_path":str(paths["xml"])}
    inputs["input_fingerprints"]=fingerprint_inputs(inputs)
    def work(progress):
        check_inputs(inputs)
        if target:return reattach_inputs(target,paths,progress,'linked')
        from import_artifacts import new_workspace
        inputs['input_fingerprints']=fingerprint_inputs(inputs,content=True,progress=progress)
        with new_workspace(folder,app.logger):
            metadata=analyze(paths["zip"],paths["xml"],folder,progress,scratch=TEMPORARY.folder(sid))
            metadata.update(inputs,import_mode="linked")
            check_inputs(metadata)
            return load_session(metadata,sid,progress)
    return jsonify(job=launch(work,"Analyzing existing files without copying",committed_on_return=not target),session=sid)


@app.put("/api/upload/<sid>/<kind>")
def upload(sid,kind):
    if not re_uuid(sid) or kind not in ("zip","xml"):
        raise ValueError("Unknown upload")
    from upload_recovery import receive
    done=receive(TEMPORARY,sid,kind,request.stream,request.content_length,shutdown.requested.is_set)
    return jsonify(bytes=done)


@app.get('/api/import/<sid>')
def upload_status(sid):
    if not re_uuid(sid):raise ValueError('Unknown import')
    folder=TEMPORARY.path/sid;path=folder/'upload.json'
    if folder.is_symlink() or folder.is_junction() or not path.is_file():
        raise ValueError('This upload session is unavailable. Start a new import.')
    info=json.loads(path.read_text(encoding='utf-8'))
    files={}
    for kind in ('zip','xml'):
        name=info.get(kind,'')
        if not name or '/' in name or '\\' in name:raise ValueError('Invalid upload session')
        candidate=folder/name
        files[kind]={'complete':candidate.is_file() and not candidate.is_symlink(),
                     'bytes':candidate.stat().st_size if candidate.is_file() else 0}
    return jsonify(session=sid,files=files)

@app.post("/api/import/<sid>/analyze")
def run_import(sid):
    if not re_uuid(sid):
        raise ValueError("Unknown import")
    folder=TEMPORARY.path/sid
    if folder.is_symlink() or folder.is_junction() or not (folder/'upload.json').is_file():
        raise ValueError('This upload session is unavailable. Start a new import.')
    info=json.loads((folder/"upload.json").read_text(encoding="utf-8"))
    backup,xml=folder/info["zip"],folder/info["xml"]
    if not backup.exists() or not xml.exists():
        raise ValueError("Finish uploading both files first")
    def work(progress):
        if info.get('resume_session'):return reattach_inputs(info['resume_session'],{'zip':backup,'xml':xml},progress,'uploaded')
        stamps=fingerprint_inputs({"zip_path":str(backup),"xml_path":str(xml)},content=True,progress=progress)
        from import_artifacts import new_workspace
        with new_workspace(DATA/sid,app.logger) as saved:
            metadata=analyze(backup,xml,saved,progress,scratch=TEMPORARY.folder(sid))
            metadata.update(input_fingerprints=stamps,import_mode="uploaded")
            check_inputs(metadata)
            return load_session(metadata,sid,progress)
    with lock:
        for task in tasks.values():
            if task.get('import_session')==sid and task['status'] in ('running','complete'):
                if task['status']=='complete' and active!=(task.get('result') or {}).get('session'):
                    raise ValueError('This import already completed. Resume it from Saved workspaces to make it active again.')
                return jsonify(job=task['id'])
        job=launch(work,"Analyzing the imported pair",committed_on_return=not info.get("resume_session"))
        tasks[job]['import_session']=sid
    return jsonify(job=job)


def resume_state(sid):
    if sid!='october' and not re_uuid(sid):raise ValueError('Choose a saved workspace')
    path=DATA/sid/'state.json'
    if not path.is_file():raise ValueError('Saved workspace not found')
    return json.loads(path.read_text(encoding='utf-8'))


def reattach_inputs(sid,paths,progress,mode):
    saved=resume_state(sid);metadata=data_folder.workspace_metadata(DATA,sid,saved['metadata'])
    if not metadata.get('pair_signature'):raise ValueError('This older workspace has no input identity. Restore its recorded paths once to upgrade it, or start a new workspace.')
    if not Path(metadata['source']).is_file():raise ValueError('Saved review metadata is unavailable; import as a new workspace')
    inputs={'zip_path':str(paths['zip']),'xml_path':str(paths['xml'])};inputs['input_fingerprints']=fingerprint_inputs(inputs,content=True,progress=progress)
    progress(5,'Verifying the selected originals before restoring saved decisions')
    identity=pair_signature(paths['zip'],paths['xml'])
    check_inputs(inputs)
    if identity!=metadata['pair_signature']:raise ValueError('These files differ from the saved workspace. Select the matching original XML/ZIP pair; saved decisions were kept unchanged.')
    for kind,stamp in metadata.get('input_fingerprints',{}).items():
        if stamp.get('sha256') and stamp['sha256']!=inputs['input_fingerprints'][kind]['sha256']:
            raise ValueError('These original file bytes differ from the saved workspace. Saved decisions were kept unchanged.')
    metadata.update(inputs,import_mode=mode)
    return load_session(metadata,sid,progress)


@app.get("/api/statistics")
def statistics():
    session=current()
    try:
        minimum=float(request.args.get("min","0"))*60
        maximum=float(request.args["max"])*60 if request.args.get("max") else float("inf")
    except ValueError:
        raise ValueError("Enter track lengths in minutes")
    if minimum<0 or maximum<minimum:
        raise ValueError("Maximum length must be at least the minimum")
    cohort=request.args.get("cohort","all")
    if cohort not in ("all","xml"):
        raise ValueError("Unknown statistics scope")
    tracks=[t for t in session["catalog"].tracks.values()
            if duration_in_range(t["duration_seconds"],minimum,maximum) and (cohort=="all" or t["october_xml"])]
    from metadata_sidecars import select as select_sidecars
    tracks,sidecars=select_sidecars(tracks,request.args.get('hide_metadata_sidecars',False))
    from cloud_analysis import context,select_with_evidence
    from collection_storage import recorded_storage
    selected,cloud=select_with_evidence(tracks,request.args.get('provider','all'),context(sys.modules[__name__],'workspace'))
    tracks=[track for track,_ in selected]
    storage=recorded_storage(selected)
    storage['observed']={'state':'workspace'}
    counters={"total":len(tracks),"analysed":0,"rated":0,"full_manual":0,"mixed":0,"only_auto":0,"no_cues_no_plays":0,"no_cues":0}
    counters.update(dropbox_paths=cloud['selected_counts']['dropbox'],google_drive_paths=cloud['selected_counts']['google_drive'])
    bins=[(30,"< 30 sec"),(60,"30–60 sec"),(180,"1–3 min"),(300,"3–5 min"),(600,"5–10 min"),
          (1800,"10–30 min"),(3600,"30–60 min"),(float("inf"),"> 60 min")]
    hist=[0]*len(bins)
    for t in tracks:
        cues=session["catalog"].cue_summary(t["track_id"])
        counters["analysed"]+=bool(t.get("analysed",t["grid_sha256"]))
        counters["rated"]+=t["rating"]>0
        counters["full_manual"]+=cues["other"]>0 and cues["auto"]==0
        counters["mixed"]+=cues["other"]>0 and cues["auto"]>0
        counters["only_auto"]+=cues["total"]>0 and cues["other"]==0
        counters["no_cues"]+=cues["total"]==0
        counters["no_cues_no_plays"]+=cues["total"]==0 and (t["play_count"] or 0)==0
        if t['duration_seconds'] is None:continue
        for n,(limit,_) in enumerate(bins):
            if t["duration_seconds"]<limit:
                hist[n]+=1
                break
    selected_ids={t["track_id"] for t in tracks}
    counters.update(albums=len({t.get("album","").strip().casefold() for t in tracks if t.get("album","").strip()}),
                    authors=len({t["artist"].strip().casefold() for t in tracks if t["artist"].strip()}),
                    composers=len({t.get("composer","").strip().casefold() for t in tracks if t.get("composer","").strip()}),
                    playlists=len({p for t in tracks for p in t.get("playlist_ids",[])}),
                    total_playlists=session["metadata"].get("playlist_total",0),
                    broken_xml_targets=sum(i in selected_ids for i in session["metadata"].get("broken_xml_targets",[])),
                    broken_database_links=session["metadata"].get("broken_database_links",0),
                    orphan_analysis_folders=session["metadata"].get("orphan_analysis_folders",0),
                    missing_media=None,orphan_media=None)
    from history_browser import added_years
    from chart_views import collection_charts,hide_unknown
    hide=hide_unknown(request.args.get('hide_unknown',False));additions=added_years(tracks)
    histogram=[{"label":label,"count":count} for (_,label),count in zip(bins,hist)]
    return jsonify(counters=counters,sidecars=sidecars,cloud=cloud,storage=storage,unknown_duration=sum(t['duration_seconds'] is None for t in tracks),histogram=histogram,
                   addition_dates=additions,charts=collection_charts(tracks,histogram,additions,hide),hide_unknown=hide,
                   scope=cohort,min_minutes=minimum/60,max_minutes=maximum/60 if maximum!=float("inf") else None,
                   note="Manual categories mean cues without CUE(Auto) or 1.1Bars labels. Zero play count is the saved count.")


@app.get("/api/group/details")
def group_details():
    ids=request.args.get("ids","").split(",")
    session=current()
    cat=session["catalog"]
    if not 1<=len(ids)<=100 or any(i not in cat.tracks for i in ids):
        raise ValueError("Unknown recording group")
    keeper=ids[0]
    for i in ids[1:]:keeper=cat.preferred({"a":keeper,"b":i})[0]
    tracks=[{**cat.tracks[i],"cue_summary":cat.cue_summary(i)} for i in ids]
    return jsonify(keeper=keeper,tracks=session_catalog_rows(session,tracks))


@app.post("/api/inventory/scan")
def inventory_scan():
    from file_health import local_request
    if not local_request():raise ValueError('Media searches require the local application')
    body=request.get_json(silent=True)
    if not isinstance(body,dict):raise ValueError('Provide a media search request')
    mappings=body.get("roots",[])
    advanced=body.get('advanced',False)
    if not isinstance(advanced,bool):raise ValueError('Choose a supported search mode')
    session=current()
    if body.get('workspace')!=session['id']:raise ValueError('This workspace is no longer loaded')
    def work(progress):
        if advanced:
            from audio_paths import mappings_for, signature
            from media_recovery import scan
            scope = {'scope_key': 'session:' + session['id']}
            audio_mappings = mappings_for(Store(DATA/'workbench-sidecar.sqlite3'), scope)
            result = scan(session['catalog'].tracks, mappings, progress, audio_mappings=audio_mappings)
            result['audio_mapping_revision'] = signature(audio_mappings)
        else:
            result=scan_media(session["catalog"].tracks,mappings,progress)
            result['scan_id']=uuid4().hex
        progress(99,'Saving the media search results')
        inventory_path=DATA/session["id"]/('inventory-'+uuid4().hex+'.json')
        atomic_write(inventory_path,json.dumps(result,ensure_ascii=False))
        try:
            with lock, transaction(session):
                session["inventory"]=result
                clear_verifications(session)
                session["inventory_path"]=str(inventory_path)
                log(session,f"Indexed {result['file_count']:,} media files in selected roots")
        except Exception:
            inventory_path.unlink(missing_ok=True)
            raise
        return {"counts":result["counts"],"files":result["file_count"],"warnings":result["warnings"]}
    with lock:
        for job in tasks.values():
            if job.get('inventory_workspace')==session['id'] and job['status']=='running':
                return jsonify(job=job['id'])
        job=launch(work,"Scanning the selected media roots")
        tasks[job]['inventory_workspace']=session['id']
    return jsonify(job=job)


@app.get("/api/inventory")
def inventory_items():
    from media_recovery import UNRESOLVED
    session=current()
    inventory=session.get("inventory")
    if not inventory:return jsonify(counts={},rows=[],total=0,file_count=0)
    status=request.args.get("status","all")
    query=request.args.get("q","").casefold()
    offset=max(0,int(request.args.get("offset",0)))
    rows=[]
    for i,match in inventory["matches"].items():
        track=session["catalog"].tracks[i]
        if status=='unresolved':
            if match['status'] not in UNRESOLVED:continue
        elif status!="all" and match["status"]!=status:continue
        if query and query not in (track["title"]+" "+track["artist"]+" "+i).casefold():continue
        rows.append({"track_id":i,"title":track["title"],"artist":track["artist"],
                     'recorded_path':track.get('current_path') or track.get('original_path') or track.get('xml_location') or '',
                     'staged_uri':session['relocations'].get(i),**match})
    from result_order import ordered
    rows=ordered(rows,request.args.get('sort',''),request.args.get('direction','asc'),('title','artist','status','candidate_count'))
    return jsonify(sort_scope='collection',counts=inventory["counts"],file_count=inventory["file_count"],roots=inventory["roots"],
                   scan_id=inventory.get('scan_id'),advanced=inventory.get('advanced',False),
                   complete=inventory.get('complete'),note=inventory.get('note'),
                   warnings=inventory["warnings"],total=len(rows),rows=rows[offset:offset+50])


@app.get('/api/inventory/report')
def inventory_report():
    from media_recovery import recovery_report
    with lock:
        payload=recovery_report(current())
    return app.response_class(json.dumps(payload,ensure_ascii=False,indent=2),mimetype='application/json',
                              headers={'Content-Disposition':'attachment; filename="recovery-review.json"'})


@app.post("/api/inventory/verify")
def verify_media():
    session=current()
    pair=(request.get_json() or {}).get("pair")
    if not session.get("inventory"):raise ValueError("Scan the media roots first")
    def work(progress):
        result=verify_pair(session["catalog"],session["inventory"],pair,progress)
        with lock, transaction(session):
            record_verification(session,pair,result)
            log(session,"Media hash verification "+("agreed" if result["same_file_bytes"] else "differed")+" for "+pair)
        return result
    return jsonify(job=launch(work,"Verifying local media bytes",read_only=True))


@app.post("/api/inventory/stage")
@atomic_workspace
def stage_inventory_reference():
    from file_health import local_request
    from media_recovery import stage_candidate
    if not local_request():raise ValueError('Relocation requires the local application')
    body=request.get_json(silent=True)
    if not isinstance(body,dict):raise ValueError('Provide a relocation request')
    with lock:
        session=current()
        inventory=session.get('inventory') or {}
        if body.get('workspace')!=session['id']:raise ValueError('This workspace is no longer loaded')
        if not inventory.get('scan_id') or body.get('scan_id')!=inventory['scan_id']:
            raise ValueError('The search results changed; reload and review the candidate')
        i=body.get('track_id')
        match=inventory.get('matches',{}).get(i,{})
        if body.get('undo') is True:
            candidates=match.get('candidates',[])
            if not candidates or session['relocations'].get(i)!=candidates[0].get('export_uri'):
                raise ValueError('The staged reference changed; review it in File references')
            session['relocations'].pop(i)
            log(session,'Cleared inventory reference for '+session['catalog'].tracks[i]['title'])
            return jsonify(session=summary(session))
        if inventory.get('advanced'):
            from audio_paths import mappings_for, signature
            scope = {'scope_key': 'session:' + session['id']}
            audio_mappings = mappings_for(Store(DATA/'workbench-sidecar.sqlite3'), scope)
            if inventory.get('audio_mapping_revision', signature([])) != signature(audio_mappings):
                raise ValueError('Audio folder mappings changed. Search the selected folders again.')
        uri=stage_candidate(inventory,match)
        from export_references import validate_relocations
        validate_relocations(reference_catalog(session),{i:uri})
        session['relocations'][i]=uri
        log(session,'Staged inventory reference for '+session['catalog'].tracks[i]['title'])
        return jsonify(session=summary(session))


@app.get("/api/sessions")
def saved_sessions():
    entries=[]
    for state in DATA.glob("*/state.json"):
        try:
            value=json.loads(state.read_text(encoding="utf-8"))
            meta=data_folder.workspace_metadata(DATA,state.parent.name,value["metadata"])
            entries.append({"id":value["id"],"name":value.get("name",meta["name"]),
                            "updated":state.stat().st_mtime,"staged":sum(d["action"]=="merge" for d in value.get("decisions",{}).values()),
                            "available":all(Path(meta[k]).is_file() for k in ("source","zip_path","xml_path"))})
        except (ValueError,KeyError,OSError):
            continue
    return jsonify(sessions=sorted(entries,key=lambda r:r["updated"],reverse=True))


@app.post("/api/sessions/<sid>/resume")
def resume_session(sid):
    if sid!="october" and not re_uuid(sid):raise ValueError("Unknown saved session")
    state=DATA/sid/"state.json"
    if not state.is_file():raise ValueError("Saved session is unavailable")
    saved=json.loads(state.read_text(encoding="utf-8"))
    metadata=data_folder.workspace_metadata(DATA,sid,saved["metadata"])
    if not all(Path(metadata[k]).is_file() for k in ("source","zip_path","xml_path")):
        raise ValueError("The temporary inputs were cleaned or originals moved. Use Reattach originals for this saved workspace.")
    check_inputs(metadata)
    return jsonify(job=launch(lambda p:load_session(metadata,sid,p),"Resuming the saved workspace"))


@app.post("/api/session/name")
@atomic_workspace
def rename_session():
    name=str((request.get_json() or {}).get("name","")).strip()
    if not 1<=len(name)<=100:raise ValueError("Use a name of 1 to 100 characters")
    session=current()
    session["name"]=name
    log(session,"Workspace renamed to "+name)
    return jsonify(session=summary(session))


@app.route("/api/presets",methods=["GET","POST"])
def filter_presets():
    path=DATA/"filter-presets.json"
    with lock:
        saved=json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        if request.method=="POST":
            body=request.get_json()
            name=str(body.get("name","")).strip()
            if not 1<=len(name)<=60:raise ValueError("Use a preset name of 1 to 60 characters")
            allowed={"min","max","cohort","feature","q","evidence","album","artist","genre","label","format",
                     "bpm_min","bpm_max","bitrate_min","playlist","availability"}
            saved[name]={k:v for k,v in body.get("criteria",{}).items() if k in allowed}
            atomic_write(path,json.dumps(saved,ensure_ascii=False,indent=2))
    return jsonify(presets=saved)


def recording_group_plan(session,body):
    """Run the actual staging rules on separate decision dictionaries first."""
    ids=body.get("track_ids",[])
    keeper=body.get("keeper")
    if not isinstance(ids,list) or not 1<=len(ids)<=100 or any(not isinstance(i,str) for i in ids):
        raise ValueError("Choose between 1 and 100 known group members")
    if len(set(ids))!=len(ids) or keeper not in ids:raise ValueError("Choose a keeper in this recording group")
    excluded=body.get('excluded',[])
    if not isinstance(excluded,list) or any(not isinstance(i,str) or i not in ids or i==keeper for i in excluded):
        raise ValueError("Exclude only donor members of this group")
    if any(i not in session["catalog"].tracks for i in ids):raise ValueError("Unknown group member")
    shadow={**session,'decisions':dict(session['decisions']),'held_pairs':dict(session['held_pairs'])}
    state=decision_map(session['catalog'],session['decisions'])
    rows=[];staged=[];held={}
    for donor in ids:
        row={'track_id':donor,'status':'keeper','reason':''}
        rows.append(row)
        if donor==keeper:continue
        if state[0].get(donor)==keeper:
            row['status']='already_staged';continue
        if donor in excluded:
            row['status']='excluded';continue
        pair_id='~'.join(sorted((donor,keeper)))
        if pair_id not in session['catalog'].pairs:
            row.update(status='held',reason='No direct match to this keeper; inspect the supporting pair first')
            held[donor]=row['reason'];continue
        try:
            stage(shadow,pair_id,{'action':'merge','keeper':keeper,'prefer_auto':bool(body.get('prefer_auto')),
                                 'prefer_rating':bool(body.get('prefer_rating')),
                                 **{key:body[key] for key in ('rating_rule','donor_rule','grid') if body.get(key) is not None}},state)
            row['status']='ready';staged.append(pair_id)
        except ValueError as error:
            row.update(status='held',reason=str(error));held[donor]=str(error)
            shadow['held_pairs'][pair_id]=str(error)
    counts={name:sum(r['status']==name for r in rows) for name in ('ready','held','excluded','already_staged')}
    return {'keeper':keeper,'rows':rows,'counts':counts,'decisions':staged,'held':held},shadow


@app.post('/api/group/preview')
def preview_recording_group():
    with lock:
        plan,_=recording_group_plan(current(),request.get_json() or {})
    return jsonify(**plan)


@app.post("/api/group/stage")
@atomic_workspace
def stage_recording_group():
    session=current()
    with lock:
        previous_held=dict(session["held_pairs"])
        plan,shadow=recording_group_plan(session,request.get_json() or {})
        staged=plan['decisions'];held=plan['held']
        previous_decisions={i:session['decisions'][i] for i in staged if i in session['decisions']}
        session['decisions']=shadow['decisions'];session['held_pairs']=shadow['held_pairs']
        session["batches"].append({"decisions":staged,"previous_held":previous_held,'previous_decisions':previous_decisions})
        session["last_batch"]=staged
        log(session,f"Recording group staged {len(staged)} merges; {len(held)} siblings held for review; {plan['counts']['excluded']} excluded")
    return jsonify(session=summary(session),count=len(staged),held=held)


@app.post("/api/desktop/stop")
def stop_desktop():
    callback=app.config.get("SHUTDOWN_CALLBACK")
    if not callback:raise ValueError("Stop the command-line server from its terminal")
    return jsonify(shutdown.request((request.get_json() or {}).get('acknowledged') is True))


from lab_routes import register as register_lab
register_lab(sys.modules[__name__])
from prolink_integrity import register as register_prolink_integrity
register_prolink_integrity(sys.modules[__name__])
from inline_ratings import register as register_inline_ratings
register_inline_ratings(sys.modules[__name__])
from insights_routes import register as register_insights
register_insights(sys.modules[__name__])
from track_playback import register as register_playback
register_playback(sys.modules[__name__])
from intelligence_routes import register as register_intelligence
register_intelligence(sys.modules[__name__])
from collection_views import register as register_collection_views
register_collection_views(sys.modules[__name__])
from quality_upgrades import register as register_quality_upgrades
register_quality_upgrades(sys.modules[__name__])
from cleanup_routes import register as register_collection_cleanup
register_collection_cleanup(sys.modules[__name__])
from investigations import register as register_investigations
register_investigations(sys.modules[__name__])
from journeys_routes import register as register_journeys
register_journeys(sys.modules[__name__])
from audio_paths import register as register_audio_paths
register_audio_paths(sys.modules[__name__])
from file_health import register as register_file_health
register_file_health(sys.modules[__name__])
from dropbox_connector import register as register_dropbox
register_dropbox(sys.modules[__name__])
from google_drive_connector import register as register_google_drive
register_google_drive(sys.modules[__name__])
from cloud_setup import register as register_cloud_setup
register_cloud_setup(sys.modules[__name__])
from library_preparation import register as register_library_preparation
register_library_preparation(sys.modules[__name__])
from key_notation import register as register_key_notation
register_key_notation(app)
from history_routes import register as register_history_routes
register_history_routes(sys.modules[__name__])
from audio_grid_routes import register as register_audio_grid
register_audio_grid(sys.modules[__name__])


HISTORY_WATCHER=None


def start_history_watcher():
    """Start Library history's automatic captures once the server runs; never at import."""
    global HISTORY_WATCHER
    if HISTORY_WATCHER is None:
        # One line per start, so the log shows the version and memory next to any later failure (#282).
        app.logger.info('Library Workbench %s started; %s',application_version(),resource_policy.summary())
        from history_watch import Watcher
        HISTORY_WATCHER=Watcher(sys.modules[__name__]).start()
    return HISTORY_WATCHER


app.config['START_BACKGROUND']=start_history_watcher


if __name__=="__main__":
    parser=argparse.ArgumentParser(description="Local rekordbox preparation workbench")
    parser.add_argument("--port",type=int,default=8765)
    args=parser.parse_args()
    from desktop_launcher import serve_application
    serve_application(app,args.port,True)

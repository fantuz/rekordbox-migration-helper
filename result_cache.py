"""Bounded derived JSON cache; original libraries and live scans are never cached."""
from functools import wraps
from hashlib import sha256
import shared_library
import sqlite3
import storage_errors
import stored_json
import re
import time
from flask import request,make_response
from workbench_store import Store,encoded

MAX_BYTES=16*1024**2
MAX_ENTRIES=64
SCHEMA='collection-results-v2'


def file_stamp(path):
    if not path.is_file() or path.is_symlink():return None
    s=path.stat()
    return (path.name,s.st_size,s.st_mtime_ns,s.st_ino)


# Capture named by each snapshot payload, keyed by the payload's digest.
_captures={}


def snapshot_capture(saved,identity):
    """Return (digest, source capture) of a snapshot, or None.

    Reading one key through SQL makes SQLite decode and parse the whole payload, so the
    key is read from the compressed text instead (#282). The digest is the
    hash of the payload, so the answer for a digest never changes.
    """
    with saved.connection() as db:
        row=db.execute('SELECT digest FROM snapshots WHERE id=?',(identity,)).fetchone()
        if row is None:return None
        key=(str(saved.path),identity,row[0])
        if row[0] and key in _captures:return row[0],_captures[key]
        row=db.execute('SELECT digest,payload FROM snapshots WHERE id=?',(identity,)).fetchone()
        if row is None:return None
        # #282: streams the stored payload for one short key; the full parse is only a fallback.
        try:certain,capture=stored_json.top_level_string(row[1],'source_capture')
        except ValueError:certain,capture=False,None
        if certain:row=(row[0],capture)
        else:row=db.execute("SELECT digest,json_extract(stored_text(payload),'$.source_capture') FROM snapshots WHERE id=?",(identity,)).fetchone()
    if row is None:return None
    if row[0]:
        if len(_captures)>=256:_captures.clear()
        _captures[(str(saved.path),identity,row[0])]=row[1]
    return row[0],row[1]


def signature(owner,source):
    try:
        saved=Store(owner.DATA/'workbench-sidecar.sqlite3')
        if source.startswith('snapshot:'):
            row=snapshot_capture(saved,source[9:])
            if row is None:return None
            report=file_stamp(owner.DATA/'analyzers'/row[1]/'report.json') if isinstance(row[1],str) and re.fullmatch('[a-f0-9]{32}',row[1]) else None
            return [row[0],report]
        if re.fullmatch(r'capture:[a-f0-9]{32}',source):
            root=owner.DATA/'analyzers'/source[8:]
            if root.is_symlink() or root.is_junction():return None
            files=[stored_json.find(root,'comparison.json','metadata.json') or root/'metadata.json',root/'report.json']
            stamps=[file_stamp(p) for p in files]
            return stamps if all(stamps) else None
    except OSError:
        # Let the normal source reader report unavailable or changing evidence.
        return None
    except sqlite3.Error as error:
        # Without a signature the view is computed and not cached, for example on a full disk.
        storage_errors.report_once('result-cache-signature','Collection results are not cached: %s',error)
        return None
    return None


def connection(owner):
    saved=Store(owner.DATA/'workbench-sidecar.sqlite3')
    with saved.connection() as db:
        db.execute('CREATE TABLE IF NOT EXISTS result_cache(key TEXT PRIMARY KEY,created REAL,payload TEXT)')
    return saved.connection()


def remember(owner,key,now,raw):
    with connection(owner) as db:
        db.execute('INSERT OR REPLACE INTO result_cache(key,created,payload) VALUES (?,?,?)',(key,now,raw))
        db.execute('DELETE FROM result_cache WHERE created<?',(now-7*86400,))
        rows=db.execute('SELECT key,length(CAST(payload AS BLOB)) AS size FROM result_cache ORDER BY created DESC').fetchall()
        used=0
        for n,row in enumerate(rows):
            used+=row['size']
            if n>=MAX_ENTRIES or used>MAX_BYTES:db.execute('DELETE FROM result_cache WHERE key=?',(row['key'],))


def cached_collection(owner,vary=None):
    def decorate(fn):
        @wraps(fn)
        def wrapped(*args,**kwargs):
            source=request.args.get('source','');stamp=signature(owner,source)
            if stamp is None:return fn(*args,**kwargs)
            saved=Store(owner.DATA/'workbench-sidecar.sqlite3')
            decisions=saved.setting('duplicate_reviews:'+source,{}) if '/duplicates' in request.path else None
            context=vary() if vary else None
            key=sha256(encoded([SCHEMA,request.path,sorted(request.args.items(multi=True)),stamp,decisions,context]).encode()).hexdigest()
            now=time.time()
            try:
                with connection(owner) as db:row=db.execute('SELECT payload FROM result_cache WHERE key=? AND created>?',(key,now-7*86400)).fetchone()
            except (sqlite3.Error,OSError) as error:
                storage_errors.report_once('result-cache-read','Collection results are not cached: %s',error);row=None
            if row:
                response=owner.app.response_class(row[0],mimetype='application/json');response.headers['X-Workbench-Cache']='hit';return response
            response=make_response(fn(*args,**kwargs))
            if response.status_code==200 and response.mimetype=='application/json' and signature(owner,source)==stamp and (vary is None or vary()==context) and (decisions is None or saved.setting('duplicate_reviews:'+source,{})==decisions):
                raw=response.get_data(as_text=True)
                if len(raw.encode())<=MAX_BYTES:
                    try:remember(owner,key,now,raw)
                    except (sqlite3.Error,OSError) as error:
                        # The view was computed; only remembering it failed, for example on a full disk.
                        storage_errors.report_once('result-cache-write','Collection results could not be cached: %s',error)
            response.headers['X-Workbench-Cache']='miss';return response
        return wrapped
    return decorate


def clear(owner,providers=False):
    with connection(owner) as db:
        db.execute('DELETE FROM result_cache')
        db.execute('DELETE FROM file_status_cache')
        if providers:db.execute('DELETE FROM mb_cache')
    # Shared decoded libraries are valid by their own marks; clearing frees their memory too.
    shared_library.clear()
    for name in ('clear_insight_cache','clear_chart_cache','clear_cloud_source_cache','clear_quality_upgrade_cache','clear_history_cache'):
        callback=getattr(owner,name,None)
        if callback:callback()

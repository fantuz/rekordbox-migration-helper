"""Explicit, bounded local file-health scans over captured library metadata.

This is advisory evidence, separate from user review decisions. A full scan
runs in the existing cancellable job worker, never during page rendering.
"""
import ipaddress
from itertools import islice
from pathlib import Path
import json
import stored_json
import re
import time
from flask import jsonify,request
from user_message import UserText

from collection_sources import resolve,shared
from file_status_cache import inspect as cached_inspect
from workbench_store import Store
from onetagger_catalog_ids import catalog_ids_for_tracks
from track_identity import beatport_id_query, library_id_query
import metadata_sidecars

PAGE_SIZE=50
BATCH_SIZE=100
STATUS=('playable','missing','inaccessible','unverified')
ORDER={'artist':'artist COLLATE NOCASE, title COLLATE NOCASE, track_id',
       'title':'title COLLATE NOCASE, artist COLLATE NOCASE, track_id',
       'cloud_location':'CASE WHEN provider_checked=0 THEN NULL WHEN providers=0 THEN 4 ELSE providers END, artist COLLATE NOCASE, title COLLATE NOCASE, track_id',
       'status':"CASE status WHEN 'playable' THEN 0 WHEN 'missing' THEN 1 WHEN 'inaccessible' THEN 2 ELSE 3 END, artist COLLATE NOCASE, track_id",
       'checked':'checked_at, track_id',
       'playability':"CASE status WHEN 'playable' THEN 0 WHEN 'missing' THEN 1 WHEN 'inaccessible' THEN 1 ELSE 2 END, artist COLLATE NOCASE, track_id"}


def selected_source(source):
    if not isinstance(source,str) or not (re.fullmatch(r'(?:snapshot:|capture:)[0-9a-f]{32}',source)):
        raise ValueError('Choose a saved library snapshot or source capture')
    return source


def local_request():
    try:
        remote=ipaddress.ip_address(request.remote_addr or '')
        host=request.host.split(':')[0] if not request.host.startswith('[') else request.host[1:].split(']')[0]
        local_host=host=='localhost' or ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False
    return remote.is_loopback and local_host


def recovery_references(track, mappings):
    from audio_paths import FIELDS, mapping_reference

    paths = dict.fromkeys(track[field] for field in FIELDS
                          if isinstance(track.get(field), str) and track[field])
    references = []
    for recorded in paths:
        row = {'recorded': recorded}
        reference = mapping_reference(recorded, mappings)
        if reference is not None:
            mapping, parts = reference
            root = Path(mapping['local_root'])
            expected = root.joinpath(*parts)
            row.update(recorded_root=mapping['recorded_root'], local_root=str(root),
                       relative_path='/'.join(parts),
                       expected_path=str(expected) if expected.is_relative_to(root) else None)
        references.append(row)
    return references


def recovery_rows(owner, saved, tracks, mappings, refresh):
    from collection_storage import captured_size
    from storage_sizes import byte_count

    states, _, evidence = cached_inspect(owner, tracks, refresh=refresh, mappings=mappings,
                                         details=True, store=saved)
    rows = []
    for identity, track in tracks.items():
        checked = evidence[identity]
        recorded_size = captured_size(track)
        logical_size = byte_count(checked.get('logical_size'), minimum=1)
        size_evidence = 'unknown'
        if recorded_size is not None and logical_size is not None:
            size_evidence = 'match' if recorded_size == logical_size else 'different'
        rows.append({'track_id': identity, 'title': track.get('title'), 'artist': track.get('artist'),
                     'status': states[identity], 'cloud_state': checked['cloud_state'],
                     'observed_path': checked.get('observed_path'),
                     'observed_location': checked.get('observed_location'),
                     'checked_at': checked['checked_at'], 'recorded_size': recorded_size,
                     'logical_size': logical_size, 'size_evidence': size_evidence,
                     'references': recovery_references(track, mappings)})
    return rows


def register(owner):
    app=owner.app
    def store():return Store(owner.DATA/'workbench-sidecar.sqlite3')

    @app.get('/api/file-health')
    def get_file_health():
        source=selected_source(request.args.get('source',''))
        status=request.args.get('status','all')
        provider=request.args.get('provider','all')
        sorting=request.args.get('sort','artist')
        direction=request.args.get('direction','asc')
        raw_query=request.args.get('q','').strip()
        query=raw_query.casefold()
        library_id=library_id_query(raw_query)
        beatport_id=beatport_id_query(raw_query)
        hiding_sidecars=metadata_sidecars.enabled(request.args.get('hide_metadata_sidecars',False))
        try:offset=int(request.args.get('offset',0))
        except (TypeError,ValueError):raise ValueError('Choose a valid offset') from None
        if (status not in ('all','not_playable','cloud_only','cloud_not_local',*STATUS)
                or provider not in ('all','dropbox','google_drive','other','unknown')
                or sorting not in ORDER or direction not in ('asc','desc') or not 0<=offset<=10000000 or len(query)>200):
            raise ValueError('Choose a supported file-health filter and sort')
        saved=store()
        with saved.connection() as db:
            db.create_function('metadata_sidecar_name',1,metadata_sidecars.is_name_sidecar,deterministic=True)
            # After a scan, use the indexed total instead of reloading the
            # collection on every filter, sort or page request.
            record=db.execute('SELECT total,done,checked_at,state FROM file_health_scans WHERE source=?',(source,)).fetchone()
            scope=source
            if source.startswith('snapshot:'):
                snapshot_index=db.execute('SELECT scope_key FROM snapshots WHERE id=?',(source[9:],)).fetchone()
                if snapshot_index is None:
                    raise ValueError('Choose an existing saved library snapshot')
                scope=snapshot_index['scope_key'] or ''
            if record:
                if source.startswith('capture:'):
                    root=owner.DATA/'analyzers'/source[8:]
                    report=root/'report.json'
                    metadata=stored_json.find(root,'comparison.json','metadata.json') or root/'metadata.json'
                    if (root.is_symlink() or root.is_junction() or
                            not report.is_file() or report.is_symlink() or
                            not metadata.is_file() or metadata.is_symlink()):
                        raise ValueError('Choose an existing saved source capture')
                total_records=record['total']
            else:
                total_records=len(shared(owner,source)['tracks'])
            # An observed filename wins over an older source-path hint.
            sidecar_predicate="(CASE WHEN filename<>'' THEN metadata_sidecar_name(filename) ELSE coalesce(metadata_sidecar,0) END=1)"
            sidecar_count=db.execute('SELECT count(*) FROM file_health_records WHERE source=? AND '+sidecar_predicate,(source,)).fetchone()[0]
            sidecars=metadata_sidecars.summary(total_records,sidecar_count,hiding_sidecars)
            scope_where='source=?'+(' AND NOT '+sidecar_predicate if hiding_sidecars else '')
            where=scope_where;params=[source]
            if status=='not_playable':where+=" AND (status IN ('missing','inaccessible') OR cloud_state IN ('online_only','not_local'))"
            elif status=='cloud_only':where+=" AND cloud_state='online_only'"
            elif status=='cloud_not_local':where+=" AND cloud_state='not_local'"
            elif status!='all':where+=' AND status=?';params.append(status)
            if provider in ('dropbox','google_drive'):
                where+=' AND provider_checked=1 AND (providers & ?)<>0';params.append(1 if provider=='dropbox' else 2)
            elif provider=='other':where+=' AND provider_checked=1 AND providers=0'
            elif provider=='unknown':where+=' AND provider_checked=0'
            catalog_match = """EXISTS (SELECT 1 FROM catalog_assignments a WHERE a.scope_key=?
                AND a.provider='beatport' AND a.catalog_track_id=? AND a.track_id=file_health_records.track_id)"""
            if library_id is not None:
                where+=' AND track_id=?'
                params.append(library_id)
            elif beatport_id is not None:
                where+=' AND '+catalog_match
                params.extend((scope, beatport_id))
            elif query:
                if query.isascii() and query.isdigit():
                    where+=' AND (instr(search_text,?)>0 OR '+catalog_match+')'
                    params.extend((query, scope, query))
                else:
                    where+=' AND instr(search_text,?)>0'
                    params.append(query)
            matched=db.execute('SELECT count(*) FROM file_health_records WHERE '+where,params).fetchone()[0]
            # Whitelisted clauses only: no SQL fragments from request values.
            # Reverse only the selected primary key; stable secondary keys
            # make successive pages deterministic.
            first,tail=ORDER[sorting].split(', ',1)
            order=first+(' DESC' if direction=='desc' else '')
            if sorting=='cloud_location':order+=' NULLS LAST'
            order+=', '+tail
            sql='SELECT track_id,title,artist,genre,status,checked_at,providers,provider_checked,cloud_state,logical_size,filename,provider_evidence FROM file_health_records WHERE '+where+' ORDER BY '+order+' LIMIT ? OFFSET ?'
            rows=[dict(r) for r in db.execute(sql,[*params,PAGE_SIZE,offset])]
            for row in rows:
                try:row['provider_evidence']=json.loads(row['provider_evidence'])
                except (TypeError,ValueError):row['provider_evidence']=[]
            counts={r['status']:r['n'] for r in db.execute('SELECT status,count(*) n FROM file_health_records WHERE '+scope_where+' GROUP BY status',(source,))}
            observed=sum(counts.values())
            provider_counts=dict.fromkeys(('all','dropbox','google_drive','other','unknown'),0)
            provider_counts['all']=observed
            for row in db.execute('SELECT providers,provider_checked,count(*) n FROM file_health_records WHERE '+scope_where+' GROUP BY providers,provider_checked',(source,)):
                if not row['provider_checked']:provider_counts['unknown']+=row['n'];continue
                if row['providers']&1:provider_counts['dropbox']+=row['n']
                if row['providers']&2:provider_counts['google_drive']+=row['n']
                if not row['providers']:provider_counts['other']+=row['n']
            cloud_counts={r['cloud_state']:r['n'] for r in db.execute('SELECT cloud_state,count(*) n FROM file_health_records WHERE '+scope_where+' GROUP BY cloud_state',(source,))}
            unavailable=db.execute("SELECT count(*) FROM file_health_records WHERE "+scope_where+" AND (status IN ('missing','inaccessible') OR cloud_state IN ('online_only','not_local'))",(source,)).fetchone()[0]
        cloud_checks={}
        origin=request.headers.get('Origin')
        if local_request() and (not origin or origin.rstrip('/')==request.host_url.rstrip('/')):
            from cloud_file_evidence import cached_evidence
            cloud_rows,cloud_checks=cached_evidence(owner,source,[row['track_id'] for row in rows])
        else:cloud_rows={}
        catalog=catalog_ids_for_tracks(saved,scope,[row['track_id'] for row in rows]) if rows else {}
        for row in rows:
            row['cloud_evidence']=cloud_rows.get(row['track_id'],[])
            row['catalog_ids']=catalog.get(row['track_id'],{})
        response=jsonify(source=source,source_total=total_records,filtered_source_total=total_records-sidecars['excluded'],sidecars=sidecars,checked=observed,
                       unchecked=max(0,total_records-sidecars['excluded']-observed),scan_state=('partial' if record and record['state']=='running' and observed<total_records-sidecars['excluded'] else record['state']) if record else 'not_started',
                       scan_time=record['checked_at'] if record else None,
                       counts={name:counts.get(name,0) for name in STATUS},
                       provider=provider,provider_counts=provider_counts,cloud_counts=cloud_counts,unavailable_count=unavailable,
                       rows=rows,total=matched,offset=offset,sort=sorting,direction=direction,cloud_checks=cloud_checks,
                       note='Local metadata evidence from the last explicit scan. Provider labels match recorded or mapped paths, not a verified cloud inventory. Cloud absence is not proof of deletion. Re-scan after storage or path changes.')
        response.headers['Cache-Control']='no-store'
        return response

    @app.post('/api/file-health/recovery')
    def preview_file_recovery():
        if not local_request():
            raise ValueError('File recovery requires the local application')
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            raise ValueError('Choose tracks to check for recovery')
        source = selected_source(body.get('source'))
        identities = body.get('track_ids')
        refresh = body.get('refresh', False)
        if (not isinstance(identities, list) or not 1 <= len(identities) <= PAGE_SIZE
                or any(not isinstance(identity, str) or not identity for identity in identities)
                or len(set(identities)) != len(identities) or not isinstance(refresh, bool)):
            raise ValueError('Choose a supported set of tracks to check')

        def work(progress):
            from audio_paths import mappings_for, signature
            from collection_storage import capture_revision

            source_revision = capture_revision(owner, source)
            snapshot = resolve(owner, source)
            wanted = set(identities)
            selected = {}
            for track in snapshot['tracks']:
                identity = str(track['id'])
                if identity in wanted:
                    if identity in selected:
                        raise ValueError('File recovery requires unique track IDs')
                    selected[identity] = track
            if selected.keys() != wanted:
                raise ValueError('One or more tracks are unavailable in the chosen collection')

            saved = store()
            mappings = mappings_for(saved, snapshot)
            progress(20, 'Checking recorded and mapped paths')
            rows = recovery_rows(owner, saved, {identity: selected[identity] for identity in identities},
                                 mappings, refresh)
            progress(95, 'Preparing file recovery results')
            if (capture_revision(owner, source) != source_revision
                    or signature(mappings_for(saved, snapshot)) != signature(mappings)):
                raise ValueError('The collection or its audio folders changed. Check the paths again.')
            return {'source': source, 'rows': rows}

        job = owner.launch(work, 'Checking recorded and mapped paths', local_only=True, read_only=True)
        return jsonify(job=job, source=source)

    @app.post('/api/file-health/scan')
    def scan_file_health():
        if not local_request():raise ValueError('Local file-health inspection requires the local application')
        value=request.get_json(silent=True)
        if not isinstance(value,dict):raise ValueError('Provide a file-health scan request')
        source=selected_source(value.get('source'))
        # An explicit Scan normally refreshes all evidence; only an explicit
        # Continue partial request reuses previously checked records.
        force=value.get('force',True)
        if not isinstance(force,bool):raise ValueError('Choose a supported refresh mode')
        snapshot=resolve(owner,source)
        from audio_paths import mappings_for, signature
        from collection_storage import capture_revision, scan_row
        mappings=mappings_for(store(),snapshot)
        mapping_revision=signature(mappings)
        source_revision=capture_revision(owner,source)
        tracks=snapshot['tracks']
        total=len(tracks)
        if len({str(t['id']) for t in tracks})!=total:
            raise ValueError('File-health scanning requires unique track IDs')
        # Duplicate clicks cannot start multiple scans for the same source.
        jobs=getattr(owner,'tasks',{})
        for job in jobs.values():
            if job.get('status')=='running' and job.get('file_health_source')==source:
                return jsonify(job=job['id'],source=source,resumed=True)
        def work(progress):
            started=time.time()
            saved=store()
            progress(0,'Preparing local file-health inspection')
            with saved.connection() as db:
                previous=scan_row(db,source)
                if (force or previous is None or previous['mapping_revision']!=mapping_revision
                        or previous['source_revision']!=source_revision):
                    db.execute('DELETE FROM file_health_records WHERE source=?',(source,))
                prior={row[0] for row in db.execute('SELECT track_id FROM file_health_records WHERE source=? AND provider_checked=1',(source,))}
                done=len(prior)
                db.execute('INSERT OR REPLACE INTO file_health_scans (source,total,done,checked_at,state,mapping_revision,source_revision) VALUES (?,?,?,?,?,?,?)',
                           (source,total,done,started,'running',mapping_revision,source_revision))
            from cloud_file_status import provider_context
            finished=False
            try:
                roots=provider_context()
                remaining=(t for t in tracks if str(t['id']) not in prior)
                while batch:=list(islice(remaining,BATCH_SIZE)):
                    if signature(mappings_for(saved,snapshot))!=mapping_revision:
                        raise ValueError('Audio folder mappings changed. Start a new File health scan.')
                    probes={str(t['id']):t for t in batch}
                    # A scan is an explicit request for current filesystem
                    # evidence, never merely a replay of the status TTL.
                    states,_,details=cached_inspect(
                        owner,probes,refresh=True,mappings=mappings,details=True,roots=roots,store=saved)
                    with saved.connection() as db:
                        db.executemany('INSERT OR REPLACE INTO file_health_records (source,track_id,title,artist,genre,status,checked_at,search_text,providers,provider_checked,cloud_state,logical_size,filename,provider_evidence,metadata_sidecar,observed_location) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                            [(source,identity,str(t.get('title') or ''),str(t.get('artist') or ''),
                              str(t.get('genre') or ''),states[identity],time.time(),
                              ' '.join(str(t.get(k) or '') for k in ('id','title','artist','genre')).casefold(),
                              details[identity]['providers'],1,details[identity]['cloud_state'],
                              details[identity]['logical_size'],details[identity]['filename'],json.dumps(details[identity]['provider_evidence']),int(metadata_sidecars.is_sidecar({**t,'filename':details[identity].get('filename') or t.get('filename')})),
                              details[identity].get('observed_location'))
                             for identity,t in probes.items()])
                        done+=len(batch)
                        db.execute('UPDATE file_health_scans SET done=?,checked_at=? WHERE source=?',(done,time.time(),source))
                    progress(100*done/max(1,total),UserText('Checking local files: {done} / {total}',done=done,total=total))
                finished=True
                return {'source':source,'tracks':total,'checked':done,'audio_files_modified':False,
                        'audio_contents_read':False,'cloud_api_requests':False}
            finally:
                with saved.connection() as db:
                    db.execute('UPDATE file_health_scans SET state=?,checked_at=? WHERE source=?',
                               ('complete' if finished else 'partial',time.time(),source))
        job=owner.launch(work,'Checking local file health',read_only=True)
        # Keep the existing task list useful for refresh and duplicate-click checks.
        if job in jobs:
            jobs[job]['file_health_source']=source
            jobs[job]['file_health_scope']=snapshot['scope_key']
        return jsonify(job=job,source=source,resumed=False)

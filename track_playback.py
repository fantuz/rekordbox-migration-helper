"""Open a captured audio path through the local desktop's default association."""
from collections import OrderedDict
import ipaddress
from itertools import islice
import os
from pathlib import Path
import re
import subprocess
import sys
import stat
import secrets
import time
from threading import Thread, RLock
from urllib.parse import unquote,urlsplit

from flask import jsonify,request
from engine import HOT_NUMBERS
from playback_preview import PlaybackPreviews, preview_headers
from workbench_store import Store

AUDIO_EXTENSIONS={'.mp3','.flac','.wav','.wave','.aif','.aiff','.aifc','.m4a','.aac','.ogg','.opus','.alac','.wma'}
PATH_FIELDS=('current_path','xml_location','original_path')
PLAYBACK_FIELDS=(*PATH_FIELDS,'title','artist')
MAX_CACHED_SOURCES=2
MAX_CACHED_TRACKS=100_000
MAX_PLAYBACK_CUES=64
XML_HOT_NUMBERS=frozenset(HOT_NUMBERS.values())
CUE_KINDS=frozenset(('hot','memory','cue'))


def recorded_path(value):
    if not isinstance(value,str) or not value or any(ord(c)<32 for c in value):return None
    if value.lower().startswith('file:'):
        try:parsed=urlsplit(value)
        except ValueError:return None
        if parsed.netloc.lower() not in ('','localhost') or parsed.query or parsed.fragment:return None
        value=unquote(parsed.path)
        if os.name=='nt' and re.match(r'^/[a-zA-Z]:/',value):value=value[1:]
    elif not (value.startswith('/') or re.match(r'^[a-zA-Z]:[\\/]',value)):return None
    if any(ord(c)<32 for c in value) or value.startswith(('//','\\\\')):return None
    path=Path(value)
    if not path.is_absolute() or '..' in path.parts:return None
    if os.name=='nt' and ':' in str(path)[2:]:return None  # No alternate data streams.
    if path.suffix.lower() not in AUDIO_EXTENSIONS:return None
    return path


def _located_candidates(track, mappings=None):
    from audio_paths import mapped_path,mapping_applies
    for key in PATH_FIELDS:
        value=track.get(key)
        if not value:continue
        # A replaced/disconnected mapped volume must not fall back to another
        # file at the recorded POSIX location and bypass the volume identity.
        if mapping_applies(value,mappings):
            yield mapped_path(value,mappings),'mapped'
        else:
            yield recorded_path(value),'current' if key=='current_path' else 'alternate'


def available_audio(track, mappings=None):
    """Only locally accessible audio; never authorize opening a cloud placeholder."""
    return inspect_audio_details(track, mappings)['path']



def inspect_audio(track, mappings=None):
    """Classify recorded locations without attempting to decode or play audio.

    The legacy API state 'playable' means a nonempty, readable, regular
    audio-suffixed file was found (shown as Accessible in the UI), not
    that the OS association or decoder is guaranteed to work. Missing means
    the parent directory is reachable and that particular file is absent.
    """
    result=inspect_audio_details(track,mappings)
    return result['status'],result['path']


def cue_fields(entries, time_field, kind_field, default_kind=None):
    if not isinstance(entries,(list,tuple)):
        return ()
    timing=[]
    for entry in islice(entries,MAX_PLAYBACK_CUES*4):
        if not isinstance(entry,dict):
            continue
        value=entry.get(time_field)
        if type(value) not in (int,float):
            if not isinstance(value,str) or not 0<len(value)<=32:continue
            try:value=float(value)
            except ValueError:continue
        kind=entry.get(kind_field,default_kind)
        if type(kind) is not int:
            if isinstance(kind,str) and re.fullmatch(r'-?[0-9]{1,2}',kind):kind=int(kind)
            elif not isinstance(kind,str) or kind not in CUE_KINDS:kind=None
        timing.append((value,kind))
    return timing


def cue_times(fields, layout):
    """Normalize bounded starts for one selected track."""
    scale=1000 if layout=='native' else 1
    markers=set()
    for value,kind in fields:
        if not 0<=value<=2**53-1:
            continue
        if layout=='saved':
            kind=kind if isinstance(kind,str) and kind in CUE_KINDS else 'cue'
        else:
            if type(kind) is not int:kind='cue'
            elif kind==(-1 if layout=='xml' else 0):kind='memory'
            elif kind in (XML_HOT_NUMBERS if layout=='xml' else HOT_NUMBERS):kind='hot'
            else:kind='cue'
        markers.add((value/scale,kind))
        if len(markers)==MAX_PLAYBACK_CUES:break
    return tuple(sorted(markers))


def xml_playback_cue_times(marks):
    return cue_times(cue_fields(marks,'Start','Num',-1),'xml')


def track_cue_fields(track):
    stored=track.get('playback_cues')
    if isinstance(stored,tuple):
        return stored
    if stored:
        return cue_fields(stored,'seconds','kind'),'saved'
    return cue_fields(track.get('cues'),'in_ms','kind'),'native'


def compact_playback_track(track):
    row={field:track[field] for field in PLAYBACK_FIELDS if field in track}
    if track.get('playback_cues') or track.get('cues'):
        fields,layout=track_cue_fields(track)
        if fields:
            row['playback_cues']=(fields,layout)
    return row


def file_attributes(info, path, *, online_only=False):
    flags = getattr(info, 'st_file_attributes', 0)
    return {'modified_at': getattr(info, 'st_mtime', None),
            'read_only': bool(flags & stat.FILE_ATTRIBUTE_READONLY) if os.name == 'nt' else not bool(info.st_mode & 0o222),
            'hidden': bool(flags & stat.FILE_ATTRIBUTE_HIDDEN) if os.name == 'nt' else path.name.startswith('.'),
            'online_only': online_only}


def inspect_audio_details(track, mappings=None, roots=None):
    """Filesystem attributes only. No audio open, decoding, daemon or cloud API."""
    from cloud_file_status import provider_context,track_providers,path_providers,provider_mask,captured_filename
    from media import cloud_placeholder
    result={'status':'unverified','path':None,'open_candidate':None,'providers':0,
            'provider_checked':True,'provider_evidence':[],'cloud_state':'unknown',
            'logical_size':None,'observed_location':None,'filename':'','playback_cloud':False,'cloud_openable':False}
    if not isinstance(track,dict):return result
    roots=provider_context() if roots is None else roots
    matches=track_providers(track,mappings,roots)
    result.update(providers=provider_mask(matches),provider_evidence=[kind+':'+reason for kind,reason in sorted(matches.items())],filename=captured_filename(track))
    seen=set()
    evidence=[]
    placeholders=[]
    for path,location in _located_candidates(track,mappings):
        if path is None:
            evidence.append('unverified')
            continue
        normalized=str(path)
        if normalized in seen:
            continue
        seen.add(normalized)
        try:
            # Check the leaf before resolving it. Cloud reparse points are not
            # evidence of resident audio even when they expose a logical size.
            info=path.lstat()
            if stat.S_ISREG(info.st_mode) and cloud_placeholder(info):
                placeholders.append((path,info,location));continue
            target=path.resolve(strict=True)
            info=target.stat()
            if target.suffix.lower() not in AUDIO_EXTENSIONS or not stat.S_ISREG(info.st_mode):
                evidence.append('unverified')
            elif cloud_placeholder(info):
                placeholders.append((target,info,location))
            elif info.st_size==0:
                evidence.append('unverified')
            elif os.access(target,os.R_OK):
                result.update(status='playable',path=target,open_candidate=target,cloud_state='local',
                              logical_size=info.st_size,observed_location=location,filename=target.name,
                              playback_cloud=bool(path_providers(target,roots)),**file_attributes(info,target))
                result['cloud_openable']=result['playback_cloud']
                return result
            else:
                evidence.append('inaccessible')
        except FileNotFoundError:
            try:
                # An unmounted drive or unavailable folder is not proof that
                # an audio recording has been deleted.
                parent=path.parent
                if path_providers(path,roots):
                    # Selective sync can leave no local placeholder at all.
                    evidence.append('unverified')
                elif parent.is_dir() and os.access(parent,os.X_OK):
                    evidence.append('missing')
                else:
                    evidence.append('unverified')
            except (OSError,ValueError,RuntimeError):
                evidence.append('unverified')
        except PermissionError:
            evidence.append('inaccessible')
        except (OSError,ValueError,RuntimeError):
            evidence.append('unverified')
    if placeholders:
        path,info,location=placeholders[0]
        result.update(open_candidate=path,cloud_state='online_only',logical_size=info.st_size,
                      observed_location=location,filename=path.name,playback_cloud=True,cloud_openable=True,
                      **file_attributes(info,path,online_only=True))
        return result
    if 'inaccessible' in evidence:result['status']='inaccessible'
    elif 'unverified' not in evidence and evidence:result['status']='missing'
    result['cloud_state']='not_local' if matches else 'unknown'
    return result


def open_audio(path):
    # Only server-resolved, existing audio paths reach this boundary. Never use a shell.
    try:
        if sys.platform=='win32':
            os.startfile(str(path),'open')
        else:
            command=['/usr/bin/open',str(path)] if sys.platform=='darwin' else ['xdg-open',str(path)]
            child=subprocess.Popen(command,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            try:
                if child.wait(timeout=.25):raise ValueError('The default media player could not open this file')
            except subprocess.TimeoutExpired:
                Thread(target=child.wait,daemon=True).start()
    except OSError as error:
        raise ValueError('Set a default media player for this audio format on this computer') from error


def require_loopback():
    try:
        peer=ipaddress.ip_address(request.remote_addr or '')
        host=request.host.split(':')[0] if not request.host.startswith('[') else request.host[1:].split(']')[0]
        local_host=host=='localhost' or ipaddress.ip_address(host).is_loopback
    except ValueError:local_host=False;peer=None
    if not peer or not peer.is_loopback or not local_host:raise ValueError('Playback is available only on the local computer')


class SavedPlaybackSources:
    """Reuse compact playback records while the saved collection is unchanged."""

    def __init__(self):
        self.cache = OrderedDict()
        self.lock = RLock()

    def revision(self, saved, profile, source):
        if source.startswith('snapshot:'):
            # Reading the digest alone never parses the large snapshot JSON.
            with saved.connection() as db:
                row = db.execute('SELECT digest FROM snapshots WHERE id=?', (source[9:],)).fetchone()
            return None if row is None else row['digest']
        folder = profile/'analyzers'/source[8:]
        if folder.is_symlink() or folder.is_junction():
            return None
        metadata = folder/'comparison.json'
        if not metadata.is_file():
            metadata = folder/'metadata.json'
        stamps = []
        try:
            for path in (metadata, folder/'report.json'):
                info = path.lstat()
                if not stat.S_ISREG(info.st_mode):
                    return None
                stamps.append((path.name, info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns))
        except OSError:
            return None
        return tuple(stamps)

    def tracks(self, owner, saved, value, requested):
        from collection_sources import history_source

        source = value.get('source')
        if not source:
            identity = str(value.get('snapshot', ''))
            source = identity if identity.startswith('capture:') else 'snapshot:' + identity
        if not isinstance(source, str) or not (source.startswith('snapshot:') or re.fullmatch(r'capture:[a-f0-9]{32}', source)):
            snapshot = history_source(owner, value)
            return {str(t['id']): t for t in snapshot['tracks'] if str(t['id']) in requested}, snapshot['scope_key']

        profile = saved.path.parent.resolve()
        key = (profile, source)
        with self.lock:
            revision = self.revision(saved, profile, source)
            cached = self.cache.pop(key, None)
            if revision is None:
                if source.startswith('snapshot:'):
                    raise ValueError('Choose a saved Library lab snapshot')
                raise ValueError('Choose a loaded workspace or saved collection snapshot')
            if cached and cached[0] == revision:
                self.cache[key] = cached
                _, scope, tracks = cached
                return {i: tracks[i] for i in requested if i in tracks}, scope

            snapshot = saved.snapshot(source[9:]) if source.startswith('snapshot:') else history_source(owner, value)
            if self.revision(saved, profile, source) != revision:
                raise ValueError('The saved collection changed. Reload it before playing tracks.')
            tracks = snapshot['tracks']
            scope = snapshot['scope_key']
            if len(tracks) > MAX_CACHED_TRACKS:
                return {str(t['id']): t for t in tracks if str(t['id']) in requested}, scope

            index = {str(t['id']): compact_playback_track(t) for t in tracks}
            while self.cache and (len(self.cache) >= MAX_CACHED_SOURCES
                                  or len(index) + sum(len(old[2]) for old in self.cache.values()) > MAX_CACHED_TRACKS):
                self.cache.popitem(last=False)
            self.cache[key] = (revision, scope, index)
            return {i: index[i] for i in requested if i in index}, scope


def register(owner):
    app=owner.app
    intents={}
    intent_lock=RLock()
    saved_sources=SavedPlaybackSources()
    def consent_key(value,identity,scope,mappings,path):
        from audio_paths import signature
        info=path.lstat()
        return (tuple((name,str(value.get(name,''))) for name in ('workspace','snapshot','capture')),
                identity,scope,signature(mappings),str(path),info.st_size,info.st_mtime_ns,
                info.st_dev,info.st_ino,getattr(info,'st_file_attributes',0),getattr(info,'st_flags',0))
    def body(check=require_loopback):
        check()
        value=request.get_json(silent=True)
        if not isinstance(value,dict):raise ValueError('Provide a JSON object')
        return value
    def tracks(value,saved,ids,*,include_cues=False):
        if value.get('workspace'):
            session=owner.sessions.get(owner.active)
            if not session or session['id']!=value['workspace']:raise ValueError('This workspace is no longer loaded')
            catalog=session['catalog']
            rows=catalog.tracks
            if include_cues:
                cues=getattr(catalog,'cues',{})
                rows={i:{**rows[i],'playback_cues':(cue_fields(cues.get(i),'InMsec','Kind'),'native')}
                      for i in ids if i in rows}
            return rows, 'session:'+session['id']
        return saved_sources.tracks(owner,saved,value,set(ids))

    def workspace_current(identity):
        session=owner.sessions.get(owner.active)
        return session is not None and session['id']==identity

    preview=PlaybackPreviews(require_loopback,workspace_current)
    app.after_request(preview_headers)

    @app.post('/api/playback/preview')
    def start_preview():
        value=body(preview.check_request)
        identity=value.get('track_id')
        if not isinstance(identity,str) or not 1<=len(identity)<=200:raise ValueError('Choose a captured track')
        saved=Store(owner.DATA/'workbench-sidecar.sqlite3')
        source,scope=tracks(value,saved,[identity],include_cues=True)
        track=source.get(identity)
        if track is None:raise ValueError('This track is not in the selected library')
        mappings=saved.setting('audio_paths:'+scope,[])
        details=inspect_audio_details(track,mappings)
        if details['path'] is None or details['playback_cloud']:
            raise ValueError('In-app preview requires locally available audio outside synced folders')
        return preview.create(details['path'],track.get('title'),track.get('artist'),value.get('workspace'),
                              cues=cue_times(*track_cue_fields(track)))

    @app.get('/api/playback/preview/<identity>')
    def stream_preview(identity):
        return preview.stream(app,identity)

    @app.post('/api/playback/preview/<identity>/close')
    def close_preview(identity):
        return preview.close(app,identity)

    def fresh_for_ms(status, evidence, now, ttl):
        checked_at = evidence.get('checked_at')
        if checked_at is None:
            return 0
        age = now - checked_at
        return min(60_000, int(1000 * (ttl[status] - age))) if 0 <= age < ttl[status] else 0

    @app.post('/api/playback/availability')
    def availability():
        value=body();ids=value.get('track_ids')
        if not isinstance(ids,list) or not 1<=len(ids)<=100 or any(not isinstance(i,str) or len(i)>200 for i in ids):
            raise ValueError('Choose up to 100 captured tracks')
        saved=Store(owner.DATA/'workbench-sidecar.sqlite3')
        source,scope=tracks(value,saved,ids)
        mappings=saved.setting('audio_paths:'+scope,[])
        from file_status_cache import inspect, TTL
        statuses,hits,details=inspect(owner,{i:source.get(i) for i in ids},
                               refresh=value.get('refresh') is True,mappings=mappings,details=True,store=saved)
        now = time.time()
        fields=('logical_size','observed_location','checked_at','modified_at',
                'read_only','hidden','online_only','observed_path')
        response=jsonify(tracks={i:statuses[i]=='playable' for i in ids},
                       statuses=statuses,cached=hits,
                       fresh_for_ms={i:fresh_for_ms(statuses[i],details[i],now,TTL) for i in ids},
                       cloud={i:{'can_open':bool(details.get(i,{}).get('cloud_openable')),
                                 'state':details.get(i,{}).get('cloud_state','unknown')}
                              for i in ids if details.get(i,{}).get('playback_cloud')},
                       evidence={i:{field:details[i][field] for field in fields if field in details[i]}
                                 for i in ids if details[i]})
        response.headers['Cache-Control']='no-store'
        return response
    @app.post('/api/playback/open')
    def launch():
        value=body();identity=value.get('track_id')
        if not isinstance(identity,str) or not 1<=len(identity)<=200:raise ValueError('Choose a captured track')
        confirmed=value.get('confirm_cloud_open',False)
        if not isinstance(confirmed,bool):raise ValueError('Choose a supported cloud playback confirmation')
        saved=Store(owner.DATA/'workbench-sidecar.sqlite3')
        source,scope=tracks(value,saved,[identity])
        track=source.get(identity)
        if track is None:raise ValueError('This track is not in the selected library')
        mappings=saved.setting('audio_paths:'+scope,[])
        from cloud_file_status import provider_context,path_providers
        roots=provider_context()
        details=inspect_audio_details(track,mappings,roots)
        path=details['open_candidate']
        if path is None:
            if details['providers']&1:
                raise ValueError('This file is not available locally. Make this single track available in Dropbox or rekordbox, then refresh.')
            raise ValueError('Audio file unavailable at the recorded library paths')
        key=consent_key(value,identity,scope,mappings,path)
        if confirmed:
            token=value.get('confirmation_token')
            with intent_lock:
                entry=intents.pop(token,None) if isinstance(token,str) and len(token)<=128 else None
            if not entry or entry[0]!=key or not 0<=time.monotonic()-entry[1]<=120:
                raise ValueError('Cloud playback details changed or confirmation expired. Choose Play again.')
        elif details['playback_cloud']:
            token=secrets.token_urlsafe(32)
            with intent_lock:
                for old in list(intents):
                    if time.monotonic()-intents[old][1]>120:intents.pop(old,None)
                while len(intents)>=128:intents.pop(next(iter(intents)))
                intents[token]=(key,time.monotonic())
            providers=path_providers(path,roots)
            return jsonify(opened=False,confirmation_required=True,confirmation_token=token,
                           cloud_provider='dropbox' if 'dropbox' in providers else 'google_drive' if 'google_drive' in providers else 'unknown',
                           title=str(track.get('title') or identity)[:200],cloud_state=details['cloud_state'])
        open_audio(path)
        return jsonify(opened=True,cloud_open_confirmed=confirmed)

    from preview_waveform import register_waveform
    register_waveform(app,preview.open_file)

"""Open a captured audio path through the local desktop's default association."""
from collections import Counter, OrderedDict
import ffmpeg_decoder
import ipaddress
from itertools import islice
import os
from pathlib import Path
import re
import subprocess
import sys
import stat
import stored_json
import secrets
import time
import unicodedata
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


def file_type(value):
    """The lowercase audio suffix a recorded location names, read from the text alone."""
    if not isinstance(value,str):return None
    if value.lower().startswith('file:'):
        try:value=unquote(urlsplit(value).path)
        except ValueError:return None
    suffix=os.path.splitext(re.split(r'[\\/]',value)[-1])[1].lower()
    return suffix if suffix in AUDIO_EXTENSIONS else None


def playback_file_type(track, observed_path=None):
    """The file type the player would receive, without touching the file.

    The path last found on disk decides. Otherwise every recorded location
    must name the same audio type; when they differ, the type is unknown.
    """
    if observed_path:
        return file_type(str(observed_path))
    if not isinstance(track,dict):return None
    types={file_type(track.get(key)) for key in PATH_FIELDS if track.get(key)}-{None}
    return types.pop() if len(types)==1 else None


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


# Where each library layout keeps a cue's start, loop end, kind, name and colour.
CUE_SOURCES={'workspace':('InMsec','OutMsec','Kind','Comment',None),
             'native':('in_ms','out_ms','kind','label',None),
             'xml':('Start','End','Num','Name','rgb'),
             'saved':('seconds','end','kind','name','color')}
HOT_LETTERS='ABCDEFGHIJKLMNOP'
MAX_CUE_NAME=40
# Only explicit index/RGB pairs compared against Rekordbox 7.2.20 Windows XML.
# See docs/TRACK-PLAYBACK.md. Not a fallback for unset cues or a mapping of Color.
NATIVE_HOT_CUE_RGB={
    1:'#305aff', 5:'#50b4ff', 9:'#00e0ff', 14:'#1fa392',
    22:'#28e214', 36:'#ff8c00', 42:'#e62828', 49:'#de44cf',
    56:'#b432ff', 60:'#aa72ff', 62:'#6473ff',
}


def cue_name(value):
    """A short single-line label: no control, format or direction characters."""
    if not isinstance(value,str):return ''
    # Joiners stay: emoji sequences and Persian or Indic words need them.
    text=''.join(' ' if c.isspace() else c for c in value[:400]
                 if c in '\t\n\r\u200c\u200d' or unicodedata.category(c) not in ('Cc','Cf'))
    text=' '.join(text.split())
    return text if len(text)<=MAX_CUE_NAME else text[:MAX_CUE_NAME-1].rstrip()+'…'


def cue_colour(value):
    """#rrggbb from stored text or exported XML Red, Green and Blue bytes; anything else is no colour."""
    if isinstance(value,dict):
        parts=[value.get(name) for name in ('Red','Green','Blue')]
        if not all(isinstance(part,str) and re.fullmatch(r'[0-9]{1,3}',part) and int(part)<=255 for part in parts):return None
        return '#'+''.join(format(int(part),'02x') for part in parts)
    return value.lower() if isinstance(value,str) and re.fullmatch(r'#[0-9a-fA-F]{6}',value) else None


def cue_number(value):
    if type(value) in (int,float):return value
    if not isinstance(value,str) or not 0<len(value)<=32:return None
    try:return float(value)
    except ValueError:return None


def cue_fields(entries, source):
    """Bounded raw details (start, end, kind, name, colour, letter) as one layout records them."""
    if not isinstance(entries,(list,tuple)):
        return ()
    time_field,end_field,kind_field,name_field,colour_field=CUE_SOURCES[source]
    timing=[]
    for entry in islice(entries,MAX_PLAYBACK_CUES*4):
        if not isinstance(entry,dict):
            continue
        value=cue_number(entry.get(time_field))
        if value is None:continue
        kind=entry.get(kind_field,-1 if source=='xml' else None)
        if type(kind) is not int:
            if isinstance(kind,str) and re.fullmatch(r'-?[0-9]{1,2}',kind):kind=int(kind)
            elif not isinstance(kind,str) or kind not in CUE_KINDS:kind=None
        colour=cue_colour(entry if colour_field=='rgb' else entry.get(colour_field)) if colour_field else None
        if source in ('native','workspace') and type(kind) is int and kind in HOT_NUMBERS:
            index=entry.get('ColorTableIndex' if source=='workspace' else 'color_table_index')
            if type(index) is int:colour=NATIVE_HOT_CUE_RGB.get(index)
        letter=entry.get('letter') if source=='saved' else None
        timing.append((value,kind,cue_number(entry.get(end_field)),cue_name(entry.get(name_field)),colour,
                       letter if isinstance(letter,str) and len(letter)==1 and letter in HOT_LETTERS else None))
    return timing


def cue_times(fields, layout):
    """Normalize bounded cue details for one selected track, in time order."""
    scale=1000 if layout=='native' else 1
    markers={}
    for value,kind,end,name,colour,letter in fields:
        if not 0<=value<=2**53-1:
            continue
        if layout=='saved':
            kind=kind if isinstance(kind,str) and kind in CUE_KINDS else 'cue'
        else:
            hot=XML_HOT_NUMBERS if layout=='xml' else HOT_NUMBERS
            slot=(kind if layout=='xml' else HOT_NUMBERS.get(kind)) if type(kind) is int and kind in hot else None
            if type(kind) is not int:kind='cue'
            elif kind==(-1 if layout=='xml' else 0):kind='memory'
            elif slot is not None:kind='hot'
            else:kind='cue'
            letter=HOT_LETTERS[slot] if slot is not None else None
        cue={'seconds':value/scale,'kind':kind}
        if kind=='hot' and letter:cue['letter']=letter
        if type(end) in (int,float) and value<end<=2**53-1:cue['end']=end/scale
        if colour:cue['color']=colour
        if name:cue['name']=name
        markers.setdefault((cue['seconds'],kind,letter) if 'letter' in cue else (cue['seconds'],kind,cue.get('end')),cue)
        if len(markers)==MAX_PLAYBACK_CUES:break
    return sorted(markers.values(),key=lambda cue:(cue['seconds'],cue['kind'],cue.get('letter',''),cue.get('end',-1)))


def xml_playback_cue_times(marks):
    return cue_times(cue_fields(marks,'xml'),'xml')


def _xml_milliseconds(value):
    """Read exact whole milliseconds from decimal XML seconds, without float rounding."""
    if not isinstance(value,str) or not re.fullmatch(r'[0-9]{1,13}(?:\.[0-9]{1,20})?',value):
        return None
    seconds,_,fraction=value.partition('.')
    if fraction[3:].strip('0'):
        return None
    milliseconds=int(seconds)*1000+int(fraction[:3].ljust(3,'0'))
    return milliseconds if milliseconds<=2**53-1 else None


def workspace_cue_fields(entries, marks):
    """Use explicit RGB only for unique exact cues on the same validated workspace track."""
    fields=cue_fields(entries,'workspace')
    limit=MAX_PLAYBACK_CUES*4
    if not isinstance(marks,(list,tuple)) or len(marks)>limit or not fields or len(entries)>limit:
        return fields

    kinds={str(number):kind for kind,number in HOT_NUMBERS.items()}
    kinds['-1']=0
    evidence={}
    for mark in marks:
        if not isinstance(mark,dict):
            continue
        slot=mark.get('Num')
        kind=kinds.get(slot) if isinstance(slot,str) else None
        start=_xml_milliseconds(mark.get('Start'))
        if start is None or kind is None:
            continue
        key=(start,kind)
        if key in evidence:
            evidence[key]=None  # Duplicate slot/time is ambiguous, even if one colour is missing.
            continue
        end=_xml_milliseconds(mark.get('End'))
        marker_type=mark.get('Type')
        matches_point=marker_type=='0' and 'End' not in mark
        matches_loop=marker_type=='4' and end is not None and end>start
        evidence[key]=(end,cue_colour(mark)) if matches_point or matches_loop else None

    counts=Counter((start,kind) for start,kind,*_ in fields)
    result=[]
    for start,kind,end,name,colour,letter in fields:
        key=(start,kind)
        match=evidence.get(key)
        if match is not None and counts[key]==1:
            # Native rows use -1 (or no value) for the end of a point cue.
            if ((end in (None,-1) and match[0] is None)
                    or (end is not None and end>start and end==match[0])):
                colour=match[1] or colour
        result.append((start,kind,end,name,colour,letter))
    return result


def track_cue_fields(track):
    stored=track.get('playback_cues')
    if isinstance(stored,tuple):
        return stored
    if stored:
        return cue_fields(stored,'saved'),'saved'
    return cue_fields(track.get('cues'),'native'),'native'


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
        metadata = stored_json.find(folder, 'comparison.json', 'metadata.json') or folder/'metadata.json'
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
                selected={}
                for i in ids:
                    if i not in rows:
                        continue
                    row=rows[i]
                    marks=row.get('xml_marks') if row.get('october_xml') else None
                    selected[i]={**row,'playback_cues':(workspace_cue_fields(cues.get(i),marks),'native')}
                rows=selected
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

    @app.get('/api/playback/preview/<identity>/decoded')
    def stream_decoded_preview(identity):
        return preview.stream(app,identity,decoded=True)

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
        # File types of the tracks found on this computer, so the page can mark those this browser cannot play.
        formats={i:kind for i in ids if statuses[i]=='playable' and not details[i].get('playback_cloud')
                 and (kind:=playback_file_type(source.get(i),details[i].get('observed_path')))}
        extra={}
        if formats:
            # Only whether FFmpeg was found, never where. The answer is remembered; a missing one for a minute.
            extra=dict(formats=formats,ffmpeg=ffmpeg_decoder.locate() is not None)
        response=jsonify(tracks={i:statuses[i]=='playable' for i in ids},
                       statuses=statuses,cached=hits,
                       fresh_for_ms={i:fresh_for_ms(statuses[i],details[i],now,TTL) for i in ids},
                       cloud={i:{'can_open':bool(details.get(i,{}).get('cloud_openable')),
                                 'state':details.get(i,{}).get('cloud_state','unknown')}
                              for i in ids if details.get(i,{}).get('playback_cloud')},
                       evidence={i:{field:details[i][field] for field in fields if field in details[i]}
                                 for i in ids if details[i]},**extra)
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
    register_waveform(app,preview.open_file,preview.open_decoded)

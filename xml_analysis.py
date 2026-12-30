"""Read metadata-only rekordbox XML from any supported export version."""
from datetime import datetime,timezone
from hashlib import sha256
import json
from pathlib import Path
from xml.parsers import expat

from engine import parse_xml,is_auto
from media import file_record
from metadata_export import track
from migration_readiness import finite
from report_files import save_json
import resource_policy
import stored_json
from track_playback import xml_playback_cue_times
from track_tags import xml_colour,xml_colour_support


def analyze_xml(source,output,progress,display_name=None):
    """Read one collection XML. ``display_name`` labels an uploaded copy and is never used as a path."""
    source,output=Path(source),Path(output);before=file_record(source)
    if before['cloud_only']:raise ValueError('Make this XML available locally before reading it')
    if before['size']>resource_policy.caps()['xml_input_bytes']:raise ValueError('XML exceeds the 4 GB analysis limit')
    warning=resource_policy.xml_preflight(source,before['size'],progress)
    records,references,version,digest=parse_xml(source,progress)
    resolved=iter(references)
    tracks=[];invalid_ratings=0
    for count,(identity,record) in enumerate(records.items()):
        if count%2000==0:progress(35+int(30*count/len(records)),'Reading XML track and cue records')
        a=record['attrs'];marks=record['marks'];rating=None
        try:
            raw=float(a['Rating']);rating=raw/51 if raw in (0,51,102,153,204,255) else None
        except (KeyError,ValueError):pass
        auto=sum(is_auto({'Comment':m.get('Name','')}) for m in marks)
        t=track({'id':identity,'title':a.get('Name'),'artist':a.get('Artist'),'album':a.get('Album'),'genre':a.get('Genre'),
                 'year':a.get('Year'),'bpm':a.get('AverageBpm'),'duration':a.get('TotalTime'),'rating':rating,'label':a.get('Label'),
                 'composer':a.get('Composer'),'play_count':a.get('PlayCount'),'date_added':a.get('DateAdded'),'bitrate':a.get('BitRate'),
                 'size':a.get('Size'),'sample_rate':a.get('SampleRate'),'current_path':a.get('Location'),'manual_cues':len(marks)-auto,'auto_cues':auto,
                 'comment':a.get('Comments'),'tonality':a.get('Tonality'),**xml_colour(a.get('Colour'))})
        t.update(cues=None,raw_tags={'year':a.get('Year'),'bpm':a.get('AverageBpm'),'duration':a.get('TotalTime'),'rating':rating},uuid=None,isrc=a.get('ISRC',''),
                 xml_bpm=finite(a.get('AverageBpm')),grid_bpms=list(record['grid_bpms']),tempo_markers=record['tempo'])
        markers=xml_playback_cue_times(marks)
        if markers:
            t['playback_cues']=markers
        # Preserve distinctions in all exported catalog fields, including ones not displayed by Workbench.
        fields={k:v for k,v in a.items() if k not in ('TrackID','Location')}
        t['cleanup_metadata']=sha256(json.dumps(fields,sort_keys=True).encode()).hexdigest()
        if a.get('Rating') and rating is None:
            t['cleanup_links']=['unknown_metadata']
            invalid_ratings+=1
        tracks.append(t)
        # Keep input order while releasing this track's raw attributes and marks.
        record.clear()
    records.clear()
    lookup={t['id']:t for t in tracks};playlists=[];stack=[];scope='';unresolved=0;unsupported_keys=set()
    parser=expat.ParserCreate()
    def start(name,attrs):
        nonlocal scope,unresolved
        if name in ('COLLECTION','PLAYLISTS'):scope=name
        if scope!='PLAYLISTS':return
        if name=='NODE':
            identity='xml-playlist:'+str(len(playlists));p={'id':identity,'name':attrs.get('Name',''),'parent':stack[-1]['id'] if stack else '',
                'folder':attrs.get('Type')=='0','tracks':[],'key_type':attrs.get('KeyType','0'),'smart':False}
            playlists.append(p);stack.append(p)
        elif name=='TRACK':
            # The first pass resolved each key against the complete collection, in document order.
            identity=next(resolved,None)
            if not stack:
                unresolved+=1
                return
            p=stack[-1]
            if p['key_type'] not in ('0','1'):unsupported_keys.add(p['key_type'])
            if identity in lookup:p['tracks'].append(identity);lookup[identity]['playlists'].append(p['name'])
            else:unresolved+=1
    def end(name):
        nonlocal scope
        if name=='NODE' and scope=='PLAYLISTS' and stack:stack.pop()
        if name in ('COLLECTION','PLAYLISTS'):scope=''
    def reject(*args):raise ValueError('DTD and entity declarations are unsupported')
    parser.StartElementHandler=start;parser.EndElementHandler=end;parser.StartDoctypeDeclHandler=reject;parser.EntityDeclHandler=reject
    second_digest=sha256()
    with source.open('rb') as stream:
        while chunk:=stream.read(2*1024**2):
            second_digest.update(chunk);parser.Parse(chunk,False)
            progress(70,'Reading XML track and cue records')
        parser.Parse(b'',True)
    if file_record(source)!=before or second_digest.hexdigest()!=digest:raise ValueError('The XML changed while being read; capture it again')
    lookup.clear();references.clear()
    # Publish the summary only after the metadata is saved. An interrupted write
    # keeps any previous complete report intact.
    progress(75,'Reading XML track and cue records')
    captured=datetime.now(timezone.utc).isoformat();output.mkdir(parents=True,exist_ok=True)
    metadata={'schema':1,'source_kind':'rekordbox XML metadata export','scope':'xml','version':version or None,'captured':captured,'scope_key':'capture:'+output.name,
              'colour_edit_support':xml_colour_support(),'tracks':tracks,'playlists':playlists,'asset_references':[],'capabilities':{'cue_positions':False,'playlist_order':True,'analysis_references':False,'history_details':False,'history_order':False},
              'cleanup_coverage':{'version':1,'scope':'xml','complete':not unresolved and not unsupported_keys,
                                  'gaps':['unresolved_playlist_links'] if unresolved or unsupported_keys else []},
              'cue_basis':'Counts of exported XML markers only; absence in XML does not establish absence in the native library.'}
    # One compressed document. An XML source has no separate comparison document: readers that
    # look for one fall back to this.
    progress(80,'Reading XML track and cue records')
    stored_json.save(output,'metadata.json',metadata,stream_rows=True)
    progress(90,'Reading XML track and cue records')
    counters={'tracks':len(tracks),'artists':len({t['artist'].casefold() for t in tracks if t['artist']}),'albums':len({t['album'].casefold() for t in tracks if t['album']}),
              'genres':len({t['genre'].casefold() for t in tracks if t['genre']}),'playlists':sum(not p['folder'] for p in playlists),
              'bpm_known':sum(t['bpm'] is not None for t in tracks),'duration_known':sum(t['duration'] is not None for t in tracks),
              'total_duration_seconds':sum(t['duration'] or 0 for t in tracks),'unresolved_playlist_references':unresolved,'unsupported_playlist_key_types':len(unsupported_keys),
              'invalid_ratings':invalid_ratings}
    report={'id':output.name,'created':captured,'source':str(source),'version_hint':version,'format':'rekordbox '+(version or '(version unspecified)')+' XML metadata',
            'read_status':'checked','source_writes':False,'database':None,'xml':{'counters':counters,'sha256':digest},'metadata_available':True,'track_paths_available':False,
            'messages':[{'level':'info','text':'Read-only XML metadata statistics. No native v5 .edb records were decoded. Missing fields remain unknown; XML may cover only part of the library. Generate an offline explorer for genre, BPM, duration and artist tables.'}],
            'footprint':{'bytes':before['size'],'files':1,'cloud_placeholders':0,'extensions':[{'extension':'.xml','files':1,'bytes':before['size']}]}}
    if display_name:report['name']=display_name
    if warning:
        report['messages'].append({'level':'warning','text':str(warning),'message_key':warning.key,'message_params':warning.params})
    if unresolved:
        report['messages'].append({'level':'warning','text':str(unresolved)+' playlist references could not be resolved. Their membership is incomplete; no track identity was guessed.'})
    if unsupported_keys:
        report['messages'].append({'level':'warning','text':'Unsupported playlist key types: '+', '.join(sorted(unsupported_keys))})
    progress(95,'Reading XML track and cue records')
    save_json(output/'report.json',report)
    return report

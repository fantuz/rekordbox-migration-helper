"""Typed, stable ordering before pagination; missing values always come last."""
from math import isfinite
import re

NUMERIC={'year','rating','bpm','duration','position','sequence','tracks','common_tracks','jaccard',
         'playlists','saved_sessions','saved_entries','bpm_delta','plays','same_saved_order','track_count','pair_count','candidate_count','physical_files'}
TRACK_FIELDS=('title','artist','album','genre','year','rating','bpm','duration','file_status')
STATUS={'playable':0,'missing':1,'inaccessible':2,'unverified':3}

def natural_text_key(value):
    """Sort digit runs numerically without converting arbitrary identifiers to ints."""
    if value in (None,''):return None
    return tuple((len(part.lstrip('0')),part.lstrip('0')) if index%2 else part
                 for index,part in enumerate(re.split(r'([0-9]+)',str(value).casefold())))


def ordered(rows,field='',direction='asc',allowed=TRACK_FIELDS,value_key=None):
    if field not in ('',*allowed) or direction not in ('asc','desc'):
        raise ValueError('Choose a supported collection sort')
    if not field:return list(rows)
    def key(row):
        value=row.get(field)
        if field=='file_status':return STATUS.get(value)
        if field in NUMERIC:
            return value if isinstance(value,(int,float)) and isfinite(value) else None
        return str(value).casefold() if value not in (None,'') else None
    if value_key is not None:key=value_key
    known=[];missing=[]
    for row in rows:
        value=key(row)
        if value is None:missing.append(row)
        else:known.append((value,row))
    return [row for _,row in sorted(known,key=lambda item:item[0],reverse=direction=='desc')]+missing

def scan_statuses(store,snapshot):
    identity=snapshot.get('id','')
    source=identity if identity.startswith(('capture:','snapshot:')) else 'snapshot:'+identity
    with store.connection() as db:
        return {r['track_id']:r['status'] for r in db.execute(
            'SELECT track_id,status FROM file_health_records WHERE source=?',(source,))}

def with_status(rows,statuses,identity='id'):
    return [{**row,'file_status':statuses.get(str(row.get(identity,'')))} for row in rows]

def page_result(result,args,allowed,page_size=50,statuses=None,identity='track_id',full=False):
    rows=result['rows']
    if statuses is not None:rows=with_status(rows,statuses,identity)
    rows=ordered(rows,args.get('sort',''),args.get('direction','asc'),allowed)
    try:offset=max(0,int(args.get('offset',0)))
    except (TypeError,ValueError,OverflowError):raise ValueError('Choose a valid page offset') from None
    return {**result,'rows':rows if full else rows[offset:offset+page_size],
            'total':len(rows),'offset':offset,'sort':args.get('sort',''),
            'direction':args.get('direction','asc'),'sort_scope':'collection',
            'file_status_basis':'Last saved File health scan; unchecked tracks sort last'}

"""Read-only local insight APIs and explicitly retained report/download actions."""
from collections import OrderedDict
import csv
import unicodedata
from io import StringIO
import json
from threading import RLock

from flask import jsonify,request

from collection_sources import shared
from onetagger_catalog_ids import catalog_ids_for_tracks
from track_identity import beatport_id_query
from result_order import scan_statuses
from dj_insights import InsightIndex,ranking,bubbles,tonalities
from workbench_store import Store
import cloud_analysis
import shared_library
import track_browse_facets


def spreadsheet_cell(value):
    """Return a CSV cell that a spreadsheet shows as text. The offline explorer applies the same rule in the browser."""
    if value is None:return ''
    if isinstance(value,str):
        plain=value.lstrip()
        while plain and (plain[0].isspace() or unicodedata.category(plain[0]) in ('Cc','Cf')):plain=plain[1:]
        if plain.startswith(('=','+','-','@')) or value.startswith(('\t','\r','\n')):return "'"+value
    return value


# Answers derived from one cached index, kept per index. A saved snapshot is never changed, and the
# index key names its digest and cloud locations, so an answer stays right while its index is kept.
# Each one is a page or a summary, small next to the index, and at most two indexes are kept.
DERIVED_LIMIT=16


def derived_key(kind,args):
    """The filters an answer depends on; values the route adds itself (leading '_') are left out."""
    return kind,json.dumps({k:v for k,v in args.items() if not k.startswith('_')},sort_keys=True,default=str)


def register(owner):
    app=owner.app;cache=OrderedDict();guard=RLock()
    def clear_cache():
        with guard:cache.clear()
    owner.clear_insight_cache=clear_cache
    def store():return Store(owner.DATA/'workbench-sidecar.sqlite3')
    def index_for(identity):
        working=store()
        with working.connection() as db:r=db.execute('SELECT digest,scope_key FROM snapshots WHERE id=?',(identity,)).fetchone()
        if r is None:
            with guard:
                for gone in [k for k in cache if k[1]==identity]:cache.pop(gone)
            raise ValueError('Choose a saved snapshot for DJ insights. Save one in Library lab or capture the loaded library.')
        cloud=cloud_analysis.context(owner,'snapshot:'+identity,{'scope_key':r['scope_key']},working)
        key=(str(owner.DATA.resolve()),identity,r[0],cloud_analysis.signature(cloud))
        with guard:
            # The index is a projection built by reading; the library itself stays shared.
            # Its rows all stay alive, so the cycle collector waits until they are built.
            if key not in cache:
                with shared_library.collector_paused():cache[key]=InsightIndex(shared(owner,'snapshot:'+identity),cloud)
                cache[key].derived=OrderedDict()
            cache.move_to_end(key)
            while len(cache)>2:cache.popitem(last=False)
            return cache[key]
    def remembered(index,kind,args,compute):
        """Return the answer for these filters, computing it once per index.

        Answers that read state kept outside the snapshot (catalog IDs for a Beatport search) are not kept.
        """
        if '_catalog_ids' in args:return compute()
        key=derived_key(kind,args)
        with guard:
            if key in index.derived:
                index.derived.move_to_end(key);return index.derived[key]
        value=compute()
        with guard:
            index.derived[key]=value
            while len(index.derived)>DERIVED_LIMIT:index.derived.popitem(last=False)
        return value

    def filters(values,index=None):
        args=dict(values)
        if isinstance(args.get('path'),str):
            try:args['path']=json.loads(args['path'])
            except (TypeError,ValueError):raise ValueError('Invalid bubble branch path')
        if len(str(args.get('q','')))>1000:raise ValueError('Keep insight searches within 1,000 characters')
        if index is not None and beatport_id_query(args.get('q','')) is not None:
            args['_catalog_ids']=catalog_ids_for_tracks(store(),index.scope_key)
        return args

    def rank_args(values,index):
        args=filters(values,index)
        saved=store()
        if args.get('track_facets')=='1' or track_browse_facets.filters(args):
            source='snapshot:'+args.get('snapshot','')
            args['_browse_evidence']=track_browse_facets.evidence(saved,source,index.scope_key)
            args['_file_statuses']={key:state[0] for key,state in args['_browse_evidence'][0].items()}
        else:
            args['_file_statuses']=scan_statuses(saved,{'id':args.get('snapshot','')})
        return args

    @app.get('/api/insights/options')
    def options():
        index=index_for(request.args.get('snapshot',''));notation=request.args.get('key_notation','source');hide=request.args.get('hide_metadata_sidecars',False)
        result=remembered(index,'options',{'key_notation':notation,'hide_metadata_sidecars':hide},lambda:index.options(notation,hide))
        return jsonify(**result,colour_meanings=store().setting('colour_meanings',{}))

    @app.get('/api/insights/tracks')
    def tracks():
        index=index_for(request.args.get('snapshot',''));args=rank_args(request.args,index)
        statuses=args.pop('_file_statuses');compact=request.args.get('presentation')=='bubbles'
        # File health scans change after a snapshot is saved. The kept page has none; the last scan is
        # added to its rows below. Only an order by file status depends on them, so that order is not kept.
        if args.get('sort')=='file_status' or '_browse_evidence' in args:
            result=ranking(index,{**args,'_file_statuses':statuses},compact=compact)
        else:result=remembered(index,'tracks',args,lambda:ranking(index,args,compact=compact))
        catalog=catalog_ids_for_tracks(store(),index.scope_key,[row['id'] for row in result['rows']])
        return jsonify({**result,'rows':[{**row,'file_status':statuses.get(row['id']),'catalog_ids':catalog.get(row['id'],{})} for row in result['rows']]})

    @app.get('/api/insights/bubbles')
    def bubble_groups():
        index=index_for(request.args.get('snapshot',''))
        args=filters(request.args,index)
        return jsonify(remembered(index,'bubbles',args,lambda:bubbles(index,args)))

    @app.get('/api/insights/tonality')
    def tonality_groups():
        index=index_for(request.args.get('snapshot',''))
        args=filters(request.args,index)
        return jsonify(remembered(index,'tonality',args,lambda:tonalities(index,args)))

    @app.post('/api/insights/colour-meanings')
    def colour_meanings():
        body=request.get_json(silent=True) or {};options=index_for(body.get('snapshot','')).options();values=body.get('meanings')
        if not isinstance(values,dict):raise ValueError('Choose colour labels to save locally')
        allowed={r['hex'] or r['key'] for r in options['colours'] if r['status']=='assigned'};saved=store().setting('colour_meanings',{})
        for key,label in values.items():
            if key not in allowed or not isinstance(label,str) or len(label)>120 or any(ord(c)<32 for c in label):raise ValueError('Colour meanings use up to 120 characters for assigned colours in this snapshot')
            if label.strip():saved[key]=label.strip()
            else:saved.pop(key,None)
        store().set_setting('colour_meanings',saved)
        return jsonify(meanings=saved,note='Local legend only; no rekordbox colour, track tag or source file is changed')

    @app.get('/api/insights/tracks.csv')
    def download_csv():
        index=index_for(request.args.get('snapshot',''))
        result=ranking(index,rank_args(request.args,index),all_rows=True)
        columns=('id','title','artist','album','genre','family','year','tonality','color_name','color_hex','color_status','bpm','rating','duration','size','format',
                 'plays','play_count','manual_cues','auto_cues','analysed','date_added','evidence_last_date','reason')
        stream=StringIO(newline='');writer=csv.writer(stream);writer.writerow((*columns,'usage_evidence'))
        for row in result['rows']:writer.writerow([spreadsheet_cell(row.get(field)) for field in columns]+[result['context']['basis_label']])
        return app.response_class('\ufeff'+stream.getvalue(),mimetype='text/csv',headers={'Content-Disposition':'attachment; filename="dj-insights.csv"'})

    @app.post('/api/insights/report')
    def save_report():
        body=request.get_json(silent=True) or {};args=body.get('filters',{})
        if not isinstance(args,dict):raise ValueError('Choose valid insight filters')
        identity=body.get('snapshot','');index=index_for(identity)
        args=rank_args({**args,'snapshot':identity},index);args.pop('offset',None)
        result=ranking(index,args,limit=200)
        summary={**result['result_stats'],'perspective':result['title'],'scope':result['scope_stats'],
                 'evidence':result['context'],'filters':{k:v for k,v in args.items() if not k.startswith('_')},'eligible_entries':result['eligible'],
                 'retained_track_rows':len(result['rows']),'row_limit':200,
                 'note':'Retains the first 200 ranked/sample rows, plus full view counts and filters. CSV downloads can include the complete matching view.'}
        rows=[{**r,'section':'track_insight','track_id':r['id'],'detail':r['reason'] or result['context']['basis_label']} for r in result['rows']]
        report=store().save_report('DJ insights',[identity],summary,rows)
        return jsonify(**report,download='/api/lab/reports/'+report['id']+'/download')

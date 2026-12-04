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


def spreadsheet_cell(value):
    """Return a CSV cell that a spreadsheet shows as text. The offline explorer applies the same rule in the browser."""
    if value is None:return ''
    if isinstance(value,str):
        plain=value.lstrip()
        while plain and (plain[0].isspace() or unicodedata.category(plain[0]) in ('Cc','Cf')):plain=plain[1:]
        if plain.startswith(('=','+','-','@')) or value.startswith(('\t','\r','\n')):return "'"+value
    return value


def register(owner):
    app=owner.app;cache=OrderedDict();guard=RLock()
    def clear_cache():
        with guard:cache.clear()
    owner.clear_insight_cache=clear_cache
    def store():return Store(owner.DATA/'workbench-sidecar.sqlite3')
    def index_for(identity):
        working=store()
        with working.connection() as db:r=db.execute('SELECT digest,scope_key FROM snapshots WHERE id=?',(identity,)).fetchone()
        if r is None:raise ValueError('Choose a saved snapshot for DJ insights. Save one in Library lab or capture the loaded library.')
        cloud=cloud_analysis.context(owner,'snapshot:'+identity,{'scope_key':r['scope_key']},working)
        key=(str(owner.DATA.resolve()),identity,r[0],cloud_analysis.signature(cloud))
        with guard:
            # The index is a projection built by reading; the library itself stays shared.
            # Its rows all stay alive, so the cycle collector waits until they are built.
            if key not in cache:
                with shared_library.collector_paused():cache[key]=InsightIndex(shared(owner,'snapshot:'+identity),cloud)
            cache.move_to_end(key)
            while len(cache)>2:cache.popitem(last=False)
            return cache[key]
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
        args['_file_statuses']=scan_statuses(store(),{'id':args.get('snapshot','')})
        return args

    @app.get('/api/insights/options')
    def options():return jsonify(**index_for(request.args.get('snapshot','')).options(request.args.get('key_notation','source'),request.args.get('hide_metadata_sidecars',False)),colour_meanings=store().setting('colour_meanings',{}))

    @app.get('/api/insights/tracks')
    def tracks():
        index=index_for(request.args.get('snapshot',''))
        result=ranking(index,rank_args(request.args,index),compact=request.args.get('presentation')=='bubbles')
        catalog=catalog_ids_for_tracks(store(),index.scope_key,[row['id'] for row in result['rows']])
        for row in result['rows']:row['catalog_ids']=catalog.get(row['id'],{})
        return jsonify(result)

    @app.get('/api/insights/bubbles')
    def bubble_groups():
        index=index_for(request.args.get('snapshot',''))
        return jsonify(bubbles(index,filters(request.args,index)))

    @app.get('/api/insights/tonality')
    def tonality_groups():
        index=index_for(request.args.get('snapshot',''))
        return jsonify(tonalities(index,filters(request.args,index)))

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

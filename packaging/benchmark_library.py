"""CI-only synthetic 33k/100k budgets: the duplicate query, and the views of a saved snapshot."""
import argparse
import json
import os
from pathlib import Path
import sys
import tempfile
from time import perf_counter
import tracemalloc
from types import SimpleNamespace

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))


class SyntheticCatalog(SimpleNamespace):
    def cue_summary(self,identity):return {'total':0,'auto':0,'other':0}


def synthetic(count):
    tracks={};descriptions={};matches={}
    for index in range(count):
        identity=str(index)
        tracks[identity]={'track_id':identity,'title':'Synthetic '+identity,'artist':'Artist '+str(index%600),
                          'duration_seconds':180+index%300,'rating':index%6,'play_count':index%8,
                          'october_xml':True,'genre':'Genre '+str(index%20),'album':'Album '+str(index%300),
                          'label':'Label','current_path':'/synthetic/'+identity+'.mp3','bpm':120+index%20,
                          'bitrate':320,'playlist_ids':['all']}
        matches[identity]={'status':'found'}
        if index%3:
            keeper=str(index-index%3);pair=keeper+'~'+identity
            descriptions[pair]={'id':pair,'a':keeper,'b':identity,'keeper':keeper,
                                'title':tracks[keeper]['title'],'artist':tracks[keeper]['artist'],
                                'category':'review' if index%7==0 else 'ready',
                                'evidence':{'metadata_agrees':True,'rated':bool(index%6),
                                            'recorded_path_agrees':False,'grid_agrees':True}}
    return {'catalog':SyntheticCatalog(tracks=tracks,descriptions=descriptions,policy='newest'),
            'decisions':{},'held_pairs':{},'media_verifications':{},'inventory':{'matches':matches}}


def measure(count,in_scope,media_evidence):
    from pair_query import page
    session=synthetic(count)
    tracemalloc.start();started=perf_counter()
    first=page(session,{'filter':'all'},in_scope,media_evidence)
    cold=perf_counter()-started
    started=perf_counter()
    for offset in (40,80,120,160,200):
        page(session,{'filter':'all','offset':str(offset),'view':'groups' if offset==200 else ''},in_scope,media_evidence)
    warm=(perf_counter()-started)/5
    peak=tracemalloc.get_traced_memory()[1];tracemalloc.stop()
    builds=session['catalog']._pair_query_cache.builds
    if first['total']!=len(session['catalog'].descriptions) or builds!=1:
        raise AssertionError('Pagination rebuilt its graph or lost candidates')
    # Generous cross-runner ceilings catch accidental quadratic work. The JSON
    # measurements, rather than a fragile microbenchmark speed ratio, show drift.
    if cold>60 or warm>10 or peak>600*1024**2:
        raise AssertionError('Synthetic duplicate query exceeded its CI budget')
    return {'tracks':count,'pairs':first['total'],'groups':first['groups'],
            'cold_query_seconds':round(cold,5),'warm_page_seconds_mean':round(warm,5),
            'incremental_peak_bytes':peak,'graph_builds':builds,
            'budgets':{'cold_seconds':60,'warm_seconds':10,'incremental_peak_bytes':600*1024**2}}


# The views most people open work on a saved snapshot. A first load decodes and classifies the
# whole library, so its budget grows with the library: about three times the value measured on
# a hosted runner. A repeated view and the header's two requests must not depend on its size:
# they measure a few milliseconds, and the budget is far below one decode of the library.
SNAPSHOT_BUDGETS={'first_load_seconds_per_1000_tracks':.2,'cached_repeat_seconds':.1,'header_request_seconds':.1}


def snapshot_library(count):
    """An invented library with recurring artists, folders and a share of same-title records."""
    from metadata_export import track
    tracks=[]
    for index in range(count):
        artist='Artist '+str(index%600);original=index-index%9 if index%9==8 else index
        root='D:/Music/' if index%4 else 'file://localhost/E:/Archive/'
        tracks.append(track({'id':str(index),'title':'Synthetic '+str(original),'artist':artist,'album':'Album '+str(index%300),
            'genre':'Genre '+str(index%20),'label':'Label '+str(index%40),'tonality':('8A','9A','10B','Am','F#m','')[index%6],
            'bpm':120+index%20,'duration':180+index%300,'rating':index%6,'play_count':index%8,'year':1990+index%35,
            'size_bytes':4_000_000+index,'bitrate':320,'date_added':'2026-01-%02d'%(1+index%28),
            'current_path':root+artist+'/'+str(index)+('.flac' if index%3 else '.mp3')}))
    return {'scope_key':'benchmark:'+str(count),'source_kind':'Synthetic benchmark library','playlists':[],'tracks':tracks,
            'capabilities':{'cue_positions':False,'playlist_order':False}}


def measure_snapshot_views(count,application):
    from urllib.parse import urlencode
    from workbench_store import Store
    saved=Store(application.DATA/'workbench-sidecar.sqlite3')
    started=perf_counter();identity=saved.save_snapshot(snapshot_library(count),'Benchmark '+str(count))['id'];save=perf_counter()-started
    source='snapshot:'+identity;saved.set_setting('collection_context',source)
    client=application.app.test_client()
    references={'source':source,'offset':0,'provider':'all','mode':'all','group_by':'none','key':'','q':'','sort':'title','direction':'asc'}
    views={'file_references_first_page':'/api/collection/references?'+urlencode(references),
           'file_references_second_page':'/api/collection/references?'+urlencode({**references,'offset':100}),
           'dj_insights_options':'/api/insights/options?'+urlencode({'snapshot':identity,'key_notation':'alpha','hide_unknown':0,'hide_metadata_sidecars':0}),
           'duplicate_facets':'/api/collection/duplicate-facets?'+urlencode({'source':source,'hide_metadata_sidecars':0})}
    def timed(url):
        started=perf_counter();response=client.get(url);elapsed=perf_counter()-started
        if response.status_code!=200:raise AssertionError('Benchmark request failed: '+url.split('?')[0]+' '+str(response.status_code))
        return elapsed,response
    first={name:round(timed(url)[0],5) for name,url in views.items()}
    repeats=[timed(views['file_references_first_page']) for _ in range(3)]
    repeat,response=min(elapsed for elapsed,_ in repeats),repeats[-1][1]
    if response.headers.get('X-Workbench-Cache')!='hit':raise AssertionError('A repeated collection view was computed again')
    if response.get_json()['total']!=count:raise AssertionError('File references lost records')
    # The header asks for these two on most page changes; the first request may decode the library.
    header={}
    for name,url in (('journeys','/api/journeys'),('library_preparation','/api/library-preparation?'+urlencode({'source':source}))):
        timed(url);header[name]=round(min(timed(url)[0] for _ in range(3)),5)
    allowed=SNAPSHOT_BUDGETS['first_load_seconds_per_1000_tracks']*count/1000
    if (max(first.values())>allowed or repeat>SNAPSHOT_BUDGETS['cached_repeat_seconds']
            or max(header.values())>SNAPSHOT_BUDGETS['header_request_seconds']):
        raise AssertionError('A snapshot view exceeded its CI budget: '+json.dumps({'first':first,'repeat':repeat,'header':header}))
    return {'tracks':count,'save_snapshot_seconds':round(save,5),'first_load_seconds':first,'cached_repeat_seconds':round(repeat,5),
            'header_request_seconds':header,'budgets':{**SNAPSHOT_BUDGETS,'first_load_seconds':allowed}}


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--output',type=Path,default=Path('ci-output/performance.json'))
    args=parser.parse_args()
    with tempfile.TemporaryDirectory(prefix='workbench-benchmark-') as workspace:
        os.environ['LIBRARY_WORKBENCH_DATA_DIR']=workspace
        import app as application
        results=[measure(count,application.in_scope,application.media_evidence) for count in (33000,100000)]
        snapshot_views=[measure_snapshot_views(count,application) for count in (33000,100000)]
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps({'status':'passed','scope':'Synthetic duplicate graph, real API filters, 40-row pages; '
                                               'saved-snapshot views over the real routes',
                                     'python':sys.version,'results':results,'snapshot_views':snapshot_views},indent=2),encoding='utf-8')
    print(json.dumps({'results':results,'snapshot_views':snapshot_views},indent=2))


if __name__=='__main__':main()

"""CI-only synthetic budgets: the duplicate query and saved-snapshot views at 33k/100k tracks, a 50,000-finding report, and 150k/250k-track availability and path-cache checks."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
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


# The views most people open work on a saved snapshot. The header decodes the library and every
# view classifies it once, so a first view grows with the library: 0.08 seconds per 1,000 tracks
# is the 8 seconds a 100,000-track library is allowed. The views take about 3 seconds there, but
# single runs on hosted runners reached 4.6 seconds, and a limit close to that fails by chance.
# Each first view is measured in two ways.
# In a new process that has only answered the header, nothing a view parses was read before:
# this is what a person waits for after starting the application. In this process, one view after
# the other, a later view finds the recorded paths already parsed by an earlier one. After that the
# decoded library is shared, so a request that only looks something up must not pay for a decode
# again: stars for five tracks, a later File references page, the Library intelligence options, a
# repeated view and the header's two requests are held to fixed limits at either size, far below
# one decode of the library. A Library lab page still merges working edits into every row, so its
# limit grows with the library. A second visit to Tonality or Bubbles asks for answers that the
# first visit computed, so its requests together are held to a fixed limit at either size (#199).
SNAPSHOT_BUDGETS={'first_load_seconds_per_1000_tracks':.08,'cached_repeat_seconds':.1,'header_request_seconds':.1,
                  'shared_read_seconds':.1,'later_page_seconds':.25,'library_lab_page_seconds_per_1000_tracks':.006,
                  'insight_revisit_seconds':.3}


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


def first_view(data,url):
    """Answer the header and then one view in this new process; print the seconds each took."""
    os.environ['LIBRARY_WORKBENCH_DATA_DIR']=str(data)
    import app as application
    client=application.app.test_client();seconds=[]
    for target in ('/api/journeys',url):
        started=perf_counter();response=client.get(target);seconds.append(round(perf_counter()-started,5))
        if response.status_code!=200 or response.headers.get('X-Workbench-Cache')=='hit':
            raise AssertionError('Benchmark request failed or was not computed: '+target.split('?')[0]+' '+str(response.status_code))
    print(json.dumps({'header':seconds[0],'view':seconds[1]}))


def first_view_in_new_process(template,url):
    """Time one view in a new process on its own copy of the data directory, so nothing is parsed or cached."""
    with tempfile.TemporaryDirectory(prefix='workbench-benchmark-view-') as folder:
        data=Path(folder)/'data';shutil.copytree(template,data)
        done=subprocess.run([sys.executable,str(Path(__file__).resolve()),'--first-view',url,'--data',str(data)],
                            cwd=ROOT,capture_output=True,text=True)
    if done.returncode:raise AssertionError('A first view failed in a new process: '+done.stderr[-2000:])
    return json.loads(done.stdout.strip().splitlines()[-1])


def measure_snapshot_views(count,application):
    from urllib.parse import urlencode
    from workbench_store import Store
    saved=Store(application.DATA/'workbench-sidecar.sqlite3')
    started=perf_counter();identity=saved.save_snapshot(snapshot_library(count),'Benchmark '+str(count))['id'];save=perf_counter()-started
    source='snapshot:'+identity;saved.set_setting('collection_context',source)
    # A copy of the data as it is before any view is asked for, for the new processes below.
    template=Path(tempfile.mkdtemp(prefix='workbench-benchmark-data-'))/'data';shutil.copytree(application.DATA,template)
    client=application.app.test_client()
    references={'source':source,'offset':0,'provider':'all','mode':'all','group_by':'none','key':'','q':'','sort':'title','direction':'asc'}
    def page(offset):return '/api/collection/references?'+urlencode({**references,'offset':offset})
    views={'file_references_first_page':page(0),
           'dj_insights_options':'/api/insights/options?'+urlencode({'snapshot':identity,'key_notation':'alpha','hide_unknown':0,'hide_metadata_sidecars':0}),
           'duplicate_facets':'/api/collection/duplicate-facets?'+urlencode({'source':source,'hide_metadata_sidecars':0})}
    stars=[str(count//2+step) for step in range(5)]
    reads={'ratings_five_tracks':'/api/ratings?'+urlencode([('source',source),*(('track_id',star) for star in stars)]),
           'library_intelligence_options':'/api/intelligence/options?'+urlencode({'snapshot':identity})}
    lab='/api/lab/tracks?'+urlencode({'snapshot':identity,'offset':30})
    # The requests static/insights.js sends when Tonality or Bubbles opens with its default filters.
    insight={'snapshot':identity,'basis':'saved','provider':'all','key_notation':'source','hide_unknown':0,'hide_metadata_sidecars':0}
    insight_options='/api/insights/options?'+urlencode(insight);insight={**insight,'perspective':'all'}
    revisits={'tonality':(insight_options,'/api/insights/tonality?'+urlencode(insight),'/api/insights/tracks?'+urlencode({**insight,'offset':0})),
              'bubbles':(insight_options,'/api/insights/bubbles?'+urlencode({**insight,'path':'[]','dimension':'family','metric':'tracks'}),
                         '/api/insights/tracks?'+urlencode({**insight,'path':'[]','offset':0,'presentation':'bubbles'}))}
    def timed(url):
        started=perf_counter();response=client.get(url);elapsed=perf_counter()-started
        if response.status_code!=200:raise AssertionError('Benchmark request failed: '+url.split('?')[0]+' '+str(response.status_code))
        return elapsed,response
    runs={}
    def best(name,url):
        # The smallest of three: one of them may include a pass of the cycle collector over the library.
        asked=[timed(url) for _ in range(3)];runs[name]=[round(elapsed,5) for elapsed,_ in asked]
        return min(runs[name]),asked[-1][1]
    allowed=SNAPSHOT_BUDGETS['first_load_seconds_per_1000_tracks']*count/1000
    # New processes first, while this one has not parsed anything either. A view over its limit is
    # measured once more in another new process and the smaller value counts, because one process
    # can lose a second to other work on a shared runner. Every measurement is recorded.
    new_process={};new_process_runs={};header_first=[]
    try:
        for name,url in views.items():
            measured=[first_view_in_new_process(template,url)]
            if measured[0]['view']>allowed:measured.append(first_view_in_new_process(template,url))
            new_process_runs[name]=[run['view'] for run in measured];new_process[name]=min(new_process_runs[name])
            header_first.extend(run['header'] for run in measured)
    finally:shutil.rmtree(template.parent,ignore_errors=True)
    first={'file_references_first_page':round(timed(views['file_references_first_page'])[0],5)}
    # Each later page is asked for once, so none of them comes from the result cache.
    later=[timed(page(offset)) for offset in (100,200,300)]
    later_page=round(min(elapsed for elapsed,_ in later),5)
    for offset,(_,response) in zip((100,200,300),later):
        value=response.get_json()
        if (value['offset'],value['total'],len(value['rows']))!=(offset,count,100):raise AssertionError('A later File references page lost records')
    first.update({name:round(timed(views[name])[0],5) for name in ('dj_insights_options','duplicate_facets')})
    repeats=[timed(views['file_references_first_page']) for _ in range(3)]
    repeat,response=min(elapsed for elapsed,_ in repeats),repeats[-1][1]
    if response.headers.get('X-Workbench-Cache')!='hit':raise AssertionError('A repeated collection view was computed again')
    if response.get_json()['total']!=count:raise AssertionError('File references lost records')
    shared={};answers={}
    for name,url in reads.items():shared[name],answers[name]=best(name,url)
    if ([row['track_id'] for row in answers['ratings_five_tracks'].get_json()['rows']]!=stars
            or 'playlists' not in answers['library_intelligence_options'].get_json()):
        raise AssertionError('A shared read returned other records')
    lab_page,response=best('library_lab_page',lab)
    if (response.get_json()['total'],len(response.get_json()['rows']))!=(count,30):raise AssertionError('The Library lab page lost records')
    # The header asks for these two on most page changes; the first request may decode the library.
    header={}
    for name,url in (('journeys','/api/journeys'),('library_preparation','/api/library-preparation?'+urlencode({'source':source}))):
        timed(url);header[name]=round(min(timed(url)[0] for _ in range(3)),5)
    insight_first={name:round(sum(timed(url)[0] for url in urls),5) for name,urls in revisits.items()}
    insight_revisit={name:round(min(sum(timed(url)[0] for url in urls) for _ in range(3)),5) for name,urls in revisits.items()}
    lab_allowed=SNAPSHOT_BUDGETS['library_lab_page_seconds_per_1000_tracks']*count/1000
    if (max(new_process.values())>allowed or max(first.values())>allowed or repeat>SNAPSHOT_BUDGETS['cached_repeat_seconds']
            or max(header.values())>SNAPSHOT_BUDGETS['header_request_seconds']
            or max(shared.values())>SNAPSHOT_BUDGETS['shared_read_seconds']
            or later_page>SNAPSHOT_BUDGETS['later_page_seconds'] or lab_page>lab_allowed
            or max(insight_revisit.values())>SNAPSHOT_BUDGETS['insight_revisit_seconds']):
        raise AssertionError('A snapshot view exceeded its CI budget: '+json.dumps(
            {'first_in_a_new_process':new_process_runs,'first':first,'later_page':later_page,'shared':shared,
             'library_lab_page':lab_page,'repeat':repeat,'header':header,'insight_revisit':insight_revisit}))
    return {'tracks':count,'save_snapshot_seconds':round(save,5),
            'first_view_new_process_seconds':new_process,'first_view_new_process_runs_seconds':new_process_runs,
            'header_first_request_new_process_seconds':header_first,'first_load_seconds':first,
            'later_page_seconds':later_page,'later_pages_seconds':[round(elapsed,5) for elapsed,_ in later],
            'shared_read_seconds':shared,'library_lab_page_seconds':lab_page,'repeated_runs_seconds':runs,
            'cached_repeat_seconds':round(repeat,5),'header_request_seconds':header,
            'insight_first_visit_seconds':insight_first,'insight_revisit_seconds':insight_revisit,
            'budgets':{**SNAPSHOT_BUDGETS,'first_load_seconds':allowed,'library_lab_page_seconds':lab_allowed}}


# Libraries above 131,072 tracks used to thrash the path caches and decode again on every request (#187, #188).
LARGE_BUDGETS={'availability_repeat_seconds':.1,'second_pass_path_hit_rate':.5,'peak_rss_bytes_150000':1536*1024**2}


def peak_rss():
    """The peak resident memory of this process in bytes, or None where the system does not say (Linux only)."""
    try:
        for line in Path('/proc/self/status').read_text(encoding='ascii').splitlines():
            if line.startswith('VmHWM:'):return int(line.split()[1])*1024
    except (OSError,ValueError):return None
    return None


def measure_large_library(count,application):
    """A saved snapshot of ``count`` tracks: repeat availability checks and two passes over every recorded path."""
    import cloud_file_status,metadata_sidecars,resource_policy
    from workbench_store import Store
    saved=Store(application.DATA/'workbench-sidecar.sqlite3');document=snapshot_library(count)
    identity=saved.save_snapshot(document,'Large benchmark '+str(count))['id'];paths=[row['current_path'] for row in document['tracks']]
    del document
    client=application.app.test_client();ids=[str(count//2+step) for step in range(100)]
    def ask():
        started=perf_counter();response=client.post('/api/playback/availability',json={'snapshot':identity,'track_ids':ids},
                                                    headers={'X-Workbench-Token':application.TOKEN})
        elapsed=perf_counter()-started
        if response.status_code!=200:raise AssertionError('Availability failed at '+str(count)+' tracks: '+str(response.status_code))
        return elapsed
    first=ask();repeats=[ask() for _ in range(3)]
    rates={}
    for name,cache,call in (('lexical_path',cloud_file_status._parsed,cloud_file_status.lexical_path),
                            ('leaf_name',metadata_sidecars._leaf,metadata_sidecars.leaf_name)):
        cache.clear()
        started=perf_counter()
        for path in paths:call(path)
        first_pass=perf_counter()-started;cache.hits=cache.misses=0
        started=perf_counter()
        for path in paths:call(path)
        rates[name]={'hit_rate':round(cache.info()['hit_rate'],4),'first_pass_seconds':round(first_pass,4),
                     'second_pass_seconds':round(perf_counter()-started,4),'limit':cache.limit()}
    peak=peak_rss()
    problems=[]
    if min(repeats)>LARGE_BUDGETS['availability_repeat_seconds']:problems.append('availability repeat '+str(round(min(repeats),4)))
    problems+=[name+' hit rate '+str(value['hit_rate']) for name,value in rates.items()
               if value['hit_rate']<LARGE_BUDGETS['second_pass_path_hit_rate']]
    if count<=150000 and peak and peak>LARGE_BUDGETS['peak_rss_bytes_150000']:problems.append('peak RSS '+str(peak))
    if problems:raise AssertionError('A large-library budget failed at '+str(count)+' tracks: '+'; '.join(problems))
    return {'tracks':count,'availability_first_seconds':round(first,4),'availability_repeat_seconds':[round(v,4) for v in repeats],
            'path_caches':rates,'peak_rss_bytes':peak,'memory_budget_bytes':resource_policy.budget(),'budgets':LARGE_BUDGETS}


# A saved Library lab report of 50,000 findings, the default limit. A page reads only its own rows
# and the counts are stored with the report; sorting, search and the download read every row. The
# limits leave room for a shared runner; on a 4-core development machine these take a quarter of it.
REPORT_BUDGETS={'page_seconds':.2,'filter_seconds':.2,'sort_seconds':.7,'search_seconds':.6,
                'download_seconds':3.2,'download_peak_bytes':5*1024**2}


def measure_report_views(application):
    import tracemalloc
    from workbench_store import Store
    saved=Store(application.DATA/'workbench-sidecar.sqlite3')
    rows=[{'section':('native_fields','artist_role','cue_validation')[index%3],'severity':'review' if index%7==0 else 'info',
           'validation':'corrupt' if index%7==0 else 'recognized','title':'Invented title '+str(index),
           'artist':'Artist '+str(index%600),'track_id':str(index),'detail':'Invented finding detail '+str(index%977)}
          for index in range(50000)]
    started=perf_counter();identity=saved.save_report('source_insights',[],{'findings':len(rows)},rows)['id']
    save=perf_counter()-started
    client=application.app.test_client();path='/api/lab/reports/'+identity
    views={'first_page':('page',{}),'last_page':('page',{'offset':49950}),
           'section_offset':('filter',{'section':'cue_validation','offset':5000}),'validation':('filter',{'validation':'corrupt'}),
           'two_filters':('filter',{'severity':'review','validation':'corrupt','offset':50}),
           'sort_title_desc':('sort',{'sort':'title','direction':'desc','offset':25000}),'search':('search',{'q':'invented title 4999'})}
    seconds={};runs={}
    for name,(_,args) in views.items():
        asked=[]
        for _ in range(3):
            started=perf_counter();response=client.get(path,query_string=args);asked.append(perf_counter()-started)
            if response.status_code!=200:raise AssertionError('A report page failed: '+name+' '+str(response.status_code))
        runs[name]=[round(value,5) for value in asked];seconds[name]=min(runs[name])
    tracemalloc.start();started=perf_counter()
    response=client.get(path+'/download');size=sum(len(piece) for piece in response.response);response.close()
    download=perf_counter()-started;peak=tracemalloc.get_traced_memory()[1];tracemalloc.stop()
    if size<len(rows)*100:raise AssertionError('The report download lost rows')
    over={name:value for name,value in seconds.items() if value>REPORT_BUDGETS[views[name][0]+'_seconds']}
    if over or download>REPORT_BUDGETS['download_seconds'] or peak>REPORT_BUDGETS['download_peak_bytes']:
        raise AssertionError('A report view exceeded its CI budget: '+json.dumps(
            {'over':over,'download_seconds':download,'download_peak_bytes':peak,'runs':runs}))
    return {'rows':len(rows),'save_report_seconds':round(save,5),'view_seconds':seconds,'view_runs_seconds':runs,
            'download_seconds':round(download,5),'download_bytes':size,'download_peak_bytes':peak,'budgets':REPORT_BUDGETS}


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--output',type=Path,default=Path('ci-output/performance.json'))
    # Used by this script for itself: one first view in a new process.
    parser.add_argument('--first-view');parser.add_argument('--data',type=Path)
    args=parser.parse_args()
    if args.first_view:return first_view(args.data,args.first_view)
    with tempfile.TemporaryDirectory(prefix='workbench-benchmark-') as workspace:
        os.environ['LIBRARY_WORKBENCH_DATA_DIR']=workspace
        import app as application
        results=[measure(count,application.in_scope,application.media_evidence) for count in (33000,100000)]
        snapshot_views=[measure_snapshot_views(count,application) for count in (33000,100000)]
        report_views=measure_report_views(application)
        large_libraries=[measure_large_library(count,application) for count in (150000,250000)]
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps({'status':'passed','scope':'Synthetic duplicate graph, real API filters, 40-row pages; '
                                               'saved-snapshot views and a 50,000-finding report over the real routes',
                                     'python':sys.version,'results':results,'snapshot_views':snapshot_views,
                                     'report_views':report_views,'large_libraries':large_libraries},indent=2),encoding='utf-8')
    print(json.dumps({'results':results,'snapshot_views':snapshot_views,'report_views':report_views,'large_libraries':large_libraries},indent=2))


if __name__=='__main__':main()

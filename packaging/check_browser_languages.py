"""CI-only real browser checks; never load a user's library or query providers."""
from ui_navigation import select_collection, open_collection_picker
from ui_requests import RequestWatch
from ui_policy import PolicyWatch
import argparse
import csv
from copy import deepcopy
import json
import os
import re
from pathlib import Path
import subprocess
import sys
import tempfile
import time

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from localization import LANGUAGES,catalogues
from metadata_export import export_metadata,track
from workbench_store import Store


def check_report_messages(page,watch,store,sid):
    """Open real, non-empty reports. A raw English note never reaches I18n.missing."""
    import history_browser as history
    import library_intelligence as intelligence
    de=catalogues(ROOT/'static')['de']
    sample=deepcopy(store.snapshot(sid))
    sample['scope_key']='synthetic:translated-reports'
    sample['capabilities'].update(playlist_order=True,history_details=True,history_order=True)
    title='Track metadata unavailable'
    sample['tracks'][1]['title']=title
    sample['playlists']=[{'id':'a','name':'Set A','tracks':['t0','t1','t0','gone']},
                         {'id':'b','name':'Set B','tracks':['t0','t1','gone']}]
    sample['histories']=[{'id':'show','name':'Show','date':'2026-01-01',
                          'entries':[{'track_id':key,'position':i} for i,key in enumerate(('t0','t1','gone'),1)]}]
    saved=store.save_snapshot(sample,'Synthetic translated reports')['id']

    def summary(container,expected):
        cells=page.locator(container+' .lab-summary > div')
        actual=cells.evaluate_all("els=>els.map(e=>[e.querySelector('span').textContent,e.querySelector('b').textContent])")
        assert sorted(actual)==sorted([[de[key],str(value)] for key,value in expected.items()]),actual

    page.evaluate('()=>Journeys.load()')
    page.evaluate('(id)=>Journeys.selectContext("snapshot:"+id,true)',saved)
    try:
        page.locator('.nav[data-view="history"]').click()
        page.wait_for_selector('#history-snapshot option[value="'+saved+'"]',state='attached')
        select_collection(page,'#history-snapshot',saved)
        page.wait_for_selector('[data-history-id="show"]')
        assert page.locator('#history-status').inner_text()==de[history.list_history(sample)['note']]
        summary('#history-summary',{'Saved sessions':1,'Saved entries':3,'Track order captured':de['Yes']})
        page.locator('[data-history-id="show"]').click()
        page.wait_for_selector('#history-tracks tbody tr')
        assert de[history.history_session(sample,'show')['note']] in page.locator('#history-session-note').inner_text()
        assert page.locator('#history-tracks tbody strong').all_text_contents()==['Unknown',title,de[title]]

        page.locator('.nav[data-view="intelligence"]').click()
        page.wait_for_selector('#intelligence-source option[value="'+saved+'"]',state='attached')
        select_collection(page,'#intelligence-source',saved)
        page.wait_for_selector('#intelligence-playlist option[value="a"]',state='attached')
        page.select_option('#intelligence-playlist','a')
        def check(kind,report):
            page.locator('#intelligence-'+kind).click()
            watch.settle(quiet=200,limit=10000)
            assert page.locator('#intelligence-results .callout').inner_text()==de[report['basis']],kind
            assert page.locator('#intelligence-results tbody tr').count(),kind
        check('playlists',intelligence.playlist_overlap(sample,'a'))
        check('contents',intelligence.playlist_contents(sample,'a'))
        summary('#intelligence-results',{'Entries':4,'Distinct tracks':3,'Repeated entries':1,'Missing track metadata':1})
        page.select_option('#intelligence-lens','all')
        check('lenses',intelligence.collection_lenses(sample,'all'))
        summary('#intelligence-results',{'Collection tracks':len(sample['tracks']),'Playlists':2,
                                         'Captured sessions':1,'Tracks outside playlists':len(sample['tracks'])-2,
                                         'History entries without track metadata':1})
        page.select_option('#intelligence-history','show')
        check('session',intelligence.session_progression(sample,'show'))
        page.select_option('#intelligence-before',sid)
        page.select_option('#intelligence-after',saved)
        change=intelligence.evolution(store.snapshot(sid),sample)
        check('evolution',change)
        summary('#intelligence-results',{key.replace('_',' '):value for key,value in change.items() if type(value) in (int,float)})
    finally:
        page.evaluate('(id)=>Journeys.selectContext("snapshot:"+id,true)',sid)


def check_navigation_messages(browser,base,store,sid):
    """Check the real navigation list so newly added views also get exercised."""
    context=browser.new_context(locale='de-DE',viewport={'width':1480,'height':980})
    try:
        context.add_init_script("Object.defineProperty(AbortSignal, 'timeout', {value: undefined, configurable: true})")
        page=context.new_page()
        errors=[]
        page.on('pageerror',lambda error:errors.append(str(error)))
        watch=RequestWatch(page)
        page.goto(base,wait_until='load')
        page.wait_for_selector('.nav[aria-current="page"]')
        assert page.evaluate("typeof AbortSignal.timeout")=='undefined'
        assert page.locator('html').get_attribute('lang')=='de'
        step='Independently verifying written {kind}'
        progress=page.evaluate("""step=>pollMessage({message_prefix:'XML · ',message_key:step,
            message_params:{kind:'XML'},message:'XML · Independently verifying written XML'})""",step)
        assert progress=='XML · '+catalogues(ROOT/'static')['de'][step].replace('{kind}','XML'),progress
        # A failed background task can still carry a plain, unkeyed ValueError.
        # Exercise the real polling and notification path with a synthetic response.
        key='Choose a keeper in this recording group'
        job='a1'*16
        task_url=base.rstrip('/')+'/api/tasks/'+job
        page.route(task_url,lambda route:route.fulfill(json={'status':'error','message':key}))
        try:
            text=page.evaluate("""async job=>{
                try { await poll(job); } catch(error) { return error.message; }
                return null;
            }""",job)
            assert text==catalogues(ROOT/'static')['de'][key],text
        finally:
            page.unroute(task_url)
        views=page.locator('.nav[data-view]').evaluate_all('els=>els.map(e=>e.dataset.view)')
        assert views and len(views)==len(set(views)),views
        for name in views:
            page.locator('.nav[data-view="'+name+'"]').click()
            watch.settle(quiet=200,limit=10000)
            assert page.locator('#view-'+name).is_visible(),name
            missing=page.evaluate('[...I18n.missing]')
            assert not missing,(name,missing)
            assert not errors,(name,errors)
        check_report_messages(page,watch,store,sid)
        watch.settle(quiet=200,limit=10000)
        missing=page.evaluate('[...I18n.missing]')
        assert not missing,('reports',missing)
        assert not errors,('reports',errors)
        return {'language':'de','views':views,'missing':[],'abort_signal_timeout':False,
                'translated_reports':['history','history_session','playlists','contents','lenses','session','evolution']}
    finally:
        context.close()


def check_media(browser,base,store,root,output,sid,report):
    from check_audition_ui import check_audition_ui
    from check_audition_formats_ui import check_audition_formats_ui
    from check_audition_waveform_ui import check_audition_waveform_ui
    from check_playback_hints_ui import check_playback_hints_ui
    # Each suite owns its context. On a scarce Mac runner collect all failures in
    # one pass, while keeping every check mandatory and its traceback visible.
    checks=(
        ('audition_ui',lambda:check_audition_ui(browser,base,store,root,output,sid)),
        ('audition_formats_ui',lambda:check_audition_formats_ui(browser,base,store,root,output,sid)),
        ('audition_waveform_ui',lambda:check_audition_waveform_ui(browser,base,store,root,output,sid)),
        ('playback_hints_ui',lambda:check_playback_hints_ui(browser,base,store,root,output,sid)),
    )
    failures=[]
    for name,run in checks:
        try:
            report[name]=run()
        except Exception as error:
            if not report.get('media_only'):
                raise
            error.add_note(name)
            report.setdefault('failed_suites',{})[name]=str(error)
            failures.append(error)
    if failures:
        raise ExceptionGroup('Playback checks failed', failures)


def main():
    from playwright.sync_api import sync_playwright
    parser=argparse.ArgumentParser();parser.add_argument('--browser',choices=['chromium','firefox','webkit'],default='chromium');parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--media-only',action='store_true',help='Run just the four playback checks on the synthetic server')
    parser.add_argument('--headed',action='store_true',help='Use a desktop display to check native scrollbar appearance');args=parser.parse_args()
    args.output.mkdir(parents=True,exist_ok=True)
    errors=[];requests=[];api_issues=[];report={'browser':args.browser,'headed':args.headed,'synthetic':True,'languages':[],'status':'running'}
    messages=catalogues(ROOT/'static')
    with tempfile.TemporaryDirectory(prefix='workbench-language-') as tmp:
        root=Path(tmp);data=root/'data';data.mkdir();store=Store(data/'workbench-sidecar.sqlite3')
        titles=['Unknown','Artist','Tracks','Ready','Most played','Copy','Grüße · Français · Città · Español','Ελληνικά · Łódź · Český · Русский','日本語 · العربية · coração · 🎧 · cafe\u0301','</script><img src=x onerror="window.metadataExecuted=1">',' =1+1','\ufeff@SUM(1,1)']
        tracks=[{**track({'id':'t'+str(i),'title':title,'artist':'Автор & Łódź 🎧','album':'Album {slot0} <mix>','genre':'House' if i%2 else 'Unknown','bpm':120+i,'duration':240,'play_count':i+1,'rating':4,'manual_cues':1,'auto_cues':0,'analysed':True,'comment':'Local comment Ελληνικά 🎧','color_status':'assigned','color_key':'blue' if i%2 else 'green','color_name':'Closing' if i%2 else 'Opening','color_hex':'#2478bc' if i%2 else '#27815b'}),'cues':[]} for i,title in enumerate(titles)]
        snapshot={'schema':1,'scope_key':'synthetic:browser','source_kind':'Synthetic Unicode fixture','tracks':tracks,'playlists':[],'asset_references':[],'capabilities':{'cue_positions':True,'playlist_order':False}}
        saved=store.save_snapshot(snapshot,'Synthetic Unicode fixture');sid=saved['id'];before=deepcopy(store.snapshot(sid))
        offline=export_metadata(snapshot,root/'offline','a'*32,ROOT/'static',lambda *_:None,title='Synthetic Unicode fixture')
        env={**os.environ,'LIBRARY_WORKBENCH_DATA_DIR':str(data),'LIBRARY_WORKBENCH_NO_BROWSER':'1','LIBRARY_WORKBENCH_DISABLE_MUSICBRAINZ':'1'}
        from check_cloud_locations_ui import cloud_fixture
        cloud=cloud_fixture(root)
        env['APPDATA']=str(cloud['appdata'])
        from check_display_workflows_ui import fake_player_environment
        player_env,opener_log=fake_player_environment(root);env.update(player_env)
        log=(args.output/'application.log').open('w',encoding='utf-8')
        process=subprocess.Popen([sys.executable,str(ROOT/'desktop_launcher.py'),'--port','0','--no-browser'],cwd=ROOT,env=env,stdout=log,stderr=subprocess.STDOUT)
        try:
            deadline=time.monotonic()+45
            while not (data/'instance.json').exists():
                if process.poll() is not None or time.monotonic()>deadline:raise RuntimeError('Synthetic app startup failed; inspect application.log')
                time.sleep(.15)
            base=json.loads((data/'instance.json').read_text())['url']
            with sync_playwright() as p:
                # Headless Firefox injects a UA rule hiding every scrollbar;
                # CI uses a virtual desktop to verify their actual appearance.
                browser=getattr(p,args.browser).launch(headless=not args.headed);policy=PolicyWatch(browser)
                if args.media_only:
                    report.update(media_only=True,platform=sys.platform)
                    try:
                        check_media(browser,base,store,root,args.output,sid,report)
                        policy.check()
                        assert store.snapshot(sid)==before
                        report.update(status='passed')
                    finally:
                        browser.close()
                    return
                context=browser.new_context(locale='en-US',viewport={'width':1440,'height':1000})
                page=context.new_page();page.on('pageerror',lambda error:errors.append(str(error)));watch=RequestWatch(page)
                page.on('request',lambda request:requests.append({'url':request.url,'method':request.method}))
                def check_api_response(response):
                    if response.url.startswith(base+'/api/') and (response.status>=400 or ('application/json' not in response.headers.get('content-type','') and not any(response.url.endswith(path) for path in ('/api/i18n.js','/api/key-notation.js')))):
                        api_issues.append({'url':response.url,'status':response.status,'content_type':response.headers.get('content-type')})
                page.on('response',check_api_response)
                startup_ready = """({view, snapshot}) => location.hash === '#' + view &&
                    document.querySelector('.nav[aria-current="page"]')?.dataset.view === view &&
                    window.Journeys?.context()?.snapshot === snapshot"""
                page.goto(base,wait_until='networkidle')
                # Workflow map HTML is visible before the asynchronous startup refresh.
                page.wait_for_function(startup_ready,arg={'view':'start','snapshot':sid})
                assert page.locator('#view-start').is_visible()
                journeys_url=base+'/api/journeys'
                initial_reads=sum(r['method']=='GET' and r['url']==journeys_url for r in requests)
                assert initial_reads==1,initial_reads
                deep_link=context.new_page()
                deep_reads=[]
                deep_link.on('request',lambda r:deep_reads.append(r.url) if r.method=='GET' and r.url==journeys_url else None)
                try:
                    deep_link.goto(base+'/#files',wait_until='networkidle')
                    deep_link.wait_for_function(startup_ready,arg={'view':'files','snapshot':sid})
                    assert deep_link.locator('#view-files').is_visible()
                    assert deep_link.locator('#journey-context-source').input_value()=='snapshot:'+sid
                    assert len(deep_reads)==1,deep_reads
                finally:
                    deep_link.close()
                report['startup_journeys_reads']={'workflow_map':initial_reads,'files_deep_link':len(deep_reads)}
                from ui_requests import check_request_settling
                report['request_settling']=check_request_settling(browser,base)
                report['navigation_messages']=check_navigation_messages(browser,base,store,sid)
                from check_display_workflows_ui import check_display_workflows_ui
                report['display_workflows_ui']=check_display_workflows_ui(browser,base,store,root,args.output,opener_log,sid)
                check_media(browser,base,store,root,args.output,sid,report)
                from check_nearby_keys_ui import check_nearby_keys_ui
                report['nearby_keys_ui']=check_nearby_keys_ui(browser,base,store,args.output,sid)
                page.evaluate('()=>Journeys.load()')
                page.locator('.nav[data-view="insights"]').click()
                page.wait_for_selector('#dj-snapshot option[value="'+sid+'"]',state='attached')
                # Native <option> elements are attached but not visually
                # displayed in Chromium, Firefox or WebKit.
                # New captures show time-of-day, unlike old date-only values.
                assert re.search(r'\d{1,2}:\d{2}',page.locator('#dj-snapshot option[value="'+sid+'"]').text_content())
                assert page.evaluate(r'''() => !/\d{1,2}:\d{2}/.test(snapshotMoment('2024-02-10'))''')
                for code in LANGUAGES:
                    page.select_option('#language',code)
                    page.wait_for_function('(code)=>document.documentElement.lang===code && document.documentElement.dataset.languageBusy!=="true"',arg=code)
                    page.locator('.nav[data-view="insights"]').click();page.wait_for_selector('#dj-snapshot option[value="'+sid+'"]',state='attached')
                    select_collection(page,'#dj-snapshot',sid);page.select_option('#dj-perspective','all');page.locator('#dj-filter-form button[type="submit"]').click();page.wait_for_selector('[data-insight-open="t0"]')
                    assert page.locator('[data-insight-open="t0"]').inner_text()=='Unknown'
                    assert page.locator('[data-insight-open="t8"]').inner_text()==titles[8]
                    assert page.locator('[data-insight-open="t9"]').inner_text()==titles[9]
                    assert page.locator('img[src="x"]').count()==0
                    assert page.locator('.nav[data-view="review"]').inner_text().strip().endswith(messages[code]['Duplicate review'])
                    assert page.evaluate('window.metadataExecuted') is None
                    assert page.locator('#language').input_value()==code
                    assert page.locator('#dj-perspective option[value="most"]').inner_text()==messages[code]['Most played']
                    assert page.locator('#dj-search').get_attribute('placeholder')==messages[code]['Search captured tags']
                    assert page.locator('#dj-filter-reset').inner_text()==messages[code]['Reset']
                    page.wait_for_function('(label)=>document.querySelector("#dj-result-title").textContent===label',arg=messages[code]['All matching tracks'])
                    assert page.locator('#search').get_attribute('placeholder')==messages[code]['Title, artist or library-id:123']
                    assert page.locator('#search').get_attribute('aria-label')==messages[code]['Search candidate pairs']
                    if code in ('de','fr','it','ar'):
                        page.locator('.nav[data-view="musicbrainz"]').click()
                        page.wait_for_selector('#lab-pilot-target option[value="random"]',state='attached')
                        assert page.locator('#lab-pilot-target option[value="random"]').inner_text()==messages[code]['Random selection']
                        assert page.locator('#lab-pilot-target option[value="missing_genre"]').inner_text()==messages[code]['Missing genre']
                        page.locator('.nav[data-view="file-health"]').click()
                        assert page.locator('#file-health-status option[value="not_playable"]').inner_text()==messages[code]['Unavailable']
                        assert page.locator('#file-health-status option[value="playable"]').inner_text()==messages[code]['Accessible']
                        page.locator('.nav[data-view="analyzer"]').click()
                        assert page.locator('#analyzer-journal-monitor label span').inner_text()==messages[code]['Monitor source journal changes']
                        page.locator('.nav[data-view="insights"]').click()
                        page.wait_for_selector('[data-insight-open="t0"]')
                    report['languages'].append({'code':code,'app':'passed','metadata_unchanged':True})
                    assert page.locator('html').get_attribute('dir')==('rtl' if code=='ar' else 'ltr')
                    assert page.locator('#dj-snapshot').evaluate('(node)=>getComputedStyle(node).direction')=='ltr'
                    open_collection_picker(page,'#journey-context-source')
                    assert page.evaluate('''() => {
                        const select=document.querySelector('#journey-context-source').getBoundingClientRect();
                        const detail=document.querySelector('.journey-context-detail').getBoundingClientRect();
                        return select.right<=detail.left || detail.right<=select.left || select.bottom<=detail.top || detail.bottom<=select.top;
                    }'''), 'Collection selector overlaps summary: '+code
                    page.locator('#journey-context-source').press('Escape')
                    if code in ('en','de','el','ru','ar','ja','pt-PT','pt-BR'):page.screenshot(path=str(args.output/(code+'-insights.png')),full_page=False)
                page.locator('[data-insight-open="t0"]').click();page.wait_for_selector('#track-detail-dialog[open]')
                assert page.locator('#track-comment-text').is_visible();note='Unsaved comment Σ Ł Č Русский 🎧 {slot0}'
                page.fill('#track-comment-text',note);page.select_option('#language','fr');page.wait_for_function('document.documentElement.dataset.languageBusy!=="true"')
                assert page.locator('#track-comment-text').input_value()==note
                assert page.locator('#track-detail-unlock').is_checked() is False
                assert page.locator('#track-detail-save').is_disabled()
                page.locator('#track-detail-dialog .close-dialog').click()
                page.locator('#track-detail-discard').click()
                page.wait_for_selector('#track-detail-dialog',state='hidden')
                page.select_option('#language','de');page.locator('.nav[data-view="docs"]').click()
                page.wait_for_function('document.documentElement.dataset.languageBusy!=="true"');page.wait_for_selector('#docs-content h2')
                assert page.locator('#docs-content').inner_text()
                assert page.locator('#page-title').inner_text()==messages['de']['Documentation']
                assert not any(r['method']!='GET' and not (r['method']=='POST' and r['url'] in (base+'/api/journeys/context',base+'/api/playback/availability')) for r in requests), 'Language changes submitted a library mutation'
                assert all(r['url'].startswith(base) or r['url'].startswith('blob:') for r in requests), 'Unexpected external request'
                assert store.snapshot(sid)==before
                assert not api_issues,api_issues
                assert page.locator('#toast').is_hidden() or not page.locator('#toast').inner_text(), 'Unexpected caught UI error: '+page.locator('#toast').inner_text()
                page.select_option('#language','en');page.wait_for_function('document.documentElement.dataset.languageBusy!=="true"')
                from check_regional_languages_ui import check_regional_languages_ui
                report['regional_languages_ui']=check_regional_languages_ui(browser,base,args.output)
                from check_cloud_locations_ui import check_cloud_locations_ui
                report['cloud_locations_ui']=check_cloud_locations_ui(browser,base,args.output,cloud)
                from check_journeys_ui import check_journeys_ui
                report['journeys_ui']=check_journeys_ui(page,base,sid,args.output,watch)
                from check_guided_journeys_ui import check_guided_journeys_ui
                report['guided_journeys_ui']=check_guided_journeys_ui(page,base,sid,args.output)
                from check_sharing_ui import check_sharing_ui,wait_offline
                report['sharing_ui']=check_sharing_ui(page,base,sid,args.output)
                from check_intelligence_ui import check_intelligence_ui
                report['intelligence_ui']=check_intelligence_ui(page,base,sid,args.output,store)
                from check_enrichment_ui import check_enrichment_ui
                report['enrichment_ui']=check_enrichment_ui(page,base,sid,args.output,store,root)
                from check_onetagger_ui import check_onetagger_ui
                report['onetagger_bridge']=check_onetagger_ui(browser,base,store,root,args.output)
                from check_snapshot_integrity_ui import check_snapshot_integrity_ui
                report['snapshot_integrity']=check_snapshot_integrity_ui(browser,base,store,args.output)
                from check_results_sort_file_health_ui import check_results_sort_file_health_ui
                report['result_sort_and_file_health']=check_results_sort_file_health_ui(browser,base,sid,args.output)
                from check_recovery_queue_ui import check_recovery_queue_ui
                report['recovery_and_queue']=check_recovery_queue_ui(browser,base,sid,args.output)
                from check_header_information_ui import check_header_information_ui
                report['header_information_ui']=check_header_information_ui(page,args.output)
                from check_cloud_analysis_ui import check_cloud_analysis_ui
                report['cloud_analysis_ui']=check_cloud_analysis_ui(browser,base,store,args.output)
                from check_track_browse_facets_ui import check_track_browse_facets_ui
                report['track_browse_facets']=check_track_browse_facets_ui(browser,base,store)
                from check_inline_ratings_ui import check_inline_ratings_ui
                report['inline_ratings_ui']=check_inline_ratings_ui(browser,base,store,args.output)
                from check_metadata_sidecars_ui import check_metadata_sidecars_ui
                report['metadata_sidecars_ui']=check_metadata_sidecars_ui(browser,base,store,args.output)
                from check_workspace_ui import check_workspace_ui
                report['workspace_ui']=check_workspace_ui(browser,page,base,sid,args.output,offline,watch)
                from check_bubble_labels_ui import check_bubble_labels_ui
                report['bubble_labels_ui']=check_bubble_labels_ui(page,base,sid,args.output,store)
                from check_native_collection_ui import check_native_collection_ui
                report['native_collection_ui']=check_native_collection_ui(browser,base,data,args.output,root)
                from check_bookmark_ui import check_bookmark_ui
                report['bookmark_ui']=check_bookmark_ui(browser,base,store)
                from check_delivery_ui import check_delivery_ui
                report['delivery_ui']=check_delivery_ui(browser,base,store,root,args.output)
                from check_reference_flags_ui import check_reference_flags_ui
                report['reference_flags_ui']=check_reference_flags_ui(browser,base,store,root,args.output)
                from check_workspace_maintenance_ui import check_workspace_maintenance_ui
                report['maintenance_ui']=check_workspace_maintenance_ui(browser,base,args.output)
                from check_activity_ui import check_activity_ui
                report['activity_ui']=check_activity_ui(browser,base,args.output)
                from check_storage_notice_ui import check_storage_notice_ui
                report['storage_notice_ui']=check_storage_notice_ui(browser,base,args.output)
                from check_preparation_inventory_ui import check_preparation_inventory_ui
                report['preparation_inventory_ui']=check_preparation_inventory_ui(browser,base,store,root,args.output)
                from check_collection_cleanup_ui import check_collection_cleanup_ui
                report['collection_cleanup_ui']=check_collection_cleanup_ui(browser,base,store,args.output)
                from check_report_limits_ui import check_report_limits_ui
                report['report_limits_ui']=check_report_limits_ui(browser,base,store,args.output)
                # Leave Workbench just after a background poll, as a reload does.
                watch.between_polls()
                page.goto(Path(offline['directory']).joinpath('library.html').as_uri(),wait_until='load')
                page.select_option('#offline-bubble-dimension','artists')
                for code in LANGUAGES:
                    page.select_option('#language',code);wait_offline(page,'(code)=>document.documentElement.lang===code',code)
                    assert page.locator('#offline-bubble-title').inner_text()==messages[code]['Library bubbles']
                    assert page.locator('#offline-bubble-panel label span').inner_text()==messages[code]['Group by']
                    assert page.locator('#offline-bubble-dimension').input_value()=='artists'
                    assert page.locator('#offline-bubble-dimension option:checked').inner_text()==messages[code]['Artists']
                    page.locator('#navigation a[data-view="tracks"]').click();page.wait_for_selector('#metadata-table tbody tr')
                    assert page.locator('#metadata-table').inner_text().find(titles[9])>=0
                    assert page.locator('img[src="x"]').count()==0
                    assert titles[8] in page.locator('#metadata-table').inner_text()
                    assert page.locator('html').get_attribute('dir')==('rtl' if code=='ar' else 'ltr')
                    # The track count uses the plural-aware message in each language (#197).
                    counted=page.evaluate("(n)=>I18n.t('{count} tracks',{count:n})",len(titles))
                    assert counted and counted in page.locator('#snapshot-info').inner_text(),(code,counted)
                    assert messages[code]['Merge and relocation decisions are not applied.'] in page.locator('#scope-note').inner_text()
                    report['languages'][list(LANGUAGES).index(code)]['offline']='passed'
                    if code=='ar':
                        sidebar=page.locator('.sidebar').bounding_box();main=page.locator('main').bounding_box()
                        assert sidebar['x']>=main['x']+main['width']-1,(sidebar,main)
                        assert page.locator('td.numeric').first.evaluate('(node)=>getComputedStyle(node).direction')=='ltr'
                        assert page.evaluate('''() => {
                            const cell=[...document.querySelectorAll('td.numeric')].find(node=>node.textContent==='★★★★☆');
                            if(!cell)return false;
                            const left=document.createRange(),right=document.createRange();
                            left.setStart(cell.firstChild,0);left.setEnd(cell.firstChild,1);
                            right.setStart(cell.firstChild,4);right.setEnd(cell.firstChild,5);
                            return left.getBoundingClientRect().x<right.getBoundingClientRect().x;
                        }'''), 'RTL reversed the filled and empty stars'
                        page.screenshot(path=str(args.output/'ar-offline.png'),full_page=False)
                with page.expect_download() as download:
                    page.locator('#download-csv').click()
                download_path=root/'browser-export.csv';download.value.save_as(download_path)
                with download_path.open(encoding='utf-8-sig',newline='') as stream:csv_rows=list(csv.reader(stream))
                assert any(row[0]=="' =1+1" for row in csv_rows[1:])
                assert any(row[0]=="'\ufeff@SUM(1,1)" for row in csv_rows[1:])
                assert not errors,errors
                policy.check()
                browser.close()
            report.update(status='passed',errors=errors,language_changes_submit_no_mutations=True,unexpected_network_requests=0,unsaved_comment_preserved=True,locked_fields_preserved=True)
        except Exception as error:
            report.update(status='failed',error=str(error),errors=errors,api_issues=api_issues)
            print(json.dumps(report,ensure_ascii=False,indent=2));raise
        finally:
            process.terminate()
            try:process.wait(timeout=15)
            except subprocess.TimeoutExpired:process.kill();process.wait(timeout=5)
            log.close()
            if (data/'application.log').exists():(args.output/'server.log').write_text((data/'application.log').read_text(encoding='utf-8'),encoding='utf-8')
            (args.output/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')


if __name__=='__main__':main()

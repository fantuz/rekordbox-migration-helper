"""CI-only review layout and selection checks, using synthetic browser responses."""
from copy import deepcopy
import json
from pathlib import Path
import time
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit
import urllib.request
from playwright.sync_api import Error as PlaywrightError, TimeoutError as PlaywrightTimeoutError
from ui_requests import RequestWatch


def wait_started(page):
    """Wait until a Workbench opened at an address without a fragment has started: it has shown the view of its
    address and written that view into the address. Most checks begin there. A view chosen before that is shown
    again when start-up ends; window_kept_when_startup_ends checks that the window stays in place then."""
    page.wait_for_function('location.hash!==""')


def assert_readable_review_controls(page,output,attempt):
    """Wait for rendered geometry, keeping every size/readability requirement."""
    measure='''()=>[...document.querySelectorAll('#view-review input[type="checkbox"]')].map(el=>{
        const r=el.getBoundingClientRect(),label=el.closest('label'),s=getComputedStyle(label);
        return {id:el.id,evidence:el.dataset.evidence,width:r.width,height:r.height,
            fontSize:parseFloat(s.fontSize),labelHeight:label.getBoundingClientRect().height,
            opacity:getComputedStyle(el).opacity,hiddenAncestor:el.closest('[hidden]')?.id,
            detailsOpen:el.closest('details')?.open,label:label.textContent};
    })'''
    ready='''rows=>rows.length>=4 && rows.every(r=>r.width>=18 && r.height>=18 &&
        r.fontSize>=12 && r.labelHeight>=40 && r.opacity==='1')'''
    try:
        page.wait_for_function('()=>('+ready+')(('+measure+')())',timeout=5000)
    except PlaywrightTimeoutError:
        measurements=page.evaluate(measure)
        (output/'duplicate-control-failure.json').write_text(json.dumps(measurements,ensure_ascii=False,indent=2),encoding='utf-8')
        page.screenshot(path=str(output/'duplicate-control-failure.png'),full_page=True)
        raise AssertionError('Review controls did not become readable: '+json.dumps(measurements,ensure_ascii=False)) from None
    measurements=page.evaluate(measure)
    (output/f'duplicate-control-measurements-{attempt}.json').write_text(json.dumps(measurements,ensure_ascii=False,indent=2),encoding='utf-8')


def review_fixture():
    """No XML/ZIP inputs, source paths or personal records are opened by this fixture."""
    title='Synthetic extended mix · Łódź · Ελληνικά · 日本語 🎧 — a long recording title'
    tracks=[]
    for sibling in ('a','b'):
        tracks.append({
            'track_id':'synthetic-'+sibling,'title':title+(' <img src=x onerror="window.duplicateMetadataExecuted=1">' if sibling=='b' else ''),
            'album':'Synthetic album · édition longue / complete collection',
            'rating':4 if sibling=='a' else 2,
            'cue_summary':{'auto':1,'other':1},'date_added':'2026-10-17','last_played':'2026-10-20',
            'play_count':12,'size_bytes':28_000_000,'october_xml':True,'duration_seconds':360 if sibling=='a' else 364,
            'isrc':'USABC2400123','tonality':'8A' if sibling=='a' else 'Am',
            'xml_location':'file://localhost/C:/Synthetic%20Music/Dropbox/Long%20collection%20folder/'+('nested%20folder/'*5)+sibling+'.flac',
            'cues':[{'Comment':'Cue(auto)','InMsec':0},{'Comment':'Synthetic manual cue','InMsec':65_000}],
        })
    pair={'id':'synthetic-pair','title':title,'artist':'Synthetic artist · Автор & Édition',
          'keeper':'synthetic-a','keeper_reason':'Synthetic manual cue evidence','cue_equal':False,
          'grid_differs':False,'tracks':tracks,'conflicts':[{'type':'rating'},{'type':'cue_slot','auto':True}],
          'evidence':{'isrc_agrees':True,'duration_differs':True}}
    session={'name':'Synthetic duplicate review','metadata':{'input_check':'Synthetic responses only','version':'7.0','import_mode':'linked',
              'zip_path':'/synthetic/not-opened/library.zip','xml_path':'/synthetic/not-opened/library.xml','playlist_options':[]},
             'counts':{'tracks':2,'xml_tracks':2,'pairs':1,'ready':0,'auto':0},'staged':0,'relocations':0,
             'metadata_override_fields':0,'policy':'newest','events':[]}
    return session,pair


def check_xml_only_merge_notice(browser,base,status,output):
    """Prepare export names the staged merges a native backup refuses and unstages them with one request."""
    from localization import catalogues
    messages=catalogues(Path(__file__).resolve().parents[1]/'static')
    session,pair=review_fixture();session['staged']=3;pair['decision']={'action':'merge','keeper':'synthetic-a'}
    titles=[pair['title'],'Second keeper <img src=x onerror="window.duplicateMetadataExecuted=1">']
    found={'count':2,'keepers':2,'titles':titles};reads=[];carried_reads=[];undone=[];errors=[];unexpected_mutations=[];resumed=[];holding=[];parked=[]
    saved={'synthetic-workspace-b':['Keeper in workspace B'],'synthetic-workspace-c':[]}
    context=browser.new_context(locale='en-US',viewport={'width':1440,'height':1000})
    context.add_init_script("localStorage.setItem('library-workbench.language.v1','en');localStorage.setItem('library-workbench.sidebar-size.v1','standard')")
    def candidates(route):
        row={key:pair[key] for key in ('id','title','artist','cue_equal')}
        row.update(category='review',cue_a={'total':2},cue_b={'total':2},decision=pair.get('decision'))
        route.fulfill(json={'rows':[row],'total':1,'groups':1,'tracks':2,'pair_count':1,'review_groups':1,'potential_reduction':1,'facets':{}})
    def counted(route):
        reads.append(found['count']);route.fulfill(json=deepcopy(found))
    answers={'/api/pairs':candidates,'/api/merges/xml-only-cues':counted}
    def synthetic_api(route):
        request=route.request;path=urlsplit(request.url).path
        if path=='/api/journeys':
            route.fulfill(json={'sources':[], 'selected':'workspace', 'context':{'source':'workspace','tracks':2}, 'plans':[], 'steps':[]});return
        if path=='/api/status':route.fulfill(json={**status,'session':deepcopy(session),'example_available':False});return
        if path in answers:
            assert request.method=='GET'
            if path in holding:parked.append(route)
            else:answers[path](route)
            return
        if path=='/api/pair/synthetic-pair':route.fulfill(json=deepcopy(pair));return
        # #255: a failed read of the carried-grid count hides only its own notice, never the XML-only one.
        # Only the first read fails; later reads find no merge that carries a grid.
        if path=='/api/merges/carried-grids':
            assert request.method=='GET';carried_reads.append(path)
            if len(carried_reads)==1:route.fulfill(status=500,json={'error':'Synthetic carried-grid count failure'})
            else:route.fulfill(json={'count':0,'keepers':0,'titles':[]})
            return
        if path=='/api/statistics':route.fulfill(json=synthetic_statistics(2));return
        if path=='/api/playback/availability':
            route.fulfill(json={'tracks':{tid:False for tid in request.post_data_json['track_ids']}});return
        if path=='/api/merges/undo':
            assert request.method=='POST'
            undone.append(request.post_data_json);count=found['count']
            session['staged']-=count;found.update(count=0,keepers=0,titles=[]);pair.pop('decision')
            route.fulfill(json={'session':deepcopy(session),'count':count,'not_staged':0});return
        if path=='/api/sessions':
            route.fulfill(json={'sessions':[{'id':workspace,'name':workspace,'staged':4,'updated':1764800000,'available':True} for workspace in saved]});return
        if path.startswith('/api/sessions/') and path.endswith('/resume'):
            assert request.method=='POST'
            workspace=path.split('/')[3];resumed.append(workspace)
            session.update(id=workspace,name=workspace,staged=4);found.update(count=len(saved[workspace]),keepers=len(saved[workspace]),titles=saved[workspace])
            route.fulfill(json={'job':'synthetic-resume'});return
        if path=='/api/tasks/synthetic-resume':route.fulfill(json={'status':'complete','progress':100,'message':'Done','result':{}});return
        # A regression must never send a synthetic decision to the real application.
        if request.method!='GET':unexpected_mutations.append(path);route.abort();return
        route.continue_()
    context.route('**/api/**',synthetic_api)
    page=context.new_page();page.on('pageerror',lambda error:errors.append(str(error)));watch=RequestWatch(page)
    try:
        page.goto(base,wait_until='networkidle');wait_started(page)
        page.wait_for_selector('#detail-panel #undo-pair',state='attached')
        notice=page.locator('#xml-only-merges')
        # The count is read on Prepare export only: when it opens, and with a workspace refresh while it is shown.
        assert notice.is_hidden() and not reads,reads
        page.locator('.nav[data-view="exports"]').click();notice.wait_for(state='visible')
        assert carried_reads and page.locator('#carried-grid-merges').is_hidden(),carried_reads
        assert page.locator('#nav-staged').inner_text()=='3'
        assert page.locator('#xml-only-merges-count').inner_text()=='Staged merges with XML-only cues: 2'
        assert 'A native backup cannot include such a cue' in notice.inner_text()
        assert 'An export of the edited XML alone still includes them.' in notice.inner_text()
        assert page.locator('#xml-only-merges-titles bdi').all_inner_texts()==titles
        assert notice.locator('img').count()==0 and page.evaluate('window.duplicateMetadataExecuted') is None
        layout=notice.evaluate('''el=>({card:el.parentElement.matches('.paired-export'),
            belowAction:el.getBoundingClientRect().top>=document.querySelector('#export-pair').getBoundingClientRect().bottom,
            aboveRestore:el.getBoundingClientRect().bottom<=el.parentElement.querySelector('.restore-note').getBoundingClientRect().top,
            fullWidth:el.getBoundingClientRect().width>=el.parentElement.clientWidth*.9})''')
        assert all(layout.values()),layout
        undo=page.locator('#xml-only-merges-undo');assert undo.is_enabled() and undo.inner_text()=='Unstage these merges'
        notice.scroll_into_view_if_needed();page.screenshot(path=str(output/'xml-only-merge-notice.png'))
        page.select_option('#language','de');page.wait_for_function('document.documentElement.lang==="de" && document.documentElement.dataset.languageBusy!=="true"')
        assert notice.is_visible()
        assert page.locator('#xml-only-merges-count').inner_text()==messages['de']['Staged merges with XML-only cues: {count}'].replace('{count}','2')
        assert undo.inner_text()==messages['de']['Unstage these merges']
        page.select_option('#language','en');page.wait_for_function('document.documentElement.lang==="en" && document.documentElement.dataset.languageBusy!=="true"')
        with page.expect_response(lambda response:urlsplit(response.url).path=='/api/merges/undo'):
            undo.click()
        notice.wait_for(state='hidden')
        assert undone==[{'selection':'xml_only_cues'}],undone
        page.wait_for_function('document.querySelector("#toast").textContent==="Merges with XML-only cues unstaged: 2"')
        assert page.locator('#nav-staged').inner_text()=='1' and page.locator('#metric-staged').inner_text()=='1'
        assert page.locator('#paired-export-summary').inner_text().startswith('1 staged merges')
        # The open comparison was one of the unstaged merges and no longer offers Undo.
        page.wait_for_selector('#detail-panel #stage-pair',state='attached')
        assert page.locator('#detail-panel #undo-pair').count()==0
        before=len(reads)
        page.locator('.nav[data-view="review"]').click()
        with page.expect_response(lambda response:urlsplit(response.url).path=='/api/merges/xml-only-cues'):
            page.locator('.nav[data-view="exports"]').click()
        assert reads[before:]==[0] and notice.is_hidden()
        # A saved workspace resumed while Prepare export is open brings its own count and keeper titles.
        shown='''()=>({workspace:document.querySelector('#paired-export-summary').textContent,
            visible:!document.querySelector('#xml-only-merges').hidden,count:document.querySelector('#xml-only-merges-count').textContent,
            titles:[...document.querySelectorAll('#xml-only-merges-titles bdi')].map(node=>node.textContent)})'''
        def follows(workspace,expected,moment):
            try:
                page.wait_for_function('([name,expected])=>{const now=('+shown+')();return now.workspace.endsWith(name) && now.visible===expected.visible'
                                       ' && (!expected.visible || now.count===expected.count && now.titles.join("|")===expected.titles.join("|"))}',
                                       arg=[workspace,expected],timeout=10000)
            except PlaywrightTimeoutError:
                raise AssertionError('The notice did not follow the resumed workspace '+moment+': '+
                                     json.dumps({'expected':expected,'shown':page.evaluate(shown)},ensure_ascii=False)) from None
        def held(path):
            deadline=time.monotonic()+10
            while not any(urlsplit(route.request.url).path==path for route in parked):
                assert time.monotonic()<deadline,'The resumed workspace did not ask for %s while %s was held'%(
                    path,', '.join(other for other in holding if other!=path) or 'nothing else')
                page.wait_for_timeout(20)
        def release(path):
            holding.remove(path)
            for route in [route for route in parked if urlsplit(route.request.url).path==path]:
                parked.remove(route);answers[path](route)
        previous=[]
        for workspace,keepers in saved.items():
            before=len(reads);page.locator('#open-sessions').click()
            # The refresh of the resumed workspace is held at its count of merges and at its candidate list. The
            # card names that workspace by then, and two things keep the notice of the previous workspace from
            # offering to unstage merges that are no longer loaded: the notice is hidden as soon as the other
            # workspace is loaded, and the new count is read before the other views.
            holding.extend(['/api/merges/xml-only-cues','/api/pairs'])
            page.locator('#sessions-dialog[open] [data-resume="'+workspace+'"]').click()
            held('/api/merges/xml-only-cues')
            now=page.evaluate(shown)
            assert now['workspace'].endswith(workspace) and not now['visible'] and not page.locator('#xml-only-merges-undo').is_visible(),\
                'While the count of the resumed workspace is read, the notice still shows: '+json.dumps(
                    {'workspace':workspace,'previous_keepers':previous,'shown':now},ensure_ascii=False)
            release('/api/merges/xml-only-cues')
            held('/api/pairs')
            expected={'visible':bool(keepers),'count':'Staged merges with XML-only cues: %d'%len(keepers) if keepers else None,'titles':keepers}
            follows(workspace,expected,'while it loads')
            release('/api/pairs')
            follows(workspace,expected,'once it has loaded')
            assert reads[before:]==[len(keepers)],reads
            previous=keepers
            # The resumed workspace refresh still reads other views; let it finish before the next step or the reload.
            watch.settle()
        assert resumed==list(saved),resumed
        # Native export is unavailable for an older library, so nothing would be refused and nothing is asked.
        session['metadata']['version']='6.7.7';found.update(count=2,keepers=2,titles=titles);before=len(reads)
        watch.reload(wait_until='networkidle');page.wait_for_selector('#detail-panel #stage-pair',state='attached')
        page.locator('.nav[data-view="exports"]').click();page.wait_for_selector('#native-version-note',state='visible')
        assert len(reads)==before and notice.is_hidden(),reads
        assert len(undone)==1 and not unexpected_mutations,(undone,unexpected_mutations)
        assert not errors,errors
        return {'count_and_keeper_titles':True,'escaped_titles':True,'beside_paired_export':True,'translated_count':True,
                'one_undo_request':True,'counters_refreshed':True,'hidden_at_zero':True,'follows_resumed_workspace':True,'not_asked_without_native_export':True,
                'transport':'synthetic browser responses; no source files or real decisions'}
    finally:
        holding.clear()
        while parked:
            try:parked.pop(0).abort()
            except PlaywrightError:pass
        context.close()


def check_empty_review_columns(browser,base,status):
    """Until the candidates of a loaded workspace are drawn, which mounts the review workspace, the empty review
    takes the narrow layout from its own width: at 930 px or less the list is above the comparison panel, in one
    column. Every window here is wider than 1,100 px, where the media query for narrow windows no longer applies.
    The review width changes in four ways: the review is opened at that width, the window is resized while the
    review is shown, only the sidebar changes, and the window is resized while another view is shown."""
    context=browser.new_context(locale='en-US',viewport={'width':1180,'height':900})
    context.add_init_script("localStorage.setItem('library-workbench.language.v1','en');localStorage.setItem('library-workbench.sidebar-size.v1','standard')")
    errors=[];unexpected_mutations=[]
    def synthetic_api(route):
        request=route.request;path=urlsplit(request.url).path
        # No workspace is loaded, so nothing mounts the review workspace. A captured library selected by an
        # earlier check would replace this review with its own.
        if path=='/api/journeys':
            route.fulfill(json={'sources':[], 'selected':'workspace', 'context':{'source':'workspace','tracks':0}, 'plans':[], 'steps':[]});return
        if path=='/api/status':route.fulfill(json={**status,'session':None,'example_available':False});return
        if request.method!='GET':unexpected_mutations.append(path);route.abort();return
        route.continue_()
    context.route('**/api/**',synthetic_api)
    page=context.new_page();page.on('pageerror',lambda error:errors.append(str(error)))
    shown='''()=>{const layout=document.querySelector('#view-review .review-layout');
        const list=layout.querySelector('.review-candidates').getBoundingClientRect(),panel=document.querySelector('#detail-panel').getBoundingClientRect();
        return {window:innerWidth,review:layout.getBoundingClientRect().width,columns:getComputedStyle(layout).gridTemplateColumns,
            stacked:panel.top>=list.bottom,mounted:Boolean(layout.querySelector('.review-list-heading')),
            empty:Boolean(document.querySelector('#pair-list .empty-state'))};}'''
    layouts=[]
    def columns(how,sidebar,width,narrow):
        expected='now=>now.review>0 && now.stacked===%s && now.columns.trim().split(/\\s+/).length===%d'%('true' if narrow else 'false',1 if narrow else 2)
        try:
            page.wait_for_function('()=>('+expected+')(('+shown+')())',polling='raf',timeout=5000)
        except PlaywrightTimeoutError:
            raise AssertionError('The empty review has the wrong number of columns: '+json.dumps(
                {'how':how,'sidebar':sidebar,'window':width,'one_column_expected':narrow,'shown':page.evaluate(shown)})) from None
        now=page.evaluate(shown)
        # The width falls in the band this case is about, and the workspace is still not mounted.
        assert now['window']==width>1100 and (now['review']<=930)==narrow and now['empty'] and not now['mounted'],(how,now)
        layouts.append('%s: %s sidebar, %d px window: review %d px, %s'%(how,sidebar,width,now['review'],now['columns']))
    def review():
        page.locator('.nav[data-view="review"]').click();page.wait_for_selector('#view-review',state='visible')
    try:
        page.goto(base,wait_until='networkidle');wait_started(page)
        # The review is 884 px wide at 1,180 px with the standard sidebar, 924 px at 1,180 px with the compact one and
        # at 1,280 px with the wide one, 1,024 px at 1,280 px with the compact one, and 1,144 px at 1,440 px with the
        # standard sidebar.
        review();columns('opened at this width','standard',1180,True)
        for sidebar,width,narrow in (('standard',1440,False),('compact',1180,True),('wide',1280,True),('standard',1180,True),('compact',1280,False)):
            page.select_option('#sidebar-size',sidebar);page.set_viewport_size({'width':width,'height':900})
            columns('window resized while shown',sidebar,width,narrow)
        page.select_option('#sidebar-size','wide');columns('only the sidebar changed','wide',1280,True)
        page.select_option('#sidebar-size','compact');columns('only the sidebar changed','compact',1280,False)
        page.select_option('#sidebar-size','standard');page.set_viewport_size({'width':1440,'height':900})
        columns('window resized while shown','standard',1440,False)
        page.locator('.nav[data-view="start"]').click();page.wait_for_selector('#view-review',state='hidden')
        page.set_viewport_size({'width':1180,'height':900});review()
        columns('window resized while another view was shown','standard',1180,True)
        assert not errors,errors
        assert not unexpected_mutations,unexpected_mutations
        return layouts
    finally:
        context.close()


def synthetic_statistics(tracks):
    from chart_views import collection_charts
    additions={'years':[{'year':2026,'tracks':tracks}],'unknown':0}
    histogram=[{'label':'5–10 min','count':tracks}]
    return {'counters':{'total':tracks,'rated':tracks,'analysed':tracks},'histogram':[],'addition_dates':additions,
            'charts':collection_charts([{'duration':360}]*tracks,histogram,additions)}


def keyboard_fixture(count=45):
    """Candidates for keyboard review: one full page of forty and a second page of five."""
    session,template=review_fixture();pairs=[]
    for number in range(1,count+1):
        label='Synthetic candidate %02d'%number
        tracks=[{**deepcopy(track),'track_id':'key-%02d-%s'%(number,side),'title':label} for track,side in zip(template['tracks'],'ab')]
        pairs.append({**deepcopy(template),'id':'key-pair-%02d'%number,'title':label,'tracks':tracks,'keeper':tracks[0]['track_id'],'conflicts':[]})
    session['counts'].update(tracks=2*count,xml_tracks=2*count,pairs=count)
    return session,pairs


# Start-up ends when BrowseState.start, its last step, returns. This marks that moment on the page.
STARTUP_ENDED_MARK='''(()=>{let state;Object.defineProperty(window,'BrowseState',{configurable:true,get(){return state;},set(value){
    const start=value.start;value.start=function(...args){try{return start.apply(this,args);}finally{window.workbenchStartupEnded=true;}};
    state=value;}});})()'''


def review_key_scene(browser,base,status,count=45,startup=False):
    """The workspace review with synthetic candidates, opened at the first one; every decision stays inside the browser.

    A check can hold the review between a key and its answer: hold() names request paths to park,
    parked() waits for such requests and release() answers them in the order they arrived.
    With ``startup`` the review is chosen while the Workbench is still starting: start-up is held at its list
    of journeys until the check calls release(), and window.workbenchStartupEnded is set when it has ended.
    """
    session,pairs=keyboard_fixture(count);by_id={pair['id']:pair for pair in pairs}
    decisions={};posted=[];rejected=[];group_stages=[];details=[];errors=[];unexpected_mutations=[];holding=[];waiting=[]
    def group_of(pair):
        return {'id':pair['id'].replace('pair','group'),'representative':pair['id'],'title':pair['title'],'artist':pair['artist'],
                'category':'review','track_ids':[track['track_id'] for track in pair['tracks']],'pair_ids':[pair['id']],'track_count':2,'pair_count':1}
    def synthetic_api(route):
        if any(urlsplit(route.request.url).path.startswith(prefix) for prefix in holding):waiting.append(route)
        else:answer(route)
    def answer(route):
        request=route.request;url=urlsplit(request.url);path=url.path
        if path=='/api/journeys':
            route.fulfill(json={'sources':[], 'selected':'workspace', 'context':{'source':'workspace','tracks':2*len(pairs)}, 'plans':[], 'steps':[]});return
        if path=='/api/status':route.fulfill(json={**status,'session':deepcopy(session),'example_available':False});return
        if path=='/api/pairs':
            query={key:values[0] for key,values in parse_qs(url.query,keep_blank_values=True).items()}
            mode=query.get('filter','all');offset=int(query.get('offset',0))
            # As in the application: Staged lists merges, Review lists candidates without a decision.
            # The search text is not applied; the check reads it from the request.
            listed=[pair for pair in pairs if mode=='all' or
                    (decisions.get(pair['id'],{}).get('action')=='merge' if mode=='staged' else mode=='review' and pair['id'] not in decisions)]
            if query.get('view')=='groups':rows=[group_of(pair) for pair in listed[offset:offset+40]]
            else:rows=[{'id':pair['id'],'title':pair['title'],'artist':pair['artist'],'cue_equal':False,'category':'review',
                        'cue_a':{'total':2},'cue_b':{'total':2},'decision':decisions.get(pair['id'])} for pair in listed[offset:offset+40]]
            route.fulfill(json={'rows':rows,'total':len(listed),'offset':offset,'groups':len(listed),'tracks':2*len(listed),'pair_count':len(listed),
                                'review_groups':len(listed),'potential_reduction':len(listed),'facets':{}});return
        if path.startswith('/api/pair/'):
            pair=by_id[path.rsplit('/',1)[1]];details.append(pair['id'])
            route.fulfill(json={**deepcopy(pair),'decision':decisions.get(pair['id'])});return
        if path=='/api/decision':
            assert request.method=='POST'
            body=request.post_data_json
            if body['pair']=='key-pair-09' and body['action']=='merge':
                rejected.append(body);route.fulfill(status=400,json={'error':'Review the remaining cue or rating conflict before staging this merge'});return
            posted.append(body)
            if body['action']=='undo':decisions.pop(body['pair'],None)
            else:decisions[body['pair']]=body
            session['staged']=sum(choice['action']=='merge' for choice in decisions.values())
            route.fulfill(json={'session':deepcopy(session)});return
        if path=='/api/group/details':
            ids=parse_qs(url.query)['ids'][0].split(',')
            pair=next(pair for pair in pairs if pair['tracks'][0]['track_id'] in ids)
            route.fulfill(json={'keeper':pair['keeper'],'tracks':deepcopy(pair['tracks'])});return
        if path=='/api/group/preview':
            body=request.post_data_json
            rows=[{'track_id':i,'status':'keeper' if i==body['keeper'] else 'ready','reason':''} for i in body['track_ids']]
            route.fulfill(json={'keeper':body['keeper'],'rows':rows,'counts':{'ready':1,'held':0,'excluded':0,'already_staged':0},'held':{}});return
        if path=='/api/group/stage':
            body=request.post_data_json;group_stages.append(body)
            route.fulfill(json={'session':deepcopy(session),'count':1,'held':{}});return
        if path=='/api/statistics':route.fulfill(json=synthetic_statistics(2*len(pairs)));return
        if path=='/api/playback/availability':
            assert request.method=='POST'
            route.fulfill(json={'tracks':{tid:False for tid in request.post_data_json['track_ids']}});return
        # A regression must never send a synthetic decision to the real application.
        if request.method!='GET':unexpected_mutations.append(path);route.abort();return
        route.continue_()
    context=browser.new_context(locale='en-US',viewport={'width':1440,'height':1000})
    context.add_init_script("localStorage.setItem('library-workbench.language.v1','en');localStorage.setItem('library-workbench.sidebar-size.v1','standard')")
    if startup:context.add_init_script(STARTUP_ENDED_MARK)
    context.route('**/api/**',synthetic_api)
    page=context.new_page();page.on('pageerror',lambda error:errors.append(str(error)));watch=RequestWatch(page)
    read='''()=>({position:(node=>node && !node.hidden?node.textContent:null)(document.querySelector('#review-position')),
        row:document.querySelector('#pair-list .pair-row.selected')?.dataset.pair ?? null,
        title:document.querySelector('#detail-panel .detail-head h3')?.textContent ?? null})'''
    def shown(position,number,total=count,kind='pair'):
        """Wait until the counter, the selected row and the comparison all show one candidate."""
        expected={'position':'Candidate %s of %s'%(format(position,','),format(total,',')),'row':'key-%s-%02d'%(kind,number),'title':'Synthetic candidate %02d'%number}
        try:
            page.wait_for_function('expected=>JSON.stringify(('+read+')())===JSON.stringify(expected)',arg=expected,timeout=5000)
        except PlaywrightTimeoutError:
            raise AssertionError('Review position: expected '+json.dumps(expected)+', shown '+json.dumps(page.evaluate(read))) from None
    def toast(text):
        try:page.wait_for_function('text=>document.querySelector("#toast").textContent===text',arg=text,timeout=5000)
        except PlaywrightTimeoutError:raise AssertionError('Notification: expected '+text+', shown '+page.locator('#toast').inner_text()) from None
    def pairs_loaded(**expected):
        return page.expect_response(lambda response:urlsplit(response.url).path=='/api/pairs' and
            all(parse_qs(urlsplit(response.url).query,keep_blank_values=True).get(key)==[value] for key,value in expected.items()))
    def keys(text):
        for key in text:page.keyboard.press(key)
    def ignored(text,position,number,**scope):
        """The keys change neither the candidate nor a decision; a following J still moves by one."""
        before=(len(posted),len(group_stages),len(details))
        keys(text);page.wait_for_timeout(350)
        assert (len(posted),len(group_stages),len(details))==before,(text,posted[before[0]:],group_stages[before[1]:],details[before[2]:])
        shown(position,number,**scope)
    # Dispatched to the page, so that no browser acts on a shortcut or a native list of its own during the check.
    press='''([selector,key,code,modifiers])=>document.querySelector(selector).dispatchEvent(new KeyboardEvent('keydown',{key,code,bubbles:true,cancelable:true,...modifiers}))'''
    def refused(selector,events,position,number):
        """Key events that the review leaves alone: not cancelled, no request, the same candidate."""
        before=(len(posted),len(group_stages),len(details))
        for key,code,modifiers in events:assert page.evaluate(press,[selector,key,code,modifiers]) is True,(selector,key,code,modifiers)
        page.wait_for_timeout(350)
        assert (len(posted),len(group_stages),len(details))==before,(selector,events,posted[before[0]:],group_stages[before[1]:],details[before[2]:])
        shown(position,number)
    def hold(*prefixes):holding.extend(prefixes)
    def parked(number,limit=5):
        deadline=time.monotonic()+limit
        while len(waiting)<number:
            assert time.monotonic()<deadline,'Expected %d parked requests, found %s'%(number,[urlsplit(route.request.url).path for route in waiting])
            page.wait_for_timeout(20)
    def release():
        holding.clear()
        while waiting:answer(waiting.pop(0))
    def close():
        """End the review; a request that a failed flow left parked is dropped first."""
        holding.clear()
        while waiting:
            try:waiting.pop(0).abort()
            except PlaywrightError:pass
        context.close()
    busy='document.querySelector("#view-review .review-layout").dataset.reviewBusy==="true"'
    def settle():
        """Wait until the review has finished every step asked for."""
        page.wait_for_function('!('+busy+')')
    def quiet():
        """Every step has finished, and time has passed for a request that must not follow."""
        settle();page.wait_for_timeout(350);settle()
    buttons={'m':'#stage-pair','s':'#skip-pair','u':'#undo-pair','g':'#stage-group'}
    # The review workspace's distance from the top of the window: a decision or a move leaves it where it is.
    placed='document.querySelector("#view-review .review-layout").getBoundingClientRect().top'
    def ready(key):
        """Wait until a decision key can be taken: the review has finished every step and the key's button is
        enabled. The button must then be on screen, as the review requires; Enter presses the focused button.
        Returns the place of the review workspace in the window and the window position."""
        settle()
        selector=buttons.get(key)
        if selector:page.wait_for_selector(selector+':enabled')
        button=page.locator(selector) if selector else page.locator('#view-review button:focus, .review-drawer button:focus')
        where=page.evaluate('['+placed+',scrollY]')
        assert button.evaluate('node=>{const box=node.getBoundingClientRect();return box.width>0 && box.bottom>0 && box.top<innerHeight}'),\
            'The button of the %s key is out of view; the window is at %s'%(key.upper(),where[1])
        return where
    def decide(key):
        """Press a decision key that must be taken, once it can be, and wait until its decision is saved and the
        review has been redrawn. The window does not move."""
        where=ready(key)
        before=len(posted)+len(group_stages);deadline=time.monotonic()+5
        page.keyboard.press(key)
        while len(posted)+len(group_stages)==before:
            assert time.monotonic()<deadline,'The '+key.upper()+' key saved no decision'
            page.wait_for_timeout(20)
        settle()
        after=page.evaluate('['+placed+',scrollY]')
        assert abs(after[0]-where[0])<=1,'The window moved by itself after the %s key: from %s to %s'%(key.upper(),where[1],after[1])
    def asked():return [body['pair']+' '+body['action'] for body in posted]
    def title():return page.locator('#detail-panel .detail-head h3').inner_text()
    def reveal():
        """Bring the comparison into view, as J and K do: a decision needs its button on screen."""
        page.evaluate('document.querySelector("#view-review .review-layout").scrollIntoView({block:"nearest",behavior:"instant"})')
        assert on_screen('#stage-pair')
    def on_screen(selector):
        return page.locator(selector).evaluate('node=>{const box=node.getBoundingClientRect();return box.width>0 && box.top>=0 && box.bottom<=innerHeight}')
    def focused():
        """The focused element: the candidate of a row, or the id of a control."""
        return page.evaluate('(node=>node.dataset.pair || node.id || node.tagName)(document.activeElement)')
    try:
        if startup:
            # Start-up reads the journeys last. Held there, it cannot end before the check lets it.
            hold('/api/journeys');page.goto(base,wait_until='domcontentloaded');parked(1,limit=30)
        else:
            page.goto(base,wait_until='networkidle');wait_started(page)
        page.locator('.nav[data-view="review"]').click()
        page.wait_for_selector('#detail-panel .sibling.chosen')
        shown(1,1)
    except BaseException:
        close();raise
    return SimpleNamespace(page=page,close=close,decisions=decisions,posted=posted,rejected=rejected,group_stages=group_stages,
        details=details,errors=errors,unexpected_mutations=unexpected_mutations,shown=shown,toast=toast,pairs_loaded=pairs_loaded,keys=keys,
        ignored=ignored,refused=refused,press=press,hold=hold,parked=parked,release=release,busy=busy,settle=settle,quiet=quiet,ready=ready,decide=decide,
        asked=asked,title=title,reveal=reveal,on_screen=on_screen,focused=focused,placed=placed,watch=watch)


def check_review_keys(browser,base,output,status):
    """Keyboard triage in the workspace review, from the first key to the narrow drawer."""
    scene=review_key_scene(browser,base,status);page,posted,rejected,group_stages,details=scene.page,scene.posted,scene.rejected,scene.group_stages,scene.details
    shown,toast,pairs_loaded,keys,ignored,refused,press,errors,unexpected_mutations=scene.shown,scene.toast,scene.pairs_loaded,scene.keys,scene.ignored,scene.refused,scene.press,scene.errors,scene.unexpected_mutations
    try:
        assert page.evaluate("I18n.t('Candidate {position} of {total}',{position:120,total:3340})")=='Candidate 120 of 3,340'
        assert page.locator('#review-position').get_attribute('role')=='status'
        # A decision replaces content inside #view-review above the workspace. As a size container, #view-review let
        # WebKit lay the page out once without that content and pull the window up; window_stays_in_place shows it.
        container=page.evaluate('getComputedStyle(document.querySelector("#view-review")).containerType')
        assert container=='normal','#view-review is a size container ('+container+')'

        # The switch is always shown. The key list is closed until asked for and names every key beside its action.
        shortcuts=page.locator('#review-shortcuts')
        assert shortcuts.evaluate('node=>node.tagName==="DETAILS" && !node.open')
        assert shortcuts.locator('summary').inner_text()=='Keyboard shortcuts'
        assert page.locator('#review-keys').is_checked() and page.locator('#review-keys').is_visible()
        assert page.locator('label:has(#review-keys)').inner_text().strip()=='Use keyboard shortcuts in Duplicate review'
        assert_readable_review_controls(page,output,'keys')
        shortcuts.locator('summary').click()
        listed=lambda:shortcuts.locator('dt:visible,dd:visible').all_inner_texts()
        assert listed()==['J','Next candidate','K','Previous candidate','M','Stage merge','S','Skip','U','Undo'],listed()
        assert shortcuts.locator('p').all_inner_texts()==[
            'The shortcuts act on the selected candidate. They are ignored while you type in a field or another dialog is open.',
            'A decision key acts only on the comparison on screen. When the comparison is out of sight, the first press brings it into view. '
            'While a candidate is loading or a decision is being saved, the key is ignored.'],shortcuts.locator('p').all_inner_texts()
        page.locator('.review-shortcuts').screenshot(path=str(output/'duplicate-review-shortcuts.png'))
        assert page.locator('#stage-pair').get_attribute('aria-keyshortcuts')=='M'
        assert page.locator('#skip-pair').get_attribute('aria-keyshortcuts')=='S'

        # A decision key needs its button on screen: at the top of the page the comparison is out of sight.
        # The first press decides nothing and brings the comparison into view. Undo has no button here.
        page.evaluate('scrollTo(0,0)')
        assert page.locator('#stage-pair').evaluate('button=>button.getBoundingClientRect().top>=innerHeight')
        ignored('u',1,1)
        assert page.evaluate('scrollY')==0
        ignored('s',1,1)
        assert scene.on_screen('#skip-pair') and scene.on_screen('#stage-pair')
        page.evaluate('scrollTo(0,0)')
        # Next and previous bring the workspace into view. The first candidate has no previous one.
        # Quick presses are kept in order.
        page.keyboard.press('j');shown(2,2)
        assert page.locator('#stage-pair').evaluate('button=>{const box=button.getBoundingClientRect();return box.top>=0 && box.bottom<=innerHeight}')
        page.keyboard.press('k');shown(1,1)
        before=len(details);keys('kj');shown(2,2)
        assert details[before:]==['key-pair-02'],details[before:]
        keys('jjj');shown(5,5)
        keys('kkkk');shown(1,1)

        # Past the last row of a page: the next page and its first row. Backwards: the previous page and its last row.
        page.locator('[data-pair="key-pair-40"]').click();shown(40,40)
        with pairs_loaded(offset='40'):page.keyboard.press('j')
        shown(41,41)
        assert page.locator('#page-range').inner_text().startswith('41–45 of 45 pairs'),page.locator('#page-range').inner_text()
        assert page.locator('#pair-list .pair-row').count()==5
        with pairs_loaded(offset='0'):page.keyboard.press('k')
        shown(40,40)
        assert page.locator('#page-range').inner_text().startswith('1–40 of 45 pairs'),page.locator('#page-range').inner_text()
        assert page.locator('#pair-list .pair-row.selected').evaluate('''row=>{
            const list=row.closest('#pair-list').getBoundingClientRect(),box=row.getBoundingClientRect();
            return box.top>=list.top-1 && box.bottom<=list.bottom+1}'''),'The selected row is outside the visible list'
        keys('jjjjj');shown(45,45)
        ignored('j',45,45)
        keys('kkkkk');shown(40,40)
        page.locator('[data-pair="key-pair-01"]').click();shown(1,1)

        # Focus on a row follows the selection, so Enter opens the selected candidate.
        page.locator('[data-pair="key-pair-01"]').focus()
        page.keyboard.press('j');shown(2,2)
        assert page.evaluate('document.activeElement.dataset.pair')=='key-pair-02'

        # Stage, undo and skip the current candidate.
        scene.decide('m');toast('Decision saved to this workspace')
        assert posted==[{'pair':'key-pair-02','action':'merge','keeper':'key-02-a','prefer_auto':False,'prefer_rating':False}],posted
        shown(2,2)
        assert page.locator('[data-pair="key-pair-02"] .badge').inner_text()=='Staged'
        assert page.locator('#undo-pair').get_attribute('aria-keyshortcuts')=='U'
        scene.decide('u');toast('Decision undone')
        assert posted[1:]==[{'pair':'key-pair-02','action':'undo','keeper':'key-02-a','prefer_auto':False,'prefer_rating':False}],posted
        page.wait_for_selector('#undo-pair',state='detached')
        assert page.locator('[data-pair="key-pair-02"] .badge').inner_text()=='Review'
        # Without a decision there is nothing to undo, and a pair has no group to stage.
        ignored('ug',2,2)
        page.keyboard.press('j');shown(3,3)
        scene.decide('s');toast('Decision saved to this workspace')
        assert posted[2:]==[{'pair':'key-pair-03','action':'skip','keeper':'key-03-a','prefer_auto':False,'prefer_rating':False}],posted
        shown(3,3)
        assert page.locator('[data-pair="key-pair-03"] .badge').inner_text()=='Skipped'

        # A ticked review option is not a text field: the next key stages with it.
        page.keyboard.press('j');shown(4,4)
        page.locator('#accept-auto').focus();page.keyboard.press('Space')
        scene.decide('m')
        assert page.locator('#undo-pair').is_visible()
        assert posted[3:]==[{'pair':'key-pair-04','action':'merge','keeper':'key-04-a','prefer_auto':True,'prefer_rating':False}],posted

        # The same letters typed into the search field are text, and nothing else.
        page.locator('#search').click()
        with pairs_loaded(q='jkmsug'):page.keyboard.type('jkmsug')
        assert page.locator('#search').input_value()=='jkmsug'
        ignored('',4,4)
        assert len(posted)==4 and not group_stages,(posted,group_stages)
        with pairs_loaded(q=''):page.locator('#search').fill('')
        # A select keeps its own letter keys.
        refused('#policy',[(key,'Key'+key.upper(),{}) for key in 'jkmsug'],4,4)
        # Modifier keys belong to the browser and to assistive software.
        refused('body',[('m','KeyM',{'ctrlKey':True}),('s','KeyS',{'altKey':True}),('u','KeyU',{'metaKey':True}),
                        ('J','KeyJ',{'shiftKey':True}),('k','KeyK',{'altKey':True}),('j','KeyJ',{'ctrlKey':True}),
                        ('j','KeyJ',{'modifierAltGraph':True})],4,4)
        # A slider, and a button that keeps Enter and Space to itself, pass the letters on.
        assert page.evaluate(press,['#audition-volume','j','KeyJ',{}]) is False;shown(5,5)
        page.locator('#detail-panel [data-file-detail]').first.focus()
        page.keyboard.press('k');shown(4,4)
        # An open dialog takes the keys.
        page.locator('#bulk-ready').click();page.wait_for_selector('#batch-dialog[open]')
        ignored('jkmsug',4,4)
        page.keyboard.press('Escape');page.wait_for_selector('#batch-dialog[open]',state='hidden')
        # Another page of the application does not react.
        page.locator('.nav[data-view="activity"]').click();page.wait_for_selector('#view-review',state='hidden')
        ignored('jkmsug',4,4)
        page.locator('.nav[data-view="review"]').click();page.wait_for_selector('#view-review',state='visible')
        page.keyboard.press('j');shown(5,5)

        # A keyboard layout without Latin letters uses the same physical keys; a Latin layout uses its letters.
        assert page.evaluate(press,['body','о','KeyJ',{}]) is False;shown(6,6)
        assert page.evaluate(press,['body','j','KeyC',{}]) is False;shown(7,7)
        refused('body',[('q','KeyJ',{}),(',','KeyM',{}),('ü','KeyG',{})],7,7)
        # Greek, Arabic and Thai; on a Thai keyboard J types a combining tone mark, not a letter.
        for key,code,number in (('ξ','KeyJ',8),('ن','KeyK',7),('่','KeyJ',8),('า','KeyK',7)):
            assert page.evaluate(press,['body',key,code,{}]) is False,(key,code);shown(number,number)
        # A key that an input method is composing belongs to it, also when the browser does not say so.
        refused('body',[('j','KeyJ',{'isComposing':True}),('j','KeyJ',{'keyCode':229}),('Process','KeyK',{'keyCode':229})],7,7)

        # A refused decision is reported, and the key typed behind it is dropped instead of leaving the candidate.
        keys('jj');shown(9,9)
        scene.ready('m');scene.hold('/api/decision');keys('mj');scene.parked(1);scene.release()
        page.wait_for_function('document.querySelector("#toast").dataset.severity==="error"')
        assert 'Review the remaining cue or rating conflict before staging this merge' in page.locator('#toast').inner_text()
        ignored('',9,9)
        assert [body['pair'] for body in rejected]==['key-pair-09'] and len(posted)==4,(rejected,posted)
        keys('kk');shown(7,7)

        # The switch turns the keys off and stops announcing them, and the choice is remembered.
        page.locator('#review-keys').uncheck()
        assert page.locator('#stage-pair').get_attribute('aria-keyshortcuts') is None
        assert page.evaluate("localStorage.getItem('workbench-review-keys')")=='off'
        ignored('jkmsug',7,7)
        scene.watch.reload(wait_until='networkidle')
        page.wait_for_selector('#view-review #detail-panel .sibling.chosen');shown(1,1)
        assert not page.locator('#review-keys').is_checked()
        assert page.locator('#stage-pair').get_attribute('aria-keyshortcuts') is None
        ignored('jkmsug',1,1)
        page.locator('#review-keys').check();page.locator('#review-shortcuts summary').click()
        assert page.evaluate("localStorage.getItem('workbench-review-keys')") is None
        assert page.locator('#stage-pair').get_attribute('aria-keyshortcuts')=='M'
        keys('jj');shown(3,3)

        # In another language the counter, the switch and the key list are translated; the keys are the same.
        def language(code):
            page.select_option('#language',code)
            page.wait_for_function('code=>document.documentElement.lang===code && document.documentElement.dataset.languageBusy!=="true"',arg=code)
            page.locator('#language').blur()
        language('de')
        assert page.locator('#review-position').inner_text()=='Kandidat 3 von 45'
        assert page.locator('label:has(#review-keys)').inner_text().strip()=='Tastaturkürzel in der Duplikatprüfung verwenden'
        assert shortcuts.locator('summary').inner_text()=='Tastaturkürzel'
        assert listed()==['J','Nächster Kandidat','K','Vorheriger Kandidat','M','Zusammenführung vormerken','S','Überspringen','U','Rückgängig'],listed()
        assert page.locator('#stage-pair').get_attribute('aria-keyshortcuts')=='M'
        page.keyboard.press('j')
        page.wait_for_function('document.querySelector("#review-position").textContent==="Kandidat 4 von 45"')
        page.keyboard.press('k')
        page.wait_for_function('document.querySelector("#review-position").textContent==="Kandidat 3 von 45"')
        language('en');shown(3,3)

        # A decision that removes the candidate from a filtered list keeps the place in that list.
        with pairs_loaded(filter='review'):page.locator('[data-filter="review"]').click()
        # Candidates 3 (skipped) and 4 (staged) are not in this list; the selection starts at its first row.
        shown(1,1,total=43)
        keys('jjj');shown(4,6,total=43)
        scene.decide('m');shown(4,7,total=42)
        assert posted[4:]==[{'pair':'key-pair-06','action':'merge','keeper':'key-06-a','prefer_auto':False,'prefer_rating':False}],posted
        # The last decision of a filtered list leaves an empty list, not an error.
        with pairs_loaded(filter='staged'):page.locator('[data-filter="staged"]').click()
        shown(1,4,total=2)
        scene.decide('u');shown(1,6,total=1)
        scene.decide('u');toast('Decision undone')
        page.wait_for_function('document.querySelector("#review-position").hidden && document.querySelector("#detail-panel .detail-empty")')
        assert [choice['pair']+' '+choice['action'] for choice in posted[5:]]==['key-pair-04 undo','key-pair-06 undo'],posted
        before=len(posted);keys('jkmsug');page.wait_for_timeout(350)
        assert len(posted)==before and not group_stages
        assert page.locator('#toast').get_attribute('data-severity')=='status',page.locator('#toast').inner_text()
        with pairs_loaded(filter='all'):page.locator('[data-filter="all"]').click()
        shown(1,1)
        # A decision and the move typed straight after it: the decision is finished first, on its own candidate.
        scene.ready('m');scene.hold('/api/decision');keys('mj');scene.parked(1);scene.release()
        shown(2,2)
        assert posted[-1]=={'pair':'key-pair-01','action':'merge','keeper':'key-01-a','prefer_auto':False,'prefer_rating':False},posted[-1]

        # Recording groups: the same keys, counted in groups, and G for the group plan.
        with pairs_loaded(view='groups'):page.select_option('#review-mode','groups')
        shown(1,1,kind='group')
        page.wait_for_selector('#stage-group:enabled')
        assert page.locator('#stage-group').get_attribute('aria-keyshortcuts')=='G'
        assert listed()[-2:]==['G','Stage this recording group'],listed()
        page.locator('#review-mode').blur()
        page.keyboard.press('j');shown(2,2,kind='group')
        # G stages the plan of the group on screen.
        page.keyboard.press('j');shown(3,3,kind='group')
        scene.decide('g')
        assert 'siblings staged' in page.locator('#toast').inner_text(),page.locator('#toast').inner_text()
        assert [body['track_ids'] for body in group_stages]==[['key-03-a','key-03-b']],group_stages
        shown(3,3,kind='group')
        page.locator('[data-pair="key-group-40"]').click();shown(40,40,kind='group')
        with pairs_loaded(offset='40',view='groups'):page.keyboard.press('j')
        shown(41,41,kind='group')
        with pairs_loaded(offset='0',view='groups'):page.keyboard.press('k')
        shown(40,40,kind='group')
        with pairs_loaded(view='pairs'):page.select_option('#review-mode','pairs')
        shown(1,1)
        # Beside the list the comparison does not repeat the position.
        assert page.locator('#detail-panel .review-drawer-position').count()==1 and not page.locator('#detail-panel .review-drawer-position').is_visible()
        page.screenshot(path=str(output/'duplicate-review-keys.png'))

        # Narrow layout: the comparison is a drawer. J and K move in the list behind the closed drawer.
        # A decision needs the visible comparison: its first press opens the drawer and decides nothing.
        page.set_viewport_size({'width':390,'height':844})
        page.wait_for_function('document.querySelector("#view-review .review-layout").dataset.reviewCompact==="true"')
        page.locator('#review-mode').blur()
        before=len(posted);page.keyboard.press('j');shown(2,2)
        assert page.locator('.review-drawer[open]').count()==0
        ignored('u',2,2)
        assert page.locator('.review-drawer[open]').count()==0
        page.keyboard.press('m')
        page.wait_for_selector('.review-drawer[open] #stage-pair');scene.quiet()
        assert len(posted)==before,posted[before:]
        assert page.locator('.review-drawer[open] #detail-panel .detail-head h3').inner_text()=='Synthetic candidate 02'
        # The drawer covers the list and its counter, so the heading bar of the drawer shows the position.
        position=page.locator('.review-drawer[open] .review-panel-heading .review-drawer-position')
        assert position.is_visible() and position.inner_text()=='Candidate 2 of 45',position.inner_text()
        # With the drawer open the keys act inside it, and focus stays inside it.
        page.keyboard.press('j');shown(3,3)
        page.wait_for_selector('.review-drawer[open] #detail-panel .detail-head')
        assert position.is_visible() and position.inner_text()=='Candidate 3 of 45',position.inner_text()
        assert page.evaluate('document.activeElement.matches(".review-drawer[open] .review-panel-heading h3")')
        scene.decide('m');toast('Decision saved to this workspace')
        assert page.locator('.review-drawer[open] #undo-pair').is_visible()
        assert posted[before:]==[{'pair':'key-pair-03','action':'merge','keeper':'key-03-a','prefer_auto':False,'prefer_rating':False}],posted[before:]
        assert page.evaluate('document.activeElement.matches(".review-drawer[open] .review-panel-heading h3")')
        page.screenshot(path=str(output/'duplicate-review-keys-narrow.png'))
        page.keyboard.press('Escape');page.wait_for_selector('.review-drawer[open]',state='hidden')
        assert not errors,errors
        assert not unexpected_mutations,unexpected_mutations
        return {'next_and_previous_across_pages':True,'stage_skip_and_undo_by_key':True,'position_counter_counts_filtered_result':True,
                'typing_in_fields_ignored':True,'modifiers_dialogs_and_other_pages_ignored':True,'shortcuts_can_be_turned_off':True,
                'place_kept_after_filtered_decision':True,'recording_group_keys':True,'narrow_drawer_keys':True}
    finally:
        scene.close()


def review_key_flow(count=45,startup=False):
    """Give a flow a review of its own and require that the page raised no script error."""
    def bind(flow):
        def run(browser,base,status):
            scene=review_key_scene(browser,base,status,count,startup)
            try:
                flow(scene);scene.quiet()
                assert not scene.errors,scene.errors
                assert not scene.unexpected_mutations,scene.unexpected_mutations
            finally:
                scene.close()
        run.__name__=flow.__name__;run.__doc__=flow.__doc__
        return run
    return bind


@review_key_flow()
def decision_behind_a_move(scene):
    """A decision asked for while a move is loading is not taken for the candidate that the move brings."""
    page,posted,shown=scene.page,scene.posted,scene.shown
    scene.reveal()
    # J has been pressed and candidate 2 has not arrived: candidate 1 is still on screen.
    scene.hold('/api/pair/');page.keyboard.press('j');scene.parked(1)
    assert scene.title()=='Synthetic candidate 01'
    scene.keys('ms');page.locator('#stage-pair').click();page.locator('#skip-pair').click()
    scene.release();shown(2,2);scene.quiet()
    assert posted==[],posted
    # Once the candidate is shown its keys act again.
    scene.decide('m');page.keyboard.press('k');shown(1,1);scene.decide('m')
    assert scene.asked()==['key-pair-02 merge','key-pair-01 merge'],posted
    # Undo typed behind J would undo the decision of candidate 2. The review says that it is busy.
    scene.hold('/api/pair/');page.keyboard.press('j');scene.parked(1)
    assert scene.title()=='Synthetic candidate 01'
    page.keyboard.press('u');page.locator('#undo-pair').click()
    busy=page.evaluate(scene.busy)
    scene.release();shown(2,2);scene.quiet()
    assert len(posted)==2,posted[2:]
    assert busy and not page.evaluate(scene.busy)
    scene.decide('u')
    assert scene.asked()[2:]==['key-pair-02 undo'],posted

    # Recording groups: G typed behind J does not stage the group that J brings.
    with scene.pairs_loaded(view='groups'):page.select_option('#review-mode','groups')
    shown(1,1,kind='group');page.wait_for_selector('#stage-group:enabled');page.locator('#review-mode').blur()
    scene.hold('/api/group/details');page.keyboard.press('j');scene.parked(1)
    assert scene.title()=='Synthetic candidate 01'
    page.keyboard.press('g');page.locator('#stage-group').click()
    scene.release();shown(2,2,kind='group');page.wait_for_selector('#stage-group:enabled');scene.quiet()
    assert scene.group_stages==[],scene.group_stages
    # G stages the plan on screen. While the plan of a group is still being worked out, there is none to stage.
    scene.hold('/api/group/preview');page.keyboard.press('j');shown(3,3,kind='group');scene.parked(1)
    assert page.locator('#stage-group').is_disabled()
    page.keyboard.press('g')
    scene.release();page.wait_for_selector('#stage-group:enabled');scene.quiet()
    assert scene.group_stages==[],scene.group_stages
    scene.decide('g')
    assert [body['track_ids'] for body in scene.group_stages]==[['key-03-a','key-03-b']],scene.group_stages


@review_key_flow()
def second_decision_before_the_first_has_answered(scene):
    """In a list that loses decided candidates, a decision pressed again too early is not taken for the next candidate."""
    page,posted,shown=scene.page,scene.posted,scene.shown
    with scene.pairs_loaded(filter='review'):page.locator('[data-filter="review"]').click()
    shown(1,1);scene.reveal()
    scene.ready('s');scene.hold('/api/decision');page.keyboard.press('s');scene.parked(1)
    assert scene.title()=='Synthetic candidate 01'
    scene.keys('sm');page.locator('#skip-pair').click();page.locator('#stage-pair').click()
    scene.release();scene.quiet()
    assert scene.asked()==['key-pair-01 skip'],posted
    # Candidate 2 has taken the place and is on screen: now S skips it.
    shown(1,2,total=44);scene.decide('s')
    assert scene.asked()[1:]==['key-pair-02 skip'],posted
    shown(1,3,total=43)

    # Staged: a second U would undo the staged merge that follows.
    for number in (5,6,7):
        scene.decisions['key-pair-%02d'%number]={'pair':'key-pair-%02d'%number,'action':'merge','keeper':'key-%02d-a'%number,'prefer_auto':False,'prefer_rating':False}
    with scene.pairs_loaded(filter='staged'):page.locator('[data-filter="staged"]').click()
    shown(1,5,total=3)
    scene.ready('u');scene.hold('/api/decision');page.keyboard.press('u');scene.parked(1)
    assert scene.title()=='Synthetic candidate 05'
    page.keyboard.press('u');page.locator('#undo-pair').click()
    scene.release();scene.quiet()
    assert scene.asked()[2:]==['key-pair-05 undo'],posted
    shown(1,6,total=2)


@review_key_flow()
def focus_after_keys(scene):
    """A key redraws the list or the comparison; keyboard focus stays on the selected row or on the same control."""
    page,shown,focused=scene.page,scene.shown,scene.focused
    scene.reveal()
    # Focus on a row follows the selection, through a move and through a decision that redraws the list.
    page.locator('[data-pair="key-pair-01"]').focus()
    page.keyboard.press('j');shown(2,2)
    assert focused()=='key-pair-02',focused()
    for key in 'mus':
        scene.decide(key)
        assert focused()=='key-pair-02',(key,focused())
    assert scene.asked()==['key-pair-02 merge','key-pair-02 undo','key-pair-02 skip'],scene.posted
    # A list that loses the decided candidate: focus is on the row that took its place.
    with scene.pairs_loaded(filter='review'):page.locator('[data-filter="review"]').click()
    shown(1,1,total=44);page.locator('[data-pair="key-pair-01"]').focus()
    scene.decide('m');shown(1,3,total=43)
    assert focused()=='key-pair-03',focused()
    with scene.pairs_loaded(filter='all'):page.locator('[data-filter="all"]').click()
    shown(3,3)

    # Focus in the comparison returns to the same control of the candidate now shown.
    page.locator('#accept-auto').focus()
    page.keyboard.press('j');shown(4,4)
    assert focused()=='accept-auto',focused()
    page.keyboard.press('j');shown(5,5);scene.decide('m')
    assert focused()=='accept-auto',focused()
    page.locator('#skip-pair').focus()
    page.keyboard.press('k');shown(4,4)
    assert focused()=='skip-pair',focused()
    # Enter on a focused button is the click of that button, and focus stays on it.
    page.locator('#stage-pair').focus();scene.decide('Enter')
    assert scene.asked()[4:]==['key-pair-05 merge','key-pair-04 merge'] and focused()=='stage-pair',(scene.posted[4:],focused())
    # A control that the new comparison does not have: focus goes to the heading of the comparison.
    page.locator('#undo-pair').focus();scene.decide('u')
    page.wait_for_selector('#undo-pair',state='detached')
    assert page.evaluate('document.activeElement.matches("#detail-panel .review-panel-heading h3")'),focused()
    # Focus that the reader has moved elsewhere in the meantime is left alone.
    scene.hold('/api/pair/');page.keyboard.press('j');scene.parked(1)
    page.locator('#search').focus()
    scene.release();shown(5,5);scene.settle()
    assert focused()=='search',focused()
    # Focus moved to a control of the comparison while a decision is saved: the comparison is redrawn and focus is
    # on the same control of the new one, from a row as from the list itself, where the reveal of a filter puts it.
    page.locator('[data-pair="key-pair-05"]').focus()
    scene.ready('s');scene.hold('/api/decision');page.keyboard.press('s');scene.parked(1)
    page.locator('#stage-pair').focus()
    scene.release();scene.settle()
    assert scene.asked()[-1]=='key-pair-05 skip' and focused()=='stage-pair',(scene.posted[-1:],focused())
    with scene.pairs_loaded(filter='review'):page.locator('[data-filter="review"]').click()
    shown(1,3,total=42);scene.settle()
    assert focused()=='pair-list',focused()
    scene.ready('s');scene.hold('/api/decision');page.keyboard.press('s');scene.parked(1)
    page.locator('#stage-pair').focus()
    scene.release();shown(1,4,total=41);scene.settle()
    assert scene.asked()[-1]=='key-pair-03 skip' and focused()=='stage-pair',(scene.posted[-1:],focused())
    # A decision that empties the list: focus on the row goes to the message that takes the place of the rows.
    with scene.pairs_loaded(filter='staged'):page.locator('[data-filter="staged"]').click()
    shown(1,1,total=1);page.locator('[data-pair="key-pair-01"]').focus()
    scene.decide('u')
    page.wait_for_selector('#pair-list .empty-state')
    assert page.evaluate('document.activeElement.matches("#pair-list .empty-state")'),focused()


@review_key_flow()
def last_page_emptied_by_decisions(scene):
    """Decisions empty the last page of a filtered list: the last page that still exists is shown, at its last row."""
    page,shown=scene.page,scene.shown
    with scene.pairs_loaded(filter='review'):page.locator('[data-filter="review"]').click()
    shown(1,1)
    with scene.pairs_loaded(filter='review',offset='40'):page.locator('#next').click()
    shown(41,41);scene.reveal()
    for number in range(41,45):
        scene.decide('s');shown(41,number+1,total=85-number)
    scene.decide('s')
    shown(40,40,total=40)
    assert scene.asked()==['key-pair-%d skip'%number for number in range(41,46)],scene.posted
    assert page.locator('#page-range').inner_text().startswith('1–40 of 40 pairs'),page.locator('#page-range').inner_text()
    assert page.locator('#pair-list .pair-row').count()==40
    assert page.locator('#prev').is_disabled() and page.locator('#next').is_disabled()
    # The list continues from there in both directions.
    scene.ignored('j',40,40,total=40)
    page.keyboard.press('k');shown(39,39,total=40)


@review_key_flow()
def decision_while_the_list_reloads(scene):
    """Changing Review as leaves the old comparison drawn until the list answers: its keys and buttons decide nothing."""
    page=scene.page
    scene.reveal()
    scene.hold('/api/pairs');page.select_option('#review-mode','groups');page.locator('#review-mode').blur();scene.parked(1)
    assert scene.title()=='Synthetic candidate 01' and scene.on_screen('#stage-pair')
    scene.keys('msug');page.locator('#stage-pair').click();page.locator('#skip-pair').click()
    scene.quiet()
    assert page.locator('#toast').get_attribute('data-severity')!='error',page.locator('#toast').inner_text()
    assert scene.posted==[] and scene.group_stages==[],(scene.posted,scene.group_stages)
    scene.release();scene.shown(1,1,kind='group')


@review_key_flow(count=125)
def move_while_a_page_loads(scene):
    """J and K count from the rows on screen, also while a page asked for with the mouse is still loading."""
    page,shown=scene.page,scene.shown
    page.locator('[data-pair="key-pair-40"]').click();shown(40,40)
    scene.hold('/api/pairs');page.locator('#next').click();scene.parked(1)
    page.keyboard.press('j')
    scene.release();shown(41,41);scene.quiet()
    assert page.locator('#page-range').inner_text().startswith('41–80 of 125 pairs'),page.locator('#page-range').inner_text()
    # Backwards from the third page: the last row of the second page, not of the first.
    with scene.pairs_loaded(offset='80'):page.locator('#next').click()
    shown(81,81)
    scene.hold('/api/pairs');page.locator('#prev').click();scene.parked(1)
    page.keyboard.press('k')
    scene.release();shown(80,80);scene.quiet()
    assert page.locator('#page-range').inner_text().startswith('41–80 of 125 pairs'),page.locator('#page-range').inner_text()


@review_key_flow()
def window_stays_in_place(scene):
    """With the review workspace in view, decisions and moves leave the window where it is.

    A decision replaces the evidence criteria and the workload above the workspace. While #view-review was a size
    container, WebKit could lay the page out once without that content and pull the window up to the end of the
    shorter page (from 1,320 to 863 px), so the next decision key found its button out of view.
    """
    page,shown=scene.page,scene.shown
    with scene.pairs_loaded(offset='40'):page.locator('#next').click()
    shown(41,41);scene.settle();scene.reveal()
    where=page.evaluate(scene.placed)
    for _ in range(20):
        scene.decide('s');scene.decide('u')
    assert scene.asked()==['key-pair-41 skip','key-pair-41 undo']*20,scene.posted
    for key,position in (('j',42),('j',43),('k',42),('k',41)):
        page.keyboard.press(key);shown(position,position);scene.settle()
        assert abs(page.evaluate(scene.placed)-where)<=1,(key,position,where,page.evaluate('scrollY'))


@review_key_flow(startup=True)
def window_kept_when_startup_ends(scene):
    """The review is chosen and used while the Workbench starts. When start-up ends, it shows the view of the
    address again, which is the review, so that the view reads what start-up loaded. The window and the focus
    stay where the person moved them."""
    page,shown,focused=scene.page,scene.shown,scene.focused
    assert page.evaluate('window.workbenchStartupEnded') is None,'Start-up ended before the review was used'
    page.locator('[data-pair="key-pair-01"]').focus()
    # J brings the review workspace into view, below the evidence criteria and the workload.
    page.keyboard.press('j');shown(2,2);scene.settle()
    where=page.evaluate('['+scene.placed+',scrollY]')
    assert where[1]>0 and scene.on_screen('#stage-pair') and focused()=='key-pair-02',(where,focused())
    assert page.evaluate('window.workbenchStartupEnded') is None,'Start-up ended before the review was used'
    scene.release();page.wait_for_function('window.workbenchStartupEnded===true')
    page.evaluate('new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done)))')
    def kept(moment):
        now=page.evaluate('['+scene.placed+',scrollY]')
        assert abs(now[0]-where[0])<=1 and scene.on_screen('#stage-pair'),\
            'The window moved %s: the review workspace was at %s px with the window at %s px, now at %s px with the window at %s px'%(
                moment,round(where[0]),round(where[1]),round(now[0]),round(now[1]))
        assert focused()=='key-pair-02',(moment,focused())
    kept('when start-up ended');scene.quiet();kept('after start-up')
    shown(2,2);scene.decide('m')
    assert scene.asked()==['key-pair-02 merge'],scene.posted


REVIEW_KEY_FLOWS=(decision_behind_a_move,second_decision_before_the_first_has_answered,focus_after_keys,last_page_emptied_by_decisions,
                  decision_while_the_list_reloads,move_while_a_page_loads,window_stays_in_place,window_kept_when_startup_ends)


def check_review_key_timing(browser,base,status):
    """Keys and clicks that arrive while the review is still loading, each flow on a review of its own."""
    for flow in REVIEW_KEY_FLOWS:flow(browser,base,status)
    return {flow.__name__:True for flow in REVIEW_KEY_FLOWS}


def check_duplicate_review_ui(browser,base,output):
    """Exercise the real UI handlers; intercept every synthetic decision before HTTP."""
    with urllib.request.urlopen(base+'/api/status') as response:status=json.load(response)
    session,pair=review_fixture();decisions=[];group_previews=[];group_stages=[];evidence_queries=[];errors=[];unexpected_mutations=[]
    # A half-beat grid offset like the one in #263. The note shows its size without a sign.
    pair.update(grid_differs=True,grid_relation={'kind':'offset','ms':-231,'percent':-50})
    pair['evidence'].update(grid_differs=True,grid_offset=True)
    third={**deepcopy(pair['tracks'][0]),'track_id':'synthetic-c','title':'Synthetic third sibling'}
    alternate={**deepcopy(pair),'id':'synthetic-alternate','title':'Synthetic alternate comparison',
               'tracks':[deepcopy(pair['tracks'][1]),third],'keeper':'synthetic-c'}
    group_scope={'id':'synthetic-group','include_alternate':True,'representative':pair['id']}
    hold_pair=False;pending_pairs=[]
    context=browser.new_context(locale='en-US',viewport={'width':1440,'height':1000})
    context.add_init_script("localStorage.setItem('library-workbench.language.v1','en');localStorage.setItem('library-workbench.sidebar-size.v1','standard')")
    def synthetic_api(route):
        request=route.request;url=urlsplit(request.url);path=url.path
        if path=='/api/journeys':
            route.fulfill(json={'sources':[], 'selected':'workspace', 'context':{'source':'workspace','tracks':2}, 'plans':[], 'steps':[]});return
        if path=='/api/status':route.fulfill(json={**status,'session':deepcopy(session),'example_available':False});return
        if path=='/api/pairs':
            query=parse_qs(url.query);evidence_queries.append(query.get('evidence',[''])[0])
            if query.get('view')==['groups']:
                pair_ids=[pair['id'],alternate['id']] if group_scope['include_alternate'] else [pair['id']]
                track_ids=['synthetic-a','synthetic-b','synthetic-c'] if len(pair_ids)>1 else ['synthetic-a','synthetic-b']
                group={'id':group_scope['id'],'representative':group_scope['representative'],'title':pair['title'],'artist':pair['artist'],
                       'category':'review','track_ids':track_ids,'pair_ids':pair_ids,'track_count':len(track_ids),'pair_count':len(pair_ids)}
                route.fulfill(json={'rows':[group],'total':1,'groups':1,'tracks':len(track_ids),'pair_count':len(pair_ids),
                                    'review_groups':1,'potential_reduction':len(track_ids)-1,'facets':{}});return
            row={key:pair[key] for key in ('id','title','artist','cue_equal')}
            row.update(category='review',cue_a={'total':2},cue_b={'total':2},decision=pair.get('decision'))
            route.fulfill(json={'rows':[row],'total':1,'groups':1,'tracks':2,'pair_count':1,'review_groups':1,'potential_reduction':1,
                                'facets':{'files_found_both':1,'manual_present':1,'rating_conflict':1,
                                          'isrc_agrees':1,'duration_differs':1}});return
        if path=='/api/pair/synthetic-pair':
            if hold_pair:pending_pairs.append(route);return
            route.fulfill(json=deepcopy(pair));return
        if path=='/api/pair/synthetic-alternate':route.fulfill(json=deepcopy(alternate));return
        if path=='/api/group/details':
            ids=parse_qs(url.query)['ids'][0].split(',')
            tracks=[deepcopy(track) for track in [*pair['tracks'],third] if track['track_id'] in ids]
            route.fulfill(json={'keeper':'synthetic-a','tracks':tracks});return
        if path=='/api/group/preview':
            body=request.post_data_json;group_previews.append(body)
            rows=[{'track_id':i,'status':'keeper' if i==body['keeper'] else 'excluded' if i in body.get('excluded',[]) else 'ready','reason':''} for i in body['track_ids']]
            counts={name:sum(r['status']==name for r in rows) for name in ('ready','held','excluded','already_staged')}
            route.fulfill(json={'keeper':body['keeper'],'rows':rows,'counts':counts,'held':{}});return
        if path=='/api/group/stage':
            body=request.post_data_json;group_stages.append(body)
            route.fulfill(json={'session':deepcopy(session),'count':len(body['track_ids'])-1-len(body.get('excluded',[])),'held':{}});return
        if path=='/api/statistics':route.fulfill(json=synthetic_statistics(2));return
        if path=='/api/decision':
            assert request.method=='POST'
            decision=request.post_data_json;decisions.append(decision)
            pair['decision']=decision;session['staged']=1
            route.fulfill(json={'session':deepcopy(session)});return
        if path=='/api/playback/availability':
            assert request.method=='POST'
            route.fulfill(json={'tracks':{tid:False for tid in request.post_data_json['track_ids']}});return
        # A regression must never send a synthetic decision to the real application.
        if request.method!='GET':unexpected_mutations.append(path);route.abort();return
        route.continue_()
    context.route('**/api/**',synthetic_api)
    page=context.new_page();page.on('pageerror',lambda error:errors.append(str(error)));watch=RequestWatch(page)
    try:
        # Cover delayed and immediate responses. The existing comparison is
        # already visible before the click; its presence is not a readiness signal.
        for attempt in range(3):
            # Opening the page again replaces the loaded one, as a reload does.
            if attempt:watch.between_polls()
            page.goto(base,wait_until='networkidle');wait_started(page)
            page.wait_for_selector('#detail-panel [data-keeper="synthetic-a"]',state='attached')
            page.locator('.nav[data-view="review"]').click()
            page.wait_for_selector('#detail-panel .sibling.chosen')
            previous_detail=page.locator('#detail-panel .detail-head').element_handle()
            hold_pair=attempt==0
            with page.expect_request(lambda request:urlsplit(request.url).path=='/api/pair/synthetic-pair'):
                page.locator('[data-pair="synthetic-pair"]').click()
            if hold_pair:
                assert previous_detail.evaluate('(element)=>element.isConnected')
                assert page.locator('#detail-panel .review-action-dock #stage-pair').is_visible()
                assert len(pending_pairs)==1
                pending_pairs.pop().fulfill(json=deepcopy(pair));hold_pair=False
            page.wait_for_function('(element)=>!element.isConnected',arg=previous_detail)
            page.wait_for_selector('#detail-panel .review-action-dock #stage-pair')
            assert page.locator('#stage-pair').evaluate('(e)=>{const r=e.getBoundingClientRect();return r.top>=0 && r.bottom<=innerHeight}'), 'Merge action is outside the review viewport'
            assert page.locator('#toast').is_hidden() or not page.locator('#toast').inner_text(),page.locator('#toast').inner_text()
            assert page.locator('#detail-panel img').count()==0
            assert page.evaluate('window.duplicateMetadataExecuted') is None
            assert page.locator('[data-keeper="synthetic-b"] .title').inner_text()==pair['tracks'][1]['title']
            assert_readable_review_controls(page,output,attempt)
        evidence=page.locator('#evidence-filters label').filter(has=page.locator('[data-evidence="files_found_both"]'))
        with page.expect_response(lambda response:urlsplit(response.url).path=='/api/pairs'):
            evidence.locator('span').click()
        assert page.locator('[data-evidence="files_found_both"]').is_checked()
        assert any('files_found_both' in query.split(',') for query in evidence_queries)
        duration=page.locator('[data-evidence="duration_differs"]')
        with page.expect_response(lambda response:urlsplit(response.url).path=='/api/pairs'):
            duration.press('Space')
        page.wait_for_function('document.querySelector(\'[data-evidence="duration_differs"]\')===document.activeElement')
        assert duration.is_checked()
        assert any({'files_found_both','duration_differs'}<=set(query.split(',')) for query in evidence_queries)
        assert 'Recorded durations differ by more than 2 seconds' in page.locator('.conflict-note').inner_text()
        note=page.locator('.conflict-note').inner_text()
        assert "One grid sits 231 ms from the other, 50% of a beat. The selected keeper's grid will be used." in note,note
        # #255: when the retired copy's grid comes with its cues, the note says so and nothing else about the grid.
        page.evaluate("()=>{selected.grid_choice={[chosen]:{track:'synthetic-b',reason:'identical_files'}};renderDetail();}")
        note=page.locator('.conflict-note').inner_text()
        assert "the copy to be retired brings its beat grid with its cues" in note,note
        for other in ("The selected keeper's grid will be used.","The kept copy's beat grid stays"):
            assert other not in note,note
        page.evaluate("()=>{delete selected.grid_choice;renderDetail();}")
        offset_filter=page.locator('#evidence-filters label').filter(has=page.locator('[data-evidence="grid_offset"]'))
        assert 'Saved beat grids are offset by a constant time' in offset_filter.inner_text()
        assert 'USABC2400123' in page.locator('.sibling dl').first.inner_text()
        key_badges=page.locator('.sibling-top .musical-key-badge')
        assert key_badges.all_text_contents()==['Am','Am']
        assert key_badges.evaluate_all("badges=>badges.every(badge=>badge.dataset.keyWheel==='8')")

        candidates=page.locator('#view-review .list-panel').bounding_box()
        detail=page.locator('#detail-panel').bounding_box()
        assert detail['width']>=candidates['width']*1.8,(candidates,detail)
        assert detail['x']<page.viewport_size['width']*.55,(candidates,detail)
        first=page.locator('[data-keeper="synthetic-a"]').bounding_box()
        second=page.locator('[data-keeper="synthetic-b"]').bounding_box()
        assert second['x']>=first['x']+first['width'] and abs(second['y']-first['y'])<2
        assert page.locator('.sibling dl').evaluate_all('els=>els.every(el=>parseFloat(getComputedStyle(el).fontSize)>=12)')
        assert page.locator('.sibling .path').evaluate_all('els=>els.every(el=>el.scrollWidth<=el.clientWidth+1 && parseFloat(getComputedStyle(el).fontSize)>=12)')
        page.locator('[data-keeper="synthetic-b"]').click()
        assert page.locator('[data-keeper="synthetic-b"]').evaluate('el=>el.classList.contains("chosen")')
        page.locator('[data-keeper="synthetic-a"]').focus();page.keyboard.press('Space')
        assert page.locator('[data-keeper="synthetic-a"]').evaluate('el=>el.classList.contains("chosen")')
        page.locator('[data-keeper="synthetic-b"]').focus();page.keyboard.press('Enter')
        assert page.locator('[data-keeper="synthetic-b"]').evaluate('el=>el.classList.contains("chosen")')
        page.locator('#accept-auto').check();page.locator('#accept-rating').check()
        for theme in ('light','dark'):
            page.select_option('#theme',theme)
            page.locator('.sibling-cards').scroll_into_view_if_needed()
            page.screenshot(path=str(output/('duplicate-review-'+theme+'.png')))
        with page.expect_response(lambda response:urlsplit(response.url).path=='/api/decision'):
            page.locator('#stage-pair').click()
        page.wait_for_selector('#undo-pair')
        assert page.locator('#accept-auto').is_checked()
        assert page.locator('#accept-rating').is_checked()
        page.wait_for_function('document.querySelector("#toast").textContent==="Decision saved to this workspace"')
        assert decisions==[{'pair':'synthetic-pair','action':'merge','keeper':'synthetic-b','prefer_auto':True,'prefer_rating':True}],decisions
        assert page.locator('[data-keeper="synthetic-b"]').evaluate('el=>el.classList.contains("chosen")')

        page.set_viewport_size({'width':390,'height':844})
        page.select_option('#language','de');page.wait_for_function('document.documentElement.lang==="de" && document.documentElement.dataset.languageBusy!=="true"')
        page.locator('[data-pair="synthetic-pair"]').click()
        page.wait_for_selector('.review-drawer[open] #detail-panel')
        page.locator('.review-drawer[open]').evaluate('(e)=>Promise.all(e.getAnimations().map(a=>a.finished))')
        assert 'Hinzugefügt' in page.locator('.sibling dl').first.inner_text()
        assert page.locator('.review-drawer[open] .review-drawer-position').inner_text()=='Kandidat 1 von 1'
        assert page.locator('[data-keeper="synthetic-b"]').evaluate('el=>el.classList.contains("chosen")')
        assert page.locator('#accept-auto').is_checked() and page.locator('#accept-rating').is_checked()
        assert page.evaluate('document.documentElement.scrollWidth<=innerWidth+1')
        detail=page.locator('#detail-panel').bounding_box()
        assert detail['x']>=0 and detail['y']>=0 and detail['height']<=844,detail
        first=page.locator('[data-keeper="synthetic-a"]').bounding_box();second=page.locator('[data-keeper="synthetic-b"]').bounding_box()
        assert second['y']>=first['y']+first['height'] and abs(second['x']-first['x'])<2,(first,second)
        assert first['width']>=detail['width']*.8
        page.locator('.sibling-cards').scroll_into_view_if_needed()
        stage_layout=page.locator('#stage-pair').evaluate('''stage=>({
            stage:stage.getBoundingClientRect().toJSON(),
            dock:stage.closest('.review-action-dock').getBoundingClientRect().toJSON(),
            inspector:stage.closest('.review-inspector').getBoundingClientRect().toJSON(),
            drawer:stage.closest('.review-drawer').getBoundingClientRect().toJSON(),
            viewport:innerHeight
        })''')
        assert abs(stage_layout['inspector']['width']-stage_layout['drawer']['width'])<=1,stage_layout
        assert 0<=stage_layout['stage']['top']<=stage_layout['stage']['bottom']<=stage_layout['viewport'],stage_layout
        page.screenshot(path=str(output/'duplicate-review-narrow.png'))
        page.keyboard.press('Escape');page.wait_for_selector('.review-drawer[open]',state='hidden')
        assert page.locator('[data-pair="synthetic-pair"]').evaluate('(e)=>e===document.activeElement')
        page.keyboard.press('Enter');page.wait_for_selector('.review-drawer[open]')

        # A language refresh must keep the inspected comparison and group keeper
        # together, rather than merely restoring a select's displayed value.
        page.set_viewport_size({'width':1440,'height':1000})
        page.wait_for_selector('.review-drawer[open]',state='hidden')
        page.select_option('#review-mode','groups')
        page.wait_for_selector('#group-comparison option[value="synthetic-alternate"]',state='attached')
        page.wait_for_selector('[data-group-status="synthetic-b"][data-status="ready"]')
        assert page.locator('.group-member').count()==3
        page.locator('[data-group-donor="synthetic-b"]').uncheck()
        page.wait_for_selector('[data-group-status="synthetic-b"][data-status="excluded"]')
        page.locator('#group-auto').check();page.locator('#group-rating').check()
        page.select_option('#group-keeper','synthetic-c')
        page.select_option('#group-comparison','synthetic-alternate')
        page.wait_for_selector('[data-keeper="synthetic-c"]')
        page.locator('[data-keeper="synthetic-b"]').click()
        page.locator('#accept-auto').check();page.locator('#accept-rating').check()
        page.select_option('#language','fr')
        page.wait_for_function('document.documentElement.lang==="fr" && document.documentElement.dataset.languageBusy!=="true"')
        assert page.locator('#group-comparison').input_value()=='synthetic-alternate'
        assert page.locator('#detail-panel .detail-head h3').inner_text()==alternate['title']
        assert page.locator('[data-keeper="synthetic-c"]').count()==1 and page.locator('[data-keeper="synthetic-a"]').count()==0
        assert page.locator('#group-keeper').input_value()=='synthetic-c'
        assert not page.locator('[data-group-donor="synthetic-b"]').is_checked()
        assert page.locator('#group-auto').is_checked() and page.locator('#group-rating').is_checked()
        assert page.locator('[data-keeper="synthetic-b"]').evaluate('el=>el.classList.contains("chosen")')
        assert page.locator('#accept-auto').is_checked() and page.locator('#accept-rating').is_checked()

        # Refreshed data can remove that comparison and its keeper. The new valid
        # defaults must survive language-field restoration instead of becoming blank.
        group_scope['include_alternate']=False
        page.select_option('#language','it')
        page.wait_for_function('document.documentElement.lang==="it" && document.documentElement.dataset.languageBusy!=="true"')
        assert page.locator('#group-comparison option[value="synthetic-alternate"]').count()==0
        assert page.locator('#group-comparison').input_value()==pair['id']
        assert page.locator('#detail-panel .detail-head h3').inner_text()==pair['title']
        assert page.locator('#group-keeper').input_value()=='synthetic-a'
        assert page.locator('[data-keeper="synthetic-c"]').count()==0

        # A different filtered group starts from its representative even when
        # the previous comparison happens to be present among its pair IDs.
        group_scope.update(id='synthetic-other-group',include_alternate=True,representative=alternate['id'])
        page.select_option('#feature-filter','mixed')
        page.wait_for_function('document.querySelector("#group-comparison")?.value==="synthetic-alternate" && document.querySelector("#detail-panel .detail-head h3")?.textContent==="Synthetic alternate comparison"')
        page.wait_for_selector('[data-group-status="synthetic-c"][data-status="ready"]')
        page.locator('.group-toolbar').scroll_into_view_if_needed()
        page.screenshot(path=str(output/'duplicate-group-members.png'))
        page.locator('#stage-group').click()
        page.wait_for_function('document.querySelector("#toast")?.textContent.includes("2")')
        assert len(group_stages)==1 and group_stages[0]['keeper']=='synthetic-a',group_stages
        assert len(group_stages[0]['track_ids'])==3 and group_stages[0]['excluded']==[],group_stages
        assert group_previews and any('synthetic-b' in body['excluded'] for body in group_previews)
        assert len(decisions)==1,decisions
        assert not errors,errors
        assert not unexpected_mutations,unexpected_mutations
        assert page.locator('#toast').is_hidden() or '2' in page.locator('#toast').inner_text(),page.locator('#toast').inner_text()
        return {'xml_only_merge_notice':check_xml_only_merge_notice(browser,base,status,output),'readable_native_controls':True,'fresh_comparison_waited':True,'delayed_comparison_response':True,'repeated_initial_navigation':3,'comparison_width_prioritized':True,'mouse_and_keyboard_keeper':True,
                'decision_payload_preserved':True,'escaped_unicode_metadata':True,'responsive_german_layout':True,'persistent_merge_actions':True,'mobile_review_drawer_and_focus_return':True,
                'group_comparison_refresh_preserved':True,'all_group_members_visible':True,'donor_exclusion_and_policy_preserved':True,'multi_donor_stage_payload':True,'removed_comparison_fallback':True,'different_group_uses_representative':True,
                'empty_review_one_column_when_narrow':check_empty_review_columns(browser,base,status),
                'keyboard_review':check_review_keys(browser,base,output,status),
                'keyboard_review_timing':check_review_key_timing(browser,base,status),
                'transport':'synthetic browser responses; no source files or real decisions'}
    finally:
        context.close()

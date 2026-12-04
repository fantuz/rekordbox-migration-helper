"""CI-only review layout and selection checks, using synthetic browser responses."""
from copy import deepcopy
import json
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
import urllib.request
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError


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
    found={'count':2,'keepers':2,'titles':titles};reads=[];undone=[];errors=[];unexpected_mutations=[]
    context=browser.new_context(locale='en-US',viewport={'width':1440,'height':1000})
    context.add_init_script("localStorage.setItem('library-workbench.language.v1','en');localStorage.setItem('library-workbench.sidebar-size.v1','standard')")
    def synthetic_api(route):
        request=route.request;path=urlsplit(request.url).path
        if path=='/api/journeys':
            route.fulfill(json={'sources':[], 'selected':'workspace', 'context':{'source':'workspace','tracks':2}, 'plans':[], 'steps':[]});return
        if path=='/api/status':route.fulfill(json={**status,'session':deepcopy(session),'example_available':False});return
        if path=='/api/pairs':
            row={key:pair[key] for key in ('id','title','artist','cue_equal')}
            row.update(category='review',cue_a={'total':2},cue_b={'total':2},decision=pair.get('decision'))
            route.fulfill(json={'rows':[row],'total':1,'groups':1,'tracks':2,'pair_count':1,'review_groups':1,'potential_reduction':1,'facets':{}});return
        if path=='/api/pair/synthetic-pair':route.fulfill(json=deepcopy(pair));return
        if path=='/api/statistics':
            from chart_views import collection_charts
            additions={'years':[{'year':2026,'tracks':2}],'unknown':0}
            route.fulfill(json={'counters':{'total':2,'rated':2,'analysed':2},'histogram':[],'addition_dates':additions,
                                'charts':collection_charts([{'duration':360}]*2,[{'label':'5–10 min','count':2}],additions)});return
        if path=='/api/playback/availability':
            route.fulfill(json={'tracks':{tid:False for tid in request.post_data_json['track_ids']}});return
        if path=='/api/merges/xml-only-cues':
            assert request.method=='GET'
            reads.append(found['count']);route.fulfill(json=deepcopy(found));return
        if path=='/api/merges/undo':
            assert request.method=='POST'
            undone.append(request.post_data_json);count=found['count']
            session['staged']-=count;found.update(count=0,keepers=0,titles=[]);pair.pop('decision')
            route.fulfill(json={'session':deepcopy(session),'count':count,'not_staged':0});return
        # A regression must never send a synthetic decision to the real application.
        if request.method!='GET':unexpected_mutations.append(path);route.abort();return
        route.continue_()
    context.route('**/api/**',synthetic_api)
    page=context.new_page();page.on('pageerror',lambda error:errors.append(str(error)))
    try:
        page.goto(base,wait_until='networkidle')
        page.wait_for_selector('#detail-panel #undo-pair',state='attached')
        notice=page.locator('#xml-only-merges')
        # The count is read when the page is opened, not with every workspace refresh.
        assert notice.is_hidden() and not reads,reads
        page.locator('.nav[data-view="exports"]').click();notice.wait_for(state='visible')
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
        # Native export is unavailable for an older library, so nothing would be refused and nothing is asked.
        session['metadata']['version']='6.7.7';found.update(count=2,keepers=2,titles=titles);before=len(reads)
        page.reload(wait_until='networkidle');page.wait_for_selector('#detail-panel #stage-pair',state='attached')
        page.locator('.nav[data-view="exports"]').click();page.wait_for_selector('#native-version-note',state='visible')
        assert len(reads)==before and notice.is_hidden(),reads
        assert len(undone)==1 and not unexpected_mutations,(undone,unexpected_mutations)
        assert not errors,errors
        return {'count_and_keeper_titles':True,'escaped_titles':True,'beside_paired_export':True,'translated_count':True,
                'one_undo_request':True,'counters_refreshed':True,'hidden_at_zero':True,'not_asked_without_native_export':True,
                'transport':'synthetic browser responses; no source files or real decisions'}
    finally:
        context.close()


def check_duplicate_review_ui(browser,base,output):
    """Exercise the real UI handlers; intercept every synthetic decision before HTTP."""
    with urllib.request.urlopen(base+'/api/status') as response:status=json.load(response)
    session,pair=review_fixture();decisions=[];group_previews=[];group_stages=[];evidence_queries=[];errors=[];unexpected_mutations=[]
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
        if path=='/api/statistics':
            from chart_views import collection_charts
            additions={'years':[{'year':2026,'tracks':2}],'unknown':0}
            histogram=[{'label':'5–10 min','count':2}]
            route.fulfill(json={'counters':{'total':2,'rated':2,'analysed':2},'histogram':[],
                                'addition_dates':additions,
                                'charts':collection_charts([{'duration':360}]*2,histogram,additions)});return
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
    page=context.new_page();page.on('pageerror',lambda error:errors.append(str(error)))
    try:
        # Cover delayed and immediate responses. The existing comparison is
        # already visible before the click; its presence is not a readiness signal.
        for attempt in range(3):
            page.goto(base,wait_until='networkidle')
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
                'transport':'synthetic browser responses; no source files or real decisions'}
    finally:
        context.close()

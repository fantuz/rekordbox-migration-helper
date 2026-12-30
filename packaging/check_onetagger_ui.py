"""Exercise the OneTagger handoff/review using invented tags and silent WAV."""
from ui_navigation import select_collection
from ui_requests import RequestWatch
import json
from pathlib import Path
import struct
from urllib.parse import quote,unquote
from uuid import uuid4
import wave

from audio_paths import validate
from onetagger_bridge import read_tags
from onetagger_results import FIELDS
from workbench_store import now

CAPTURED_TITLE='<img src=x onerror="window.bridgeInjected=true"> & DJ'
TAGGED_TITLE='<svg onload="window.bridgeInjected=true">Retagged</svg>'


def add_tags(path):
    fields=[]
    for key,value in ((b'INAM',TAGGED_TITLE.encode()+b'\0'),(b'IGNR',b'Techno\0')):
        fields.append(key+struct.pack('<I',len(value))+value+(b'\0' if len(value)%2 else b''))
    info=b'INFO'+b''.join(fields);chunk=b'LIST'+struct.pack('<I',len(info))+info
    original=path.read_bytes();path.write_bytes(original[:4]+struct.pack('<I',len(original)-8+len(chunk))+original[8:]+chunk)


def check_cli_controls(page,base,snapshot,identity):
    from playwright.sync_api import expect

    choices=page.request.get(base+'/api/onetagger?snapshot='+snapshot).json()
    choices['cli']={'available':True,'providers':[{'id':'musicbrainz','label':'MusicBrainz'},
                                               {'id':'itunes','label':'iTunes'}],
                    'max_tracks':100,'max_bytes':16*1024**3,'can_browse':False}
    selection='/api/onetagger/'+identity
    review=page.request.get(base+selection+'/review').json()
    review['scan']['mode']='cli'
    generation=review['scan']['generation']
    copy=selection+'/copy/'+generation+'/0'
    review['scan']['rows'][0]['download']=copy
    job='e'*32
    enrich_requests=[];write_requests=[]
    cli_picker_requests=[];cli_save_requests=[]
    chosen_paths=(r'C:\Users\Example DJ\OneTagger\OneTagger-windows-cli.exe',
                  '/home/example-dj/OneTagger/onetagger-cli')
    picker_responses=iter((None,*chosen_paths))

    def browse_cli(route):
        cli_picker_requests.append((route.request.method,route.request.post_data_json))
        route.fulfill(json={'path':next(picker_responses)})

    def save_cli(route):
        body=route.request.post_data_json
        cli_save_requests.append(body)
        choices['cli']['path']=body['path']
        route.fulfill(json=choices['cli'])

    def start(route):
        enrich_requests.append(route.request.post_data_json)
        route.fulfill(json={'id':identity,'job':job})

    def write(route):
        write_requests.append(route.request.post_data_json)
        row=review['scan']['rows'][0];row['written_to_source']=True
        review['writeback']={'status':'complete','written':1,'failed':0,'rows':[
            {'track_id':row['track_id'],'title':row['title'],'status':'written'}]}
        route.fulfill(json={'id':identity,'job':job})

    routes={'**/api/onetagger?*':lambda route:route.fulfill(json=choices),
            '**/api/onetagger/cli/browse':browse_cli,
            '**/api/onetagger/cli':save_cli,
            '**'+selection+'/enrich':start,
            '**'+selection+'/write':write,
            '**/api/tasks/'+job:lambda route:route.fulfill(json={'status':'complete','result':{'id':identity}}),
            '**'+selection+'/review':lambda route:route.fulfill(json=review)}
    for pattern,handler in routes.items():page.route(pattern,handler)
    try:
        page.evaluate('()=>OneTaggerBridge.load()')
        expect(page.locator('#onetagger-cli-controls')).to_be_visible()
        run=page.locator('#onetagger-run');consent=page.locator('#onetagger-consent')
        browse=page.locator('#onetagger-cli-browse');path=page.locator('#onetagger-cli-path')
        save=page.locator('#onetagger-cli-save')
        expect(browse).to_be_hidden()
        expect(path).to_be_enabled()
        choices['cli']['can_browse']=True
        page.evaluate('()=>OneTaggerBridge.load()')
        expect(browse).to_be_visible()
        expect(browse).to_have_accessible_name('Browse executable')
        expect(save).to_be_disabled()
        expect(run).to_be_disabled()
        consent.check();expect(run).to_be_enabled()
        draft=r'C:\Users\Example DJ\Unfinished.exe'
        path.fill(draft)

        # Cancellation keeps the typed path, consent, and keyboard position.
        browse.focus()
        with page.expect_response('**/api/onetagger/cli/browse'):
            browse.press('Enter')
        expect(browse).to_be_focused()
        expect(path).to_have_value(draft)
        expect(consent).to_be_checked()
        assert cli_save_requests==[]

        for chosen_path in chosen_paths:
            with page.expect_response('**/api/onetagger/cli/browse'):
                browse.press('Enter')
            expect(path).to_have_value(chosen_path)
            expect(path).to_be_focused()
            expect(save).to_be_enabled()
            expect(consent).to_be_checked()
        assert cli_picker_requests==[('POST',{})]*3
        assert cli_save_requests==[]
        with page.expect_response('**/api/onetagger/cli'):
            save.click()
        expect(path).to_have_value(chosen_paths[-1])
        expect(save).to_be_disabled()
        expect(consent).not_to_be_checked()
        assert cli_save_requests==[{'path':chosen_paths[-1]}]
        consent.check();expect(run).to_be_enabled()
        page.select_option('#onetagger-provider','itunes')
        expect(consent).not_to_be_checked();expect(run).to_be_disabled()
        consent.check()
        run.click()
        expect(page.locator('#onetagger-report-summary h4')).to_have_text('OneTagger CLI report')
        expect(page.locator('#onetagger-review').get_by_role('link',name='Download tagged copy',exact=False)).to_have_attribute('href',copy)
        expect(consent).not_to_be_checked()
        expect(page.locator('#onetagger-stage')).to_be_disabled()
        assert enrich_requests==[{'provider':'itunes','overwrite':False,'acknowledged':True}],enrich_requests

        # A running write-back holds the write controls. One that a stopped
        # application left unfinished is shown as interrupted and lets the user act.
        choice=page.locator('[data-onetagger-write-track="bridge-one"]')
        for status,enabled in (('running',False),('interrupted',True)):
            review['writeback']={'status':status,'written':0,'failed':0,'rows':[
                {'track_id':'bridge-one','title':'Interrupted title','status':'interrupted','backup':'audio-1.wav'}]}
            with page.expect_response('**'+selection+'/review'):
                page.evaluate('()=>document.getElementById("onetagger-selections").dispatchEvent(new Event("change"))')
            expect(choice).to_be_enabled() if enabled else expect(choice).to_be_disabled()
        result=page.locator('#onetagger-write-result')
        expect(result).to_contain_text('Workbench stopped before this file write finished.')
        expect(result.locator('td').last).to_have_text('interrupted')
        review.pop('writeback')

        confirm=page.locator('#onetagger-write-confirm');apply=page.locator('#onetagger-write-back')
        expect(confirm).to_be_disabled();expect(apply).to_be_disabled()
        page.locator('[data-onetagger-write-track="bridge-one"]').check()
        expect(apply).to_be_disabled();confirm.check();expect(apply).to_be_enabled()
        apply.click()
        expect(page.locator('#onetagger-write-result')).to_contain_text('Originals replaced 1')
        expect(page.locator('[data-onetagger-write-track="bridge-one"]')).to_have_count(0)
        assert write_requests==[{'track_ids':['bridge-one'],'review_revision':review['scan']['review_revision'],
                                 'confirmed':True}],write_requests
    finally:
        for pattern,handler in routes.items():page.unroute(pattern,handler)


def check_onetagger_ui(browser,base,store,root,output):
    from playwright.sync_api import expect

    folder=root/'onetagger-synthetic';folder.mkdir();audio=folder/'100%20 Synthetic.wav'
    with wave.open(str(audio),'wb') as stream:
        stream.setnchannels(1);stream.setsampwidth(2);stream.setframerate(8000);stream.writeframes(b'\0\0'*800)
    scope='synthetic:onetagger'
    source={'scope_key':scope,'tracks':[{'id':'bridge-one','title':CAPTURED_TITLE,'artist':'A < B & "Producer"','genre':'House','rating':5,
            'current_path':'D:/Music/'+audio.name,'xml_location':'file://localhost/D:/Music/100%2520%20Synthetic.wav'}]}
    sid=store.save_snapshot(source,'OneTagger synthetic selection')['id'];before=store.snapshot(sid)
    store.set_setting('audio_paths:'+scope,validate([{'recorded_root':'D:/Music','local_root':str(folder)}],[root]))
    original_collection=store.setting('collection_context','')
    captures={}
    for name in ('matched','unprepared'):
        identity=uuid4().hex
        capture_source='capture:'+identity
        capture_folder=store.path.parent/'analyzers'/identity
        capture_folder.mkdir(parents=True)
        metadata={'scope_key':capture_source,'tracks':[{'id':'bridge-'+name,'title':'Synthetic '+name}],
                  'playlists':[],'capabilities':{}}
        (capture_folder/'metadata.json').write_text(json.dumps(metadata),encoding='utf-8')
        (capture_folder/'report.json').write_text(
            json.dumps({'id':identity,'source':str(capture_folder),'format':'Synthetic OneTagger '+name,
                        'created':now(),'read_status':'checked'}),encoding='utf-8')
        captures[name]=capture_source
        if name=='matched':
            capture_snapshot=store.save_snapshot(metadata,'OneTagger matching capture snapshot')['id']
    context=browser.new_context(locale='en-US',viewport={'width':1500,'height':1050})
    # Reproduce the older Safari API surface before any Workbench script loads.
    context.add_init_script("Object.defineProperty(AbortSignal, 'timeout', {value: undefined, configurable: true})")
    context.add_init_script("localStorage.setItem('library-workbench.language.v1','en')")
    page=context.new_page();errors=[];page.on('pageerror',lambda e:errors.append(str(e)));watch=RequestWatch(page)

    def choose_context(source_id):
        page.wait_for_selector(f'#journey-context-source option[value="{source_id}"]',state='attached')
        select_collection(page,'#journey-context-source',source_id)
        page.wait_for_function('(source)=>Journeys.context()?.source===source',arg=source_id)

    try:
        page.goto(base,wait_until='networkidle')
        assert page.evaluate("typeof AbortSignal.timeout")=='undefined'
        choose_context('snapshot:'+sid)
        page.locator('.nav[data-view="onetagger"]').click()
        assert page.locator('[data-nav-section="enrich"] .nav').evaluate_all('(nodes)=>nodes.map(n=>n.dataset.view)')==['musicbrainz','onetagger']
        assert page.locator('#view-onetagger').is_visible() and page.locator('#view-musicbrainz').is_hidden()
        assert page.locator('#view-musicbrainz #onetagger-bridge').count()==0
        assert page.locator('.nav[data-view="onetagger"]').get_attribute('aria-current')=='page'
        expect(page.locator('.nav[data-view="onetagger"]')).to_have_accessible_name('OneTagger')
        expect(page.locator('#page-title')).to_have_text('OneTagger')
        snapshot_select=page.locator('#onetagger-snapshot')
        track=page.locator('[data-onetagger-track="bridge-one"]')
        create=page.locator('#onetagger-create')
        expect(snapshot_select).to_have_value(sid)
        expect(track).to_be_visible()
        expect(page.locator('#onetagger-selection-state')).to_have_text('Select tracks and create a OneTagger selection.')
        expect(create).to_be_disabled()
        delayed_catalog=[]
        page.route('**/api/onetagger?*',lambda route:delayed_catalog.append(route),times=1)
        page.locator('#onetagger-find').click()
        expect(page.locator('#onetagger-tracks-loading')).to_have_text('Loading')
        expect(page.locator('#onetagger-tracks-loading')).to_be_visible()
        expect(page.locator('#onetagger-tracks')).to_have_attribute('aria-busy','true')
        expect(page.locator('#onetagger-find')).to_be_disabled()
        expect(track).to_be_disabled()
        expect(page.locator('.nav[data-view="musicbrainz"]')).to_be_enabled()
        assert len(delayed_catalog)==1
        delayed_catalog[0].continue_()
        expect(page.locator('#onetagger-tracks-loading')).to_be_hidden()
        expect(page.locator('#onetagger-tracks')).to_have_attribute('aria-busy','false')
        expect(track).to_be_enabled()
        search=page.locator('#onetagger-search')
        search.fill('absent from synthetic fixture')
        page.locator('#onetagger-find').click()
        expect(page.locator('#view-onetagger').get_by_text('No tracks match these filters.',exact=True)).to_be_visible()
        expect(track).to_have_count(0)
        search.fill('')
        search.press('Enter')
        expect(track).to_be_visible()
        track.check()
        expect(create).to_be_enabled()

        choose_context(captures['matched'])
        expect(snapshot_select).to_have_value(capture_snapshot)
        matched_track=page.locator('[data-onetagger-track="bridge-matched"]')
        expect(matched_track).to_be_visible()
        expect(matched_track).not_to_be_checked()
        expect(create).to_be_disabled()
        select_collection(page,'#onetagger-snapshot',sid)
        expect(track).to_be_visible()
        page.evaluate('()=>Journeys.load()')
        page.evaluate('()=>OneTaggerBridge.load()')
        expect(snapshot_select).to_have_value(sid)
        expect(track).to_be_visible()

        choose_context(captures['unprepared'])
        expect(snapshot_select).to_have_value('')
        expect(page.locator('#onetagger-source-state')).to_be_visible()
        expect(page.locator('#onetagger-prepare')).to_have_text('Save a snapshot for insight tools')
        expect(page.locator('#onetagger-prepare')).to_be_visible()
        expect(page.locator('[data-onetagger-track]')).to_have_count(0)
        expect(create).to_be_disabled()
        choose_context('snapshot:'+sid)
        expect(snapshot_select).to_have_value(sid)
        expect(track).not_to_be_checked()
        expect(page.locator('#onetagger-prepare')).to_be_hidden()

        # The landing map and direct links reach the same independent view.
        page.locator('.nav[data-view="start"]').click()
        page.locator('#view-start [data-view="onetagger"]').click()
        page.wait_for_selector('#view-onetagger',state='visible')
        assert page.url.endswith('#onetagger')
        page.wait_for_selector('[data-onetagger-track="bridge-one"]')
        page.wait_for_selector('#onetagger-audio-paths summary')
        # Leaving and returning must preserve an unfinished bridge selection.
        page.locator('[data-onetagger-track="bridge-one"]').check()
        page.locator('.nav[data-view="musicbrainz"]').click()
        assert page.locator('#onetagger-bridge').is_hidden()
        page.locator('.nav[data-view="onetagger"]').click()
        page.wait_for_selector('[data-onetagger-track="bridge-one"]:checked')
        assert page.locator('#onetagger-snapshot').input_value()==sid
        watch.reload(wait_until='networkidle')
        page.wait_for_selector('#view-onetagger',state='visible')
        page.wait_for_selector('[data-onetagger-track="bridge-one"]')
        assert page.locator('#onetagger-snapshot').input_value()==sid
        page.screenshot(path=str(output/'onetagger-page.png'))
        assert CAPTURED_TITLE in page.locator('#onetagger-tracks').inner_text()
        assert page.locator('#onetagger-tracks img, #onetagger-tracks svg').count()==0
        page.locator('[data-onetagger-track="bridge-one"]').check();page.locator('#onetagger-create').click()
        page.wait_for_function('document.querySelector("#onetagger-selections").value.length===32')
        identity=page.locator('#onetagger-selections').input_value()
        with page.expect_download() as downloaded:page.locator('#onetagger-playlist').click()
        destination=output/'synthetic-onetagger-selection.m3u';downloaded.value.save_as(destination)
        assert destination.read_text(encoding='utf-8').splitlines()==['#EXTM3U',str(audio.resolve())]
        legacy=page.request.get(base+'/api/onetagger/'+identity+'/playlist?format=legacy-percent')
        assert legacy.ok
        assert 'legacy-percent.m3u' in legacy.headers['content-disposition']
        legacy_rows=legacy.text().splitlines()
        assert legacy_rows[0]=='#EXTM3U'
        assert unquote(legacy_rows[1])==str(audio.resolve())
        assert legacy_rows[1]!=str(audio.resolve())
        manifest=json.loads(page.request.get(base+'/api/onetagger/'+identity+'/manifest').text())
        assert manifest['tracks'][0]['recorded_references']['current_path']=='D:/Music/'+audio.name
        add_tags(audio);retagged=audio.read_bytes()
        page.locator('#onetagger-rescan').click()
        page.wait_for_selector('[data-onetagger-field="genre"]')
        assert TAGGED_TITLE in page.locator('#onetagger-review').inner_text()
        assert CAPTURED_TITLE in page.locator('#onetagger-review').inner_text()
        assert page.locator('#onetagger-review img, #onetagger-review svg').count()==0
        assert page.evaluate('window.bridgeInjected') is None
        # Import a producer-contract report and independently compare it to the
        # real WAV before exposing the same explicit, initially unchecked review.
        report=json.loads((Path(__file__).resolve().parents[1]/'docs/fixtures/onetagger-results-v1.json').read_text(encoding='utf-8'))
        report['selection']={k:manifest[k] for k in ('id','snapshot','snapshot_digest','scope_key','mapping_revision')}
        row=report['tracks'][0];row.update(track_id='bridge-one',local_path=str(audio.resolve()),final_path=str(audio.resolve()))
        actual,state,_=read_tags(audio);row['after']={f:actual.get(f) for f in FIELDS}
        row['file_state']={'size':state[2],'modified_ns':str(state[3])}
        page.locator('#onetagger-report-file').set_input_files({'name':'results.json','mimeType':'application/json','buffer':json.dumps(report).encode()})
        page.wait_for_selector('#onetagger-review details')
        assert 'OneTagger report' in page.locator('#onetagger-review').inner_text()
        assert store.overrides(scope)=={}
        assert not page.locator('[data-onetagger-field="genre"]').is_checked()
        assert page.locator('#onetagger-stage').is_disabled()
        page.locator('[data-onetagger-field="genre"]').check();page.locator('#onetagger-reviewed').check()
        page.locator('#onetagger-unlock').click();page.wait_for_function('document.querySelector("#toast").textContent.includes("Staging unlocked")')
        page.locator('#onetagger-bridge').scroll_into_view_if_needed();page.screenshot(path=str(output/'onetagger-bridge.png'))
        page.locator('#onetagger-stage').click();page.wait_for_function('document.querySelector("#toast").textContent.includes("Metadata staged locally")')
        edits=store.overrides(scope)['bridge-one'];assert set(edits)=={'genre'},edits
        assert edits['genre']['value']=='Techno';assert store.snapshot(sid)==before
        assert json.loads(edits['genre']['origin'])['report']['run_id']==report['run_id']
        assert audio.read_bytes()==retagged;assert not errors,errors
        check_cli_controls(page,base,sid,identity)

        removed=uuid4().hex
        store.set_setting('onetagger:'+removed,{**store.setting('onetagger:'+identity),'id':removed})
        try:
            page.evaluate('()=>OneTaggerBridge.load()')
            reads=[]
            path='**/api/onetagger/'+removed+'/review'
            page.route(path,lambda route:reads.append(route),times=1)
            page.select_option('#onetagger-selections',removed)
            expect(page.locator('#onetagger-review-loading')).to_be_visible()
            expect(page.locator('#onetagger-review')).to_have_attribute('aria-busy','true')
            expect(page.locator('#onetagger-selections')).to_be_disabled()
            expect(page.locator('#onetagger-rescan')).to_be_disabled()
            expect(page.locator('.nav[data-view="musicbrainz"]')).to_be_enabled()
            assert len(reads)==1
            store.set_setting('onetagger:'+removed,None)
            with page.expect_response(path) as missing:
                reads[0].continue_()
            assert missing.value.status==404,missing.value.text()
            expect(page.locator('#onetagger-review-loading')).to_be_hidden()
            expect(page.locator('#onetagger-selections')).to_have_value('')
            expect(page.locator('#onetagger-selection-state')).to_have_text('This OneTagger selection is no longer available.')
            expect(page.locator('#onetagger-stage')).to_be_disabled()
            assert page.locator('#toast[data-severity="error"]:not([hidden])').count()==0
        finally:
            with store.connection() as db:
                db.execute('DELETE FROM settings WHERE name=?',('onetagger:'+removed,))

        # Selection IDs read from the DOM stay a single URL component, even
        # if a compromised response supplies quotes, markup or separators.
        hostile='"><img src=x onerror="window.bridgeInjected=true">/../other'
        choices=page.request.get(base+'/api/onetagger?snapshot='+sid).json()
        choices['selections'].append({'id':hostile,'created':'2026-01-01T12:00:00Z','tracks':1})
        page.route('**/api/onetagger?*',lambda route:route.fulfill(json=choices))
        page.route('**/api/onetagger/*/review',lambda route:route.fulfill(json={'scan':None}))
        page.evaluate('()=>OneTaggerBridge.load()')
        with page.expect_response(lambda response:response.url.endswith('/review')):
            page.select_option('#onetagger-selections',hostile)
        for kind,suffix in (('playlist','playlist'),('manifest','manifest')):
            assert page.locator('#onetagger-'+kind).get_attribute('href')=='/api/onetagger/'+quote(hostile,safe='')+'/'+suffix
        assert page.evaluate('window.bridgeInjected') is None
        assert not errors,errors
        from check_onetagger_results_ui import check_onetagger_results_ui
        results=check_onetagger_results_ui(browser,base,store,root,output)
        from check_catalog_track_ui import check_catalog_track_ui
        catalog=check_catalog_track_ui(browser,base,store,root,output)
        return {'catalog_track_ids':catalog,'sidebar_enrich_entry':True,'standalone_view':True,'map_and_deep_link':True,'navigation_preserves_selection':True,'own_audio_folders':True,
                'collection_context_and_empty_states':True,
                'm3u_roundtrip':True,'original_references_preserved':True,'tag_rescan':True,'results_json_review':True,'results_workflow':results,
                'explicit_field_selection':True,'snapshot_unchanged':True,'no_audio_writes':True,
                'metadata_rendered_as_text':True,'selection_urls_encoded':True,'cli_consent_and_review_controls':True,
                'cli_picker_cancel_and_save':True,'scoped_read_locks':True,'removed_selection_recovered':True,
                'no_page_errors':True}
    finally:
        context.close()
        store.set_setting('collection_context',original_collection)

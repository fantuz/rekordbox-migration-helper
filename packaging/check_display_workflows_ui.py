"""Real HTTP regression flows for display, compact navigation and cloud consent."""
from copy import deepcopy
import json
import sys
from ui_navigation import select_collection, open_collection_picker
from onetagger_catalog_ids import save_catalog_ids


def fake_player_environment(root):
    """Replace only Linux OS dispatch; application APIs remain real and unmodified."""
    log=root/'synthetic-player.jsonl'
    if sys.platform!='linux':return {},log
    directory=root/'synthetic-bin';directory.mkdir()
    script=directory/'xdg-open'
    script.write_text('#!'+sys.executable+'\nimport json,sys\nwith open('+repr(str(log))+',"a",encoding="utf-8") as stream:stream.write(json.dumps(sys.argv[1:])+"\\n")\n')
    script.chmod(0o700)
    import os
    return {'PATH':str(directory)+os.pathsep+os.environ.get('PATH','')},log


def check_display_workflows_ui(browser,base,store,root,output,opener_log,original_sid):
    from playwright.sync_api import expect
    folder=root/'Dropbox (Invented team)'/'Example customer';folder.mkdir(parents=True)
    audio=folder/'Synthetic resident.mp3';audio.write_bytes(b'Invented fixture, not real audio')
    local_audio=root/'Synthetic local.mp3';local_audio.write_bytes(b'Invented local fixture')
    keys=['Am','8A','1m','C# minor','12A','','C/D']
    tracks=[]
    for i,key in enumerate(keys):
        tracks.append({'id':'display-'+str(i),'title':'Synthetic track '+str(i),'artist':'Invented artist',
                       'tonality':key,'genre':'House' if i in (0,1) else 'Techno' if i==2 else '' if i==3 else 'Unknown' if i==4 else '日本語 <tag>',
                       'year':2020 if i<2 else 2022 if i==2 else 1999 if i==3 else None,'date_added':'2021-01-01' if i%2 else None,
                       'duration':None if i==1 else 0 if i==2 else 240,'bpm':None if i==6 else 120,
                       'play_count':None if i==1 else i,'rating':0,'manual_cues':0,'auto_cues':0,
                       'current_path':str(audio) if i==0 else str(folder/'Absent.mp3') if i==1 else
                           str(root/'GoogleDrive-invented'/'My Drive'/'Absent.mp3') if i==2 else
                           str(local_audio) if i==3 else str(root/'Synthetic absent.mp3') if i==4 else None})
    sid=store.save_snapshot({'scope_key':'synthetic:display-flows','source_kind':'Synthetic UI fixture','tracks':tracks,
                             'playlists':[],'histories':[{'id':'demo','name':'Invented session','entries':[{'track_id':'display-0','position':1},{'track_id':'display-1','position':2}]}],
                             'capabilities':{'history_details':True,'history_order':True}},'Invented display workflows')['id']
    before=deepcopy(store.snapshot(sid))
    save_catalog_ids(store, before, 'display-0', 'beatport', '12457899', '5432100', 0)
    page_context=browser.new_context(locale='en-US',viewport={'width':1440,'height':1050})
    page_context.add_init_script("localStorage.setItem('library-workbench.language.v1','en');localStorage.removeItem('library-workbench.display.v1')")
    page=page_context.new_page();errors=[];requests=[];page.on('pageerror',lambda error:errors.append(str(error)))
    page.on('request',lambda request:requests.append({'url':request.url,'method':request.method,'body':request.post_data_json if request.method=='POST' and '/api/playback/' in request.url else None}))
    def navigate(view):page.locator('.nav[data-view="'+view+'"]').click()
    try:
        page.goto(base,wait_until='networkidle')
        page.wait_for_selector('#journey-context-source option[value="snapshot:'+sid+'"]',state='attached')
        assert not page.locator('#collection-context-toggle').evaluate('node=>node.open')
        assert not page.locator('#collection-snapshot-toggle').evaluate('node=>node.open')
        assert page.locator('#collection-navigation').bounding_box()['y'] < page.locator('.topbar').bounding_box()['y']
        select_collection(page,'#journey-context-source','snapshot:'+sid)
        page.wait_for_function('(id)=>Journeys.context()?.snapshot===id',arg=sid)
        expect(page.locator('#collection-context-current')).to_contain_text('Invented display workflows')
        # Native details keyboard operation, exclusive expansion and outside closing.
        expect(page.locator('#journey-context-source')).to_be_hidden()
        summary=page.locator('#collection-context-toggle>summary');summary.focus();summary.press('Enter')
        expect(page.locator('#journey-context-source')).to_be_visible()
        page.locator('#collection-snapshot-toggle>summary').click()
        expect(page.locator('#journey-context-source')).to_be_hidden()
        page.locator('.sidebar').click(position={'x':5,'y':5})
        assert not page.locator('#collection-snapshot-toggle').evaluate('node=>node.open')
        navigate('bubbles')
        page.wait_for_function('(id)=>insightState.bubble.result?.snapshot.id===id',arg=sid)
        assert page.locator('#bubble-snapshot').locator('xpath=ancestor::details[1]').get_attribute('id')=='collection-snapshot-toggle'
        select_collection(page,'#bubble-snapshot',sid)
        assert page.locator('#bubble-filter-form details').count()==0
        expected=['basis','family','genre','tone','colour','usage','search','preparation','bpm-min','bpm-max','min','max','rating-min','from','to']
        assert all(page.locator('#bubble-'+name).count()==1 for name in expected)
        panel=page.locator('#bubble-filter-panel')
        filter_toggle=panel.locator(':scope > summary')
        if not panel.evaluate('node=>node.open'):
            filter_toggle.click()
        page.fill('#bubble-search','Synthetic track');page.locator('#bubble-filter-form [type=submit]').click()
        expect(panel).not_to_have_attribute('open','')
        expect(page.locator('#bubble-filter-summary')).to_contain_text('Synthetic track')
        filter_toggle.click();page.fill('#bubble-bpm-min','180');page.fill('#bubble-bpm-max','100')
        with page.expect_response(lambda response:'/api/insights/bubbles?' in response.url and response.status==400):
            page.locator('#bubble-filter-form [type=submit]').click()
        expect(panel).to_have_attribute('open','')
        range_error=page.locator('#toast')
        expect(range_error.get_by_role('alert')).to_have_text('Set the minimum to a value no greater than the maximum.')
        range_error.get_by_role('button',name='Dismiss',exact=True).click()
        expect(range_error).to_be_hidden()
        page.locator('#bubble-filter-reset').click();expect(panel).not_to_have_attribute('open','')
        page.select_option('#bubble-dimension','tone')
        page.wait_for_function('insightState.bubble.result?.dimension==="tone"')
        expected_groups=page.evaluate('Object.fromEntries(insightState.bubble.result.groups.map(g=>[g.key,g.entries]))')
        for mode,minor_label in [('alpha','Am'),('camelot','8A'),('open_key','1m')]:
            page.select_option('#view-bubbles [data-key-notation]',mode)
            page.wait_for_function('(mode)=>insightState.bubble.result?.key_notation===mode',arg=mode)
            assert page.evaluate('Object.fromEntries(insightState.bubble.result.groups.map(g=>[g.key,g.entries]))')==expected_groups
            assert page.evaluate('(label)=>insightState.bubble.result.groups.some(g=>g.label===label&&g.entries===3)',minor_label)
            assert page.evaluate('DisplayPreferences.key("constructor")==="constructor" && DisplayPreferences.key("__proto__")==="__proto__"')
            assert page.evaluate('DisplayPreferences.keyGroup("C M")===DisplayPreferences.keyGroup("8B") && DisplayPreferences.keyGroup("B♭ M")===DisplayPreferences.keyGroup("6B")')
        expect(page.locator('#bubble-key-sources')).to_contain_text('Numerical · 3')
        page.locator('#view-bubbles [data-hide-unknown]').check()
        page.wait_for_function('insightState.bubble.result?.excluded_unknown===2')
        assert page.evaluate('insightState.bubble.result.summary.entries')==7
        assert page.locator('#bubble-groups button').count()==2
        page.select_option('#view-bubbles [data-key-notation]','camelot')
        page.wait_for_function('insightState.bubble.result?.key_notation==="camelot"')
        page.locator('#bubble-groups button').filter(has_text='8A').click()
        page.wait_for_function('insightState.bubble.result?.context.breadcrumbs.some(p=>p.dimension==="tone"&&p.label==="8A")')
        # Changing notation updates an existing key breadcrumb and preserves its tracks.
        page.select_option('#view-bubbles [data-key-notation]','alpha')
        page.wait_for_function('insightState.bubble.result?.context.breadcrumbs.some(p=>p.dimension==="tone"&&p.label==="Am")')
        assert page.evaluate('insightState.bubble.result.summary.entries')==3
        page.locator('#bubble-reset').click()
        page.wait_for_function('insightState.bubble.result?.context.breadcrumbs.length===0')
        filter_toggle.click()
        # New input during a pending successful apply must keep the panel expanded.
        page.evaluate('''() => {const form=document.querySelector('#bubble-filter-form');form.requestSubmit();const input=document.querySelector('#bubble-search');input.value='Changed while applying';input.dispatchEvent(new Event('input',{bubbles:true}));}''')
        page.wait_for_function('!document.querySelector("#bubble-filter-form").hasAttribute("aria-busy")')
        expect(panel).to_have_attribute('open','')
        expect(page.locator('#bubble-filter-feedback')).to_contain_text('Changes not applied')
        page.select_option('#view-bubbles [data-key-notation]','open_key')
        page.wait_for_function('insightState.bubble.result?.key_notation==="open_key"')
        expect(page.locator('#bubble-search')).to_have_value('Changed while applying')
        assert page.evaluate('insightState.bubble.result.summary.entries')==7
        expect(page.locator('#bubble-filter-feedback')).to_contain_text('Changes not applied')
        page.locator('#bubble-filter-reset').click();expect(panel).not_to_have_attribute('open','')
        filter_toggle.click()
        expect(page.locator('#toast')).to_be_hidden(timeout=12000)
        page.screenshot(path=str(output/'compact-bubble-filters.png'))
        for width in (1440,820,430):
            page.set_viewport_size({'width':width,'height':1050})
            assert page.evaluate('document.documentElement.scrollWidth<=innerWidth'),width
            # Both collection controls fit the content row, even at phone width.
            open_collection_picker(page,'#bubble-snapshot')
            assert page.locator('#bubble-snapshot').bounding_box()['width']>100
            page.locator('#bubble-snapshot').press('Escape')
        page.set_viewport_size({'width':1440,'height':1050})
        page.locator('#bubble-expand').click();page.wait_for_selector('#bubble-expanded[open]')
        assert page.locator('#bubble-expanded #collection-navigation').count()==1
        assert page.locator('#bubble-expanded .header-actions').count()==0
        assert page.locator('#bubble-expanded #header-information').count()==0
        open_collection_picker(page,'#bubble-snapshot')
        expect(page.locator('#bubble-snapshot')).to_have_value(sid)
        page.locator('#bubble-snapshot').press('Escape')
        assert page.locator('#bubble-expanded').evaluate('node=>node.open')
        page.keyboard.press('Escape');page.wait_for_selector('#bubble-expanded',state='hidden')
        expect(page.locator('main>.workspace-toolbar>#collection-navigation')).to_have_count(1)
        filter_toggle.click()
        navigate('statistics');page.wait_for_selector('#genre-histogram .hist-row')
        expect(page.locator('#view-statistics [data-hide-unknown]')).to_be_checked()
        assert page.locator('#release-histogram [data-chart-unknown=true]').count()==0
        expect(page.locator('#release-histogram .chart-exclusion-note')).to_contain_text('4 / 7')
        expect(page.locator('#statistics-release-order')).to_have_value('year_desc')
        assert page.locator('#release-histogram .hist-row>span').all_text_contents()==['2022','2020','1999']
        before_sort=sum('/statistics?' in request['url'] for request in requests)
        page.select_option('#statistics-release-order','count_desc')
        assert page.locator('#release-histogram .hist-row>span').all_text_contents()==['2020','2022','1999']
        assert sum('/statistics?' in request['url'] for request in requests)==before_sort
        expect(page.locator('#genre-histogram .chart-exclusion-note')).to_contain_text('5 / 7')
        expect(page.locator('#length-histogram .chart-exclusion-note')).to_contain_text('6 / 7')
        assert '<tag>' in page.locator('#genre-histogram').inner_text() and page.locator('#genre-histogram tag').count()==0
        page.locator('#view-statistics [data-hide-unknown]').uncheck()
        page.wait_for_selector('#release-histogram [data-chart-unknown=true]')
        expect(page.locator('#statistics-release-order')).to_have_value('count_desc')
        assert page.locator('#release-histogram .hist-row').last.get_attribute('data-chart-unknown')=='true'
        page.select_option('#statistics-release-order','year_desc')
        assert page.locator('#genre-histogram [data-chart-unknown=true]').count()==1
        page.locator('.statistics-chart-grid').screenshot(path=str(output/'collection-statistics-distributions.png'))
        navigate('tonality');page.wait_for_function('(id)=>insightState.tonal.result?.snapshot.id===id',arg=sid)
        page.select_option('#view-tonality [data-key-notation]','open_key')
        page.wait_for_function('insightState.tonal.result?.key_notation==="open_key"')
        key_group = page.locator('#tonal-keys [data-key-group="key:9:minor"]')
        expect(key_group).to_have_text('1m')
        expect(page.locator('#tonal-tracks [data-key-group="key:9:minor"]')).to_have_count(3)
        expect(page.locator('#tonal-tracks .insight-track-mix .musical-key-badge')).to_have_count(0)
        expect(page.locator('#tonal-tracks [data-key-group="key:unrecognized"]')).to_have_text('C/D')
        expect(page.locator('#tonal-tracks [data-key-group="key:missing"]')).to_have_attribute('data-key-wheel','')
        for theme in ('light','dark'):
            page.select_option('#theme',theme)
            palette=page.locator('#tonal-keys [data-key-wheel]:not([data-key-wheel=""])').evaluate_all(r'''nodes=>{
                const luminance=color=>color.match(/[\d.]+/g).slice(0,3).map(f=>Number(f)/255)
                    .map(v=>v<=.04045?v/12.92:((v+.055)/1.055)**2.4)
                    .reduce((a,v,i)=>a+v*[.2126,.7152,.0722][i],0);
                return nodes.map(node=>{
                    const css=getComputedStyle(node),a=luminance(css.color),b=luminance(css.backgroundColor);
                    return {background:css.backgroundColor,weight:Number(css.fontWeight),contrast:(Math.max(a,b)+.05)/(Math.min(a,b)+.05)};
                });
            }''')
            assert len(palette)==2 and len({item['background'] for item in palette})==2, (theme,palette)
            assert all(item['weight']>=700 and item['contrast']>=4.5 for item in palette), (theme,palette)
        page.select_option('#theme','light')
        page.locator('#tonal-tracks [data-insight-open="display-0"]').click();page.wait_for_selector('#track-detail-dialog[open]')
        page.evaluate('''() => {
            const log = window.__trackLog = [];
            const t0 = performance.now(), stamp = () => Math.round(performance.now() - t0);
            const dialog = document.querySelector('#track-detail-dialog'), exit = document.querySelector('#track-detail-dismiss');
            for (const [node, name] of [[dialog, 'detail'], [exit, 'exit']])
                for (const type of ['close', 'cancel', 'click', 'pointerdown', 'pointerup'])
                    node.addEventListener(type, e => log.push([stamp(), name, type, e.target?.id || e.target?.tagName, dialog.open, exit.open]), true);
            for (const name of ['requestTrackClose', 'confirmTrackExit', 'finishTrackExitChoice', 'closeTrackDetails', 'openTrackDetails']) {
                const original = window[name];
                window[name] = function (...args) {
                    log.push([stamp(), 'call', name, JSON.stringify(args.map(a => typeof a === 'object' && a ? Object.keys(a) : a)), dialog.open, exit.open,
                              trackDetailState === args[0], !!trackExitChoice]);
                    const result = original.apply(this, args);
                    if (result && result.then) result.then(v => log.push([stamp(), 'resolved', name, v, dialog.open, exit.open]));
                    return result;
                };
            }
            new MutationObserver(() => log.push([stamp(), 'attr', dialog.open, exit.open])).observe(dialog, {attributes: true, attributeFilter: ['open']});
        }''')
        expect(page.locator('#track-detail-metadata')).not_to_contain_text('display-0')
        detail_key = page.locator('#track-key-value .musical-key-badge')
        expect(detail_key).to_have_text('1m')
        expect(detail_key).to_have_attribute('data-key-wheel','8')
        page.fill('#track-comment-text','Unsaved local draft')
        page.select_option('#track-key-preferences [data-key-notation]','camelot')
        expect(detail_key).to_have_text('8A')
        expect(detail_key).to_have_attribute('data-key-wheel','8')
        expect(page.locator('#track-comment-text')).to_have_value('Unsaved local draft')
        assert not page.locator('#track-detail-unlock').is_checked()
        page.locator('#track-detail-dialog .close-dialog').click()
        # Choose only once the confirmation has taken focus, as a person would. In WebKit an
        # immediate click sometimes left the track dialog open (#292: 3 of 6 CI runs).
        expect(page.locator('#track-detail-keep')).to_be_focused()
        page.locator('#track-detail-discard').click()
        try:
            page.wait_for_selector('#track-detail-dialog',state='hidden',timeout=10000)
        except Exception:
            print('DIAG log', json.dumps(page.evaluate('window.__trackLog')), flush=True)
            print('DIAG state', page.evaluate('''() => ({state: trackDetailState && trackDetailState.trackId, choice: !!trackExitChoice,
                busy: trackDetailState && [trackDetailState.saving, trackDetailState.catalogBusy, trackDetailState.unlocking],
                exitOpen: document.querySelector('#track-detail-dismiss').open, revision: trackDetailRevision})'''), flush=True)
            raise
        navigate('intelligence');page.wait_for_selector('#intelligence-history option[value=demo]',state='attached')
        page.select_option('#intelligence-history','demo');page.locator('#intelligence-session').click()
        page.wait_for_selector('#intelligence-results tbody tr')
        assert page.locator('#intelligence-results tbody tr td:nth-child(6)').all_inner_texts()==['8A','8A']
        page.select_option('#intelligence-results [data-key-notation]','alpha')
        assert page.locator('#intelligence-results tbody tr td:nth-child(6)').all_inner_texts()==['Am','Am']
        for view,selector in [('insights','#dj-snapshot'),('bubbles','#bubble-snapshot'),('tonality','#tonal-snapshot'),('lab','#lab-snapshot'),('history','#history-snapshot'),('file-health','#file-health-source')]:
            navigate(view);page.wait_for_selector(selector,state='attached')
            assert page.locator(selector).locator('xpath=ancestor::details[1]').get_attribute('id')=='collection-snapshot-toggle'
            assert not page.locator('#collection-snapshot-toggle').evaluate('node=>node.open')
            select_collection(page,selector,'snapshot:'+sid if view=='file-health' else sid)
            assert page.locator(selector).count()==1
            if view=='insights':
                # The default rotation view excludes saved zero and unknown plays.
                # Select the full result so all three source aliases are included.
                page.select_option('#dj-perspective','all')
                page.wait_for_function('(id)=>insightState.dj.result?.snapshot.id===id && insightState.dj.result.perspective==="all"',arg=sid)
                badges=page.locator('#dj-tracks [data-key-group="key:9:minor"]')
                expect(badges).to_have_text(['Am','Am','Am'])
                mix = page.locator('#dj-tracks .insight-track-mix').filter(has_text='120 BPM').first
                badge = mix.locator('.musical-key-badge')
                expect(badge).to_be_visible()
                alignment = badge.evaluate('''node => {
                    const badge = node.getBoundingClientRect();
                    const mix = node.parentNode.getBoundingClientRect();
                    const tempo = node.parentNode.querySelector('.insight-track-tempo').getBoundingClientRect();
                    return {top:badge.top-mix.top, right:badge.right-mix.right, gap:badge.left-tempo.right};
                }''')
                assert abs(alignment['top']) < 1 and abs(alignment['right']) < 1 and alignment['gap'] > 0, alignment
                for identity,state,label in [
                    ('display-3','playable','Audition track'),
                    ('display-4','unavailable','Audio file unavailable at the recorded library paths'),
                    ('display-5','unchecked','Unverified'),
                ]:
                    control = page.locator(f'#dj-tracks [data-play-track="{identity}"]')
                    control.scroll_into_view_if_needed()
                    expect(control).to_have_attribute('aria-busy','false')
                    expect(control).to_have_attribute('data-play-state',state)
                    expect(control).to_have_attribute('aria-label',label)
                    assert control.evaluate('''(node, state) => Array.from(node.querySelectorAll('[data-play-icon]'))
                        .filter(icon => getComputedStyle(icon).display !== 'none')
                        .map(icon => icon.dataset.playIcon).join() === state''',state)
                    if state=='playable':
                        expect(control).to_be_enabled()
                    else:
                        expect(control).to_be_disabled()
        # A provider-only filter is useful without connecting an account or opening media.
        page.locator('#file-health-scan').click()
        page.wait_for_function('document.querySelector("#file-health-state").textContent.includes("Scan local files: Complete")')
        page.locator('[data-file-provider="dropbox"]').click()
        expect(page.locator('#file-health-results tbody tr')).to_have_count(2)
        expect(page.locator('#file-health-results')).to_contain_text('Not available locally')
        health_track=page.locator('#file-health-results [data-file-track="display-0"]')
        track_id=health_track.locator('.track-cell-meta .catalog-track-id')
        expect(track_id).to_have_text('Beatport · 12457899')
        expect(track_id).to_have_attribute('dir','ltr')
        expect(health_track).not_to_contain_text('display-0')
        expect(page.locator('#file-health-results [data-file-track="display-1"] .catalog-track-id')).to_have_count(0)
        assert track_id.bounding_box()['y'] > health_track.locator('.track-cell-title').bounding_box()['y']
        health_track.locator('[data-file-health-open]').click()
        expect(page.locator('#track-detail-dialog')).to_be_visible()
        page.locator('#track-detail-dialog .close-dialog').click()
        search = page.locator('#file-health-search')
        search.fill('library-id:display-0')
        search.press('Enter')
        expect(page.locator('#file-health-results tbody tr')).to_have_count(1)
        expect(health_track).to_be_visible()
        search.fill('')
        search.press('Enter')
        expect(page.locator('#file-health-results tbody tr')).to_have_count(2)
        assert not opener_log.exists()
        page.screenshot(path=str(output/'cloud-file-health-filters.png'))
        play=page.locator('#file-health-results [data-play-track="display-0"]')
        expect(play).to_be_enabled();play.click();page.wait_for_selector('#cloud-playback-dialog[open]')
        expect(page.locator('#cloud-playback-cancel')).to_be_focused()
        page.locator('#cloud-playback-cancel').click()
        expect(page.locator('#cloud-playback-dialog')).not_to_have_attribute('open','')
        assert not opener_log.exists()
        expect(play).to_be_enabled();play.click();page.wait_for_selector('#cloud-playback-dialog[open]')
        page.locator('#cloud-playback-dialog').press('Escape')
        assert not opener_log.exists()
        expect(play).to_be_enabled();play.click();page.wait_for_selector('#cloud-playback-dialog[open]')
        page.screenshot(path=str(output/'cloud-track-confirmation.png'))
        confirmed=False
        if sys.platform=='linux':
            with page.expect_response(lambda response:response.url.endswith('/api/playback/open') and response.request.post_data_json.get('confirm_cloud_open') is True) as response:
                page.locator('#cloud-playback-confirm').click()
            assert response.value.ok and response.value.json()['opened']
            assert [json.loads(line) for line in opener_log.read_text().splitlines()]==[[str(audio.resolve())]]
            confirmed=True
        else:page.locator('#cloud-playback-cancel').click()
        confirmed_requests=[r for r in requests if r['body'] and r['body'].get('confirm_cloud_open')]
        assert len(confirmed_requests)==int(confirmed)
        page.locator('[data-file-provider="google_drive"]').click()
        expect(page.locator('#file-health-results tbody tr')).to_have_count(1)
        assert all(r['url'].startswith(base) or r['url'].startswith('blob:') for r in requests)
        assert not errors,errors
        assert store.snapshot(sid)==before and store.overrides('synthetic:display-flows')=={}
        return {'real_http':True,'source_unchanged':True,'canonical_key_groups':True,'key_formats':3,
                'independent_unknown_charts':4,'compact_filters_all_controls':15,'autocollapse_success_only':True,
                'navigation_default_closed':True,'snapshot_views':6,'narrow_layout':True,'provider_filters':True,
                'key_badge_alignment':True,'distinct_playback_status_icons':True,
                'cancel_and_escape_no_dispatch':True,'one_track_explicit_dispatch':confirmed,'provider_network_requests':0}
    except Exception:
        print('Display workflow diagnostic:',page.evaluate('''() => ({view:document.querySelector('.nav.active')?.dataset.view,toast:document.querySelector('#toast')?.textContent,source:document.querySelector('#bubble-snapshot')?.value,result:insightState.bubble.result?.dimension,options:insightState.bubble.options?.key_notation,errors:window.metadataExecuted})'''),flush=True)
        page.screenshot(path=str(output/'display-workflow-failure.png'))
        raise
    finally:
        if not page.is_closed():
            page.evaluate('(id)=>Journeys.selectContext("snapshot:"+id,true)',original_sid)
        page_context.close()

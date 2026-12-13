"""Cloud path suggestions remain explicit and preserve the selected source."""
from copy import deepcopy
from urllib.parse import parse_qs,urlsplit


def check_native_dropbox_attachment_review(browser, base, fixture):
    from playwright.sync_api import expect

    prefix = '/contents_123456789'
    samples = ('NOISE', 'SINEWAVE', 'SIREN', 'HORN', 'Demo Track 1', 'Demo Track 2')
    tracks = [
        {'id': f'demo-{index}', 'title': title,
         'current_path': f'{prefix}/unknownartist/unknownalbum/{title.lower()}.wav'}
        for index, title in enumerate(samples)
    ]
    tracks.extend(
        {'id': f'native-{index}', 'title': f'Invented collection track {index}',
         'current_path': f'{prefix}/Album/Dropbox {index:03}.mp3'}
        for index in range(2)
    )
    snapshot = {'scope_key': 'synthetic:native-dropbox-review', 'tracks': tracks, 'playlists': []}
    sid = fixture.store.save_snapshot(snapshot, 'Invented native Dropbox collection')['id']
    source = 'snapshot:' + sid
    before = deepcopy(fixture.store.snapshot(sid))
    attachment = deepcopy(fixture.store.setting('dropbox_mapping', None))
    google_attachment = deepcopy(fixture.store.setting('google_drive_mapping', None))
    dropbox = fixture.providers['dropbox']
    downloads = list(dropbox.downloads)
    local_files = sorted(fixture.dropbox_cache.rglob('*'))
    context = browser.new_context(locale='en-US')
    context.add_init_script("localStorage.setItem('library-workbench.language.v1', 'en')")
    page = context.new_page()
    actions = []
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))

    def record_action(request):
        path = urlsplit(request.url).path
        if request.method == 'POST' and path in ('/api/cloud-setup/preview', '/api/cloud-setup/attach'):
            actions.append((path, request.post_data_json))

    page.on('request', record_action)
    try:
        page.goto(base, wait_until='networkidle')
        page.evaluate('(source)=>{CloudConnections.forSource(source,"dropbox");showView("cloud-connect");}', source)
        expect(page.locator('#cloud-setup-source')).to_have_value(source)
        next_step = page.locator('#cloud-setup-next')
        next_step.click()
        next_step.click()
        page.locator('#cloud-setup-local-root').fill(str(fixture.dropbox_cache))
        page.locator('#cloud-setup-remote-root').fill('/Music')
        recorded_root = page.locator('#cloud-setup-recorded-root')
        expect(recorded_root).to_have_value('')
        calls_before_preview = len(dropbox.calls)
        next_step.click()

        attach = page.locator('#cloud-setup-attach')
        state = page.locator('#cloud-setup-review-state')
        expect(state).to_contain_text('0 / 8')
        expect(attach).to_be_disabled()
        expect(page.locator('#cloud-setup-review-reason')).to_be_visible()
        rows = page.locator('#cloud-setup-review-examples tbody')
        expect(rows).to_contain_text('Invented collection track 0')
        offer = page.locator('#cloud-setup-recommended-prefix')
        expect(offer).to_be_visible()
        expect(offer.locator('code')).to_have_text(prefix)
        expect(offer.get_by_role('button', name='Choose locations')).to_be_visible()
        review_calls = dropbox.calls[calls_before_preview:]
        assert all(route == 'files/get_metadata' for route, _ in review_calls)
        probed_paths = {body['path'].lower() for _, body in review_calls}
        assert all(path == '/music' or path.startswith('/music/') for path in probed_paths)
        exact_paths = {row['path_lower'] for row in dropbox.entries}
        assert probed_paths & exact_paths
        assert fixture.store.setting('dropbox_mapping', None) == attachment
        assert len(actions) == 1 and actions[0][1]['recorded_root'] == ''

        offer.get_by_role('button', name='Use this prefix and preview again').click()

        expect(state).to_contain_text('2 / 8')
        expect(rows).to_contain_text('/Music/Album/Dropbox 000.mp3')
        expect(rows.locator('tr').filter(has_text='/Music/Album/Dropbox 000.mp3').locator('td').nth(3)).to_contain_text('Not found')
        expect(attach).to_be_enabled()
        assert [(path, body['recorded_root']) for path, body in actions] == [
            ('/api/cloud-setup/preview', ''), ('/api/cloud-setup/preview', prefix)]
        for field in ('source', 'namespace', 'local_root', 'remote_root'):
            assert actions[1][1][field] == actions[0][1][field]
        assert fixture.store.setting('dropbox_mapping', None) == attachment

        attach.click()
        expect(page.locator('#cloud-setup-attached')).to_contain_text('Dropbox')
        assert len(actions) == 3 and actions[2][0] == '/api/cloud-setup/attach'
        assert actions[2][1]['confirm'] is True
        configured = fixture.store.setting('dropbox_mapping', {})
        assert configured['source'] == source and configured['recorded_root'] == prefix
        assert fixture.store.setting('google_drive_mapping', None) == google_attachment
        assert fixture.store.snapshot(sid) == before
        assert dropbox.downloads == downloads
        assert sorted(fixture.dropbox_cache.rglob('*')) == local_files
        assert not errors, errors
        return {'zero_match_blocked': True, 'representative_examples': True, 'explicit_prefix_review': True,
                'verified_matches': 2, 'explicit_attach': True, 'downloads': 0}
    finally:
        context.close()


def check_cloud_library_setup_review(browser, base, fixture):
    """The review offers the folders that map rekordbox's cloud library (#273)."""
    import shutil
    from playwright.sync_api import expect

    library = 'contents_987654321'
    tracks = [{'id': 'mapped', 'title': 'Invented mapped track', 'current_path': 'Z:/Old/Album/Dropbox 000.mp3'}]
    tracks.extend(
        {'id': f'library-{n}', 'title': f'Invented cloud library track {n}',
         'current_path': f'/{library}/Album/Cloud {n}.mp3'}
        for n in range(2)
    )
    snapshot = {'scope_key': 'synthetic:cloud-library-setup', 'tracks': tracks, 'playlists': []}
    sid = fixture.store.save_snapshot(snapshot, 'Invented cloud library collection')['id']
    source = 'snapshot:' + sid
    before = deepcopy(fixture.store.snapshot(sid))
    attachment = deepcopy(fixture.store.setting('dropbox_mapping', None))
    dropbox = fixture.providers['dropbox']
    entries = deepcopy(dropbox.entries)
    downloads = list(dropbox.downloads)
    seed = deepcopy(entries[0])
    for path in ('/Music/rekordbox', f'/Music/rekordbox/{library}'):
        dropbox.entries.append({'.tag': 'folder', 'id': 'id:' + path, 'name': path.rsplit('/', 1)[-1],
                                'path_display': path, 'path_lower': path.lower()})
    for n in range(2):
        path = f'/Music/rekordbox/{library}/Album/Cloud {n}.mp3'
        dropbox.entries.append({**seed, 'id': f'id:cloud-{n}', 'name': path.rsplit('/', 1)[-1],
                                'path_display': path, 'path_lower': path.lower()})
    local_library = fixture.dropbox_cache / 'rekordbox'
    (local_library / library / 'Album').mkdir(parents=True)
    context = browser.new_context(locale='en-US')
    context.add_init_script("localStorage.setItem('library-workbench.language.v1', 'en')")
    page = context.new_page()
    actions = []
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.on('request', lambda request: actions.append((urlsplit(request.url).path, request.post_data_json))
            if request.method == 'POST' and urlsplit(request.url).path.startswith('/api/cloud-setup/') else None)
    try:
        page.goto(base, wait_until='networkidle')
        page.evaluate('(source)=>{CloudConnections.forSource(source,"dropbox");showView("cloud-connect");}', source)
        expect(page.locator('#cloud-setup-source')).to_have_value(source)
        next_step = page.locator('#cloud-setup-next')
        next_step.click()
        next_step.click()
        page.locator('#cloud-setup-local-root').fill(str(fixture.dropbox_cache))
        page.locator('#cloud-setup-remote-root').fill('/Music')
        page.locator('#cloud-setup-recorded-root').fill('Z:/Old')
        next_step.click()

        state = page.locator('#cloud-setup-review-state')
        expect(state).to_contain_text('1 / 3')
        panel = page.locator('[data-cloud-panel="3"]')
        expect(panel).to_contain_text("Unmapped tracks in rekordbox's cloud library 2")
        offer = page.locator('#cloud-setup-recommended-prefix')
        expect(offer).to_be_visible()
        expect(offer).to_contain_text("rekordbox's cloud library is in this cloud folder:")
        expect(offer.locator('code').first).to_have_text('/Music/rekordbox')
        offer.get_by_role('button', name='Use this setup and preview again').click()

        expect(state).to_contain_text('2 / 3')
        expect(page.locator('#cloud-setup-review-examples tbody')).to_contain_text(f'/Music/rekordbox/{library}/Album/Cloud 0.mp3')
        expect(panel).not_to_contain_text("Unmapped tracks in rekordbox's cloud library")
        expect(page.locator('#cloud-setup-attach')).to_be_enabled()
        previews = [body for path, body in actions if path == '/api/cloud-setup/preview']
        assert len(previews) == 2 and all(path == '/api/cloud-setup/preview' for path, _ in actions), actions
        assert previews[1]['remote_root'] == '/Music/rekordbox'
        assert previews[1]['local_root'] == str(local_library)
        assert previews[1]['recorded_root'] == '/'
        assert previews[0]['source'] == previews[1]['source'] == source
        assert fixture.store.setting('dropbox_mapping', None) == attachment
        assert fixture.store.snapshot(sid) == before
        assert dropbox.downloads == downloads
        assert not errors, errors
        return {'cloud_library_offer': True, 'offer_previews_again': True, 'attached': False, 'downloads': 0}
    finally:
        context.close()
        dropbox.entries = entries
        shutil.rmtree(local_library, ignore_errors=True)


def check_cloud_root_suggestions_ui(browser,base,fixture,output):
    from playwright.sync_api import expect
    old='C:/Users/OLD/Cloud Option DJ team Dropbox/Invented member'
    tail='electrobuzz_2026/Invented album/Track.mp3'
    snapshot={'scope_key':'synthetic:cloud-root-suggestions-ui','tracks':[
        {'id':'normal-root','title':'Invented normal song','current_path':'/'+tail,'original_path':old+'/'+tail},
        {'id':'contents-root','title':'Invented storage song','current_path':'/contents_invented/Album/Cloud.mp3',
         'original_path':'E:/Unrelated/._Earlier.mp3'}],'playlists':[]}
    sid=fixture.store.save_snapshot(snapshot,'Invented cloud-relative suggestions')['id'];source='snapshot:'+sid
    before=deepcopy(fixture.store.snapshot(sid));attachment=deepcopy(fixture.store.setting('dropbox_mapping',None))
    previous=fixture.store.setting('collection_context','');fixture.store.set_setting('collection_context',fixture.source)
    downloads=sum(len(value.downloads) for value in fixture.providers.values())
    context=browser.new_context(locale='en-US',viewport={'width':1440,'height':1050},
                                user_agent='Mozilla/5.0 (Windows NT 10.0; Win64; x64) PRIVATE-UA-MARKER')
    context.add_init_script("localStorage.setItem('library-workbench.language.v1','en');Object.defineProperty(navigator,'platform',{get:()=> 'Win32'});Object.defineProperty(navigator,'userAgentData',{get:()=>({platform:'Windows'})});")
    page=context.new_page();errors=[];actions=[]
    page.on('pageerror',lambda error:errors.append(str(error)))
    page.on('request',lambda request:actions.append(request.url) if request.method=='POST' and
            any('/api/cloud-setup/'+suffix in request.url for suffix in ('preview','attach')) else None)
    try:
        page.goto(base,wait_until='networkidle')
        page.wait_for_function('(source)=>Journeys.context()?.source===source',arg=fixture.source)
        page.evaluate('(source)=>{CloudConnections.forSource(source,"dropbox");showView("cloud-connect");}',source)
        expect(page.locator('#cloud-setup-source')).to_have_value(source)
        # A refresh reads one authoritative status for the selected collection.
        requests=[]
        def record_status(request):
            url=urlsplit(request.url)
            if url.path in ('/api/cloud-setup/status','/api/dropbox/status','/api/google-drive/status'):
                requests.append((url.path,parse_qs(url.query)))
        page.on('request',record_status)
        try:
            page.evaluate('() => CloudConnections.load()')
        finally:
            page.remove_listener('request',record_status)
        assert requests==[('/api/cloud-setup/status',{'source':[source]})],requests
        page.locator('#cloud-setup-next').click();page.locator('#cloud-setup-next').click()
        expect(page.locator('#cloud-setup-local-root')).to_be_visible()
        expect(page.locator('#cloud-setup-namespace-choice')).to_have_value('102')
        expect(page.locator('#cloud-setup-remote-root')).to_have_value('')
        expect(page.locator('#cloud-setup-scope-guide')).to_contain_text('captured /contents_*')
        host=context.request.get(base+'/api/cloud-setup/status').json()['host_platform']
        expect(page.locator('[data-cloud-host-platform]')).to_have_attribute('data-cloud-host-platform',host)
        expect(page.locator('[data-cloud-browser-platform]')).to_have_attribute('data-cloud-browser-platform','windows')
        styles=page.locator('[data-cloud-source-styles]').get_attribute('data-cloud-source-styles').split(',')
        assert 'windows' in styles and 'cloud_relative' in styles
        assert 'mac' not in styles and 'linux' not in styles
        platform_cases=[({'userAgentData':{'platform':'Windows'},'platform':'Linux','userAgent':'Linux'},'windows'),
                        ({'userAgentData':{'platform':'macOS'},'platform':'Win32'},'mac'),
                        ({'platform':'MacIntel'},'mac'),({'platform':'Win32'},'windows'),
                        ({'userAgent':'Mozilla/5.0 (Windows NT 10.0; Win64; x64)'},'windows'),
                        ({'userAgent':'Mozilla/5.0 (X11; Linux x86_64)'},'linux'),
                        ({'userAgentData':{'platform':'Android'},'platform':'Linux','userAgent':'Android'},'unknown'),
                        ({'platform':'Unknown','userAgent':'Unknown'},'unknown')]
        for values,expected in platform_cases:
            assert page.evaluate('(hints)=>CloudConnections.browserPlatform(hints)',values)==expected
        source_styles=page.evaluate('()=>CloudConnections.capturedPathStyles([{samples:["/contents_invented/Album/Track.mp3"]},{samples:["/electrobuzz_2026/Album/Track.mp3"]}])')
        assert source_styles==['posix_unknown']
        mixed_styles=page.evaluate('()=>CloudConnections.capturedPathStyles([{samples:["/Users/OLD/Dropbox/Track.mp3"]},{samples:["/Volumes/Music/Track.mp3"]},{samples:["/home/old/Music/Track.mp3"]},{samples:["C:/Users/OLD/Dropbox/Track.mp3"]}])')
        assert mixed_styles==['windows','mac','linux']
        ranking={'provider_configuration':0,'correlated_cloud_paths':1,'cloud_relative_reference':2,'folder_hint':3}
        choices=page.locator('#cloud-setup-suggestions .cloud-location-option').evaluate_all('(nodes)=>nodes.map(node=>node.dataset.cloudEvidence)')
        ranks=[ranking.get(value,4) for value in choices]
        assert ranks==sorted(ranks),choices
        assert page.locator('#cloud-setup-local-root').is_editable()
        assert page.locator('#cloud-setup-recorded-root').is_editable()
        page.fill('#cloud-setup-local-root',str(fixture.dropbox_cache))
        expect(page.locator('#cloud-setup-next')).to_be_disabled()
        expect(page.locator('#cloud-setup-remote-root')).to_have_value('')
        page.locator('#cloud-setup-browse').click()
        expect(page.locator('#cloud-setup-folder-path')).to_have_text('/')
        page.locator('#cloud-setup-folder-select').click()
        expect(page.locator('#cloud-setup-remote-root')).to_have_value('/')
        expect(page.locator('#cloud-setup-next')).to_be_enabled()
        page.select_option('#cloud-setup-namespace-choice','101')
        expect(page.locator('#cloud-setup-remote-root')).to_have_value('')
        expect(page.locator('#cloud-setup-next')).to_be_disabled()
        page.fill('#cloud-setup-remote-root','/Music')
        page.evaluate('() => CloudConnections.load()')
        expect(page.locator('#cloud-setup-namespace-choice')).to_have_value('101')
        expect(page.locator('#cloud-setup-remote-root')).to_have_value('/Music')
        candidate=page.locator('#cloud-setup-suggestions .cloud-location-option').filter(has_text='Matching full relative path in saved references').first
        expect(candidate).to_contain_text('OLD');candidate.click()
        assert page.locator('#cloud-setup-recorded-root').input_value().replace('\\','/')==old
        expect(page.locator('#cloud-setup-local-root')).to_have_value(str(fixture.dropbox_cache))
        logical=page.locator('#cloud-setup-suggestions .cloud-location-option').filter(has_text='Recorded library root · /')
        expect(logical).to_have_count(1)
        expect(logical).to_contain_text('not this computer’s filesystem root');logical.click()
        expect(page.locator('#cloud-setup-recorded-root')).to_have_value('/')
        expect(page.locator('#cloud-setup-local-root')).to_have_value(str(fixture.dropbox_cache))
        assert not actions;assert fixture.store.setting('dropbox_mapping',None)==attachment
        page.locator('[data-cloud-panel="2"]').screenshot(path=str(output/'cloud-recorded-root-suggestions.png'))
        page.fill('#cloud-setup-recorded-root','E:/Unrelated recorded prefix')
        page.locator('#cloud-setup-next').click()
        suggested=page.locator('#cloud-setup-recommended-prefix')
        expect(suggested).to_be_visible()
        expect(page.locator('#cloud-setup-attach')).to_be_disabled()
        expect(suggested.get_by_role('button',name='Use this recorded prefix')).to_have_count(0)
        expect(suggested.get_by_role('button',name='Use this prefix and preview again')).to_have_count(0)
        suggested.get_by_role('button',name='Choose locations').click()
        expect(page.locator('#cloud-setup-recorded-root')).to_have_value('E:/Unrelated recorded prefix')
        expect(page.locator('#cloud-setup-local-root')).to_have_value(str(fixture.dropbox_cache))
        expect(page.locator('#cloud-setup-remote-root')).to_have_value('/Music')
        assert len(actions)==1 and actions[0].endswith('/preview'),actions
        assert fixture.store.setting('dropbox_mapping',None)==attachment
        page.locator('#cloud-setup-path-help>summary').click()
        page.locator('#cloud-setup-audio-mappings').click()
        expect(page.locator('.nav[data-view="file-health"]')).to_have_attribute('aria-current','page')
        expect(page.locator('#file-health-source')).to_have_value(source)
        expect(page.locator('#file-health-audio-paths .audio-path-panel')).to_have_attribute('open','')
        page.wait_for_function('(source)=>Journeys.context()?.source===source',arg=fixture.source)
        assert fixture.store.snapshot(sid)==before
        assert sum(len(value.downloads) for value in fixture.providers.values())==downloads
        assert 'PRIVATE-UA-MARKER' not in page.locator('body').inner_text()
        assert page.evaluate('()=>[...Object.values(localStorage),...Object.values(sessionStorage)].every(value=>!value.includes("PRIVATE-UA-MARKER"))')
        assert not errors,errors
        return {'all_reference_prefix_suggestion':True,'logical_root_never_selects_physical_root':True,
                'preview_and_attach_not_automatic':True,'audio_folders_link_keeps_tool_source':True,
                'collection_context_preserved':True,'source_unchanged':True,'downloads':0,
                'coarse_browser_platform_cases':len(platform_cases),'separate_host_browser_path_hints':True,
                'plain_root_relative_paths_do_not_imply_host_os':True,'confidence_ranked_multiple_choices':True,
                'manual_inputs_retained':True,'raw_user_agent_not_displayed_or_persisted':True,
                'explicit_dropbox_scope':True,'new_member_home_default':True,'unmatched_prefix_held':True}
    finally:
        fixture.store.set_setting('collection_context',previous);context.close()

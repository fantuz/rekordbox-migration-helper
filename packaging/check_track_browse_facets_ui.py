"""Exercise joined track facets, Play affordances and sidecar stars across views."""
from ui_navigation import select_collection


def check_track_browse_facets_ui(browser, base, store):
    from playwright.sync_api import expect
    from metadata_export import track

    scope='synthetic:track-facets-browser'
    sid=store.save_snapshot({
        'schema': 1, 'scope_key': scope, 'source_kind': 'Synthetic track browse fixture',
        'tracks': [track({'id': key, 'title': title, 'artist': 'Synthetic',
                          'rating': rating, 'bpm': 126, 'genre': 'House', 'play_count': 0,
                          'current_path': path})
                   for key, title, rating, path in [
                       ('resident', 'Resident track', 4, '/local/resident.wav'),
                       ('cloud', 'Cloud track', None, '/local/Dropbox/cloud.wav'),
                       ('missing', 'Missing track', 0, '/local/missing.wav'),
                   ]],
        'playlists': [{'id': 'p', 'name': 'Fixture playlist', 'tracks': ['resident','cloud','resident','missing']}],
        'histories': [{'id': 'h', 'name': 'Fixture session', 'date': '2026-01-01',
                       'entries': [{'track_id': key, 'position': i} for i,key in
                                   enumerate(['cloud','resident','missing'],1)]}],
        'capabilities': {'playlist_order': True, 'history_details': True, 'history_order': True},
    }, 'Track browse fixture')['id']
    source='snapshot:'+sid
    with store.connection() as db:
        db.executemany('INSERT INTO file_health_records '
                       '(source,track_id,title,artist,genre,status,checked_at,search_text,cloud_state,filename,providers) '
                       'VALUES (?,?,?,?,?,?,?,?,?,?,?)', [
            (source,'resident','Resident track','Synthetic','House','playable',1,'resident','local','resident.wav',0),
            (source,'cloud','Cloud track','Synthetic','House','unverified',1,'cloud','online_only','cloud.wav',1),
            (source,'missing','Missing track','Synthetic','House','missing',1,'missing','unknown','missing.wav',0),
        ])

    context=browser.new_context(locale='en-US',viewport={'width':1440,'height':1000})
    context.add_init_script("localStorage.setItem('library-workbench.language.v1','en')")
    page=context.new_page()
    try:
        page.goto(base,wait_until='networkidle')
        select_collection(page,'#journey-context-source',source)
        page.locator('.nav[data-view="insights"]').click()
        select_collection(page,'#dj-snapshot',sid)
        page.select_option('#dj-perspective','all')
        panel=page.locator('#dj-track-browse')
        expect(panel.locator('[name="browse_access"] option[value="accessible"]')).to_have_text('Accessible · 1')
        # WAV is a native browser candidate, but the scan cannot prove decode.
        expect(panel.locator('[name="browse_audition"] option[value="browser_candidate"]')).to_have_text('Browser audition candidate · 1')
        panel.locator('[name="browse_audition"]').select_option('browser_candidate')
        panel.locator('[name="browse_stars"]').select_option('4')
        panel.locator('[type="submit"]').click()
        expect(page.locator('#dj-tracks tbody tr')).to_have_count(1)
        expect(page.locator('#dj-tracks [data-play-track="resident"]')).to_have_count(1)
        assert 'browse_audition=browser_candidate' in page.locator('#dj-csv').get_attribute('href')
        panel.locator('[type="reset"]').click()
        expect(page.locator('#dj-tracks tbody tr')).to_have_count(3)

        for view,prefix in [('bubbles','bubble'),('tonality','tonal')]:
            page.locator(f'.nav[data-view="{view}"]').click()
            select_collection(page,f'#{prefix}-snapshot',sid)
            panel=page.locator(f'#{prefix}-track-browse')
            panel.locator('[name="browse_access"]').select_option('accessible')
            panel.locator('[type="submit"]').click()
            expect(page.locator(f'#{prefix}-tracks tbody tr')).to_have_count(1)
            expect(page.locator(f'#{prefix}-tracks [data-play-track="resident"]')).to_have_count(1)
            assert 'browse_access=accessible' in page.locator(f'#{prefix}-csv').get_attribute('href')

        page.locator('.nav[data-view="intelligence"]').click()
        page.select_option('#intelligence-source',sid)
        page.wait_for_selector('#intelligence-playlist option[value="p"]',state='attached')
        page.select_option('#intelligence-playlist','p')
        page.locator('#intelligence-contents').click()
        expect(page.locator('#intelligence-results [data-play-track="resident"]')).to_have_count(2)
        panel=page.locator('#intelligence-track-browse')
        panel.locator('[name="browse_access"]').select_option('accessible')
        panel.locator('[name="browse_access_mode"]').select_option('exclude')
        panel.locator('[name="browse_location"]').select_option('dropbox')
        panel.locator('[type="submit"]').click()
        expect(page.locator('#intelligence-results tbody tr')).to_have_count(1)
        expect(page.locator('#intelligence-results [data-play-track="cloud"]')).to_have_count(1)
        expect(panel.locator('[name="browse_stars"] option[value="unknown"]')).to_have_text('Unknown · 1')

        page.locator('.nav[data-view="history"]').click()
        select_collection(page,'#history-snapshot',sid)
        page.locator('#history-list [data-history-id="h"]').click()
        panel=page.locator('#history-track-browse')
        panel.locator('[name="browse_access"]').select_option('accessible')
        panel.locator('[type="submit"]').click()
        expect(page.locator('#history-tracks tbody tr')).to_have_count(1)
        assert 'browse_access=accessible' in page.locator('#history-download').get_attribute('href')
        stars=page.locator('#history-tracks [data-inline-rating="resident"] [data-inline-stars="5"]')
        stars.click()
        expect(stars).to_have_attribute('aria-pressed','true')
        assert store.overrides(scope)['resident']['rating']['value']==5

        page.locator('.nav[data-view="file-health"]').click()
        select_collection(page,'#file-health-source',source)
        stars=page.locator('#file-health-results [data-inline-rating="resident"] [data-inline-stars="5"]')
        expect(stars).to_have_attribute('aria-pressed','true')
        assert store.snapshot(sid)['tracks'][0]['rating']==4
        return {'browser_audition_candidate':True,'independent_keep_exclude':True,'playlist_repeats':True,
                'history_filtered_download':True,'ratings_shared_with_file_health':True,'bubble_tonal_track_filters':True}
    finally:
        context.close()

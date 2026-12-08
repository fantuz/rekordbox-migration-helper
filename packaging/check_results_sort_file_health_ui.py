"""Synthetic browser regressions for result sorting and file-health browsing."""
from ui_navigation import select_collection
from ui_requests import RequestWatch


def check_results_sort_file_health_ui(browser,base,sid,output):
    from playwright.sync_api import expect

    context=browser.new_context(locale='en-US',viewport={'width':1440,'height':980})
    context.add_init_script("localStorage.setItem('library-workbench.language.v1','en')")
    page=context.new_page();watch=RequestWatch(page)
    errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
    try:
        page.goto(base,wait_until='networkidle')
        page.locator('.nav[data-view="file-health"]').click()
        page.wait_for_selector('#file-health-source option[value="snapshot:'+sid+'"]',state='attached')
        select_collection(page,'#file-health-source','snapshot:'+sid)
        page.wait_for_function('document.querySelector("#file-health-counts").textContent.includes("Unchecked")')
        before=page.locator('#file-health-counts').inner_text()
        assert 'Unchecked' in before

        # Explicit scan exercises the background worker and does not run
        # on initial navigation. Synthetic fixture has no real audio paths.
        page.locator('#file-health-scan').click()
        page.wait_for_function('document.querySelector("#file-health-state").textContent.includes("Scan local files: Complete")',timeout=30000)
        page.wait_for_selector('#file-health-results tbody tr')
        rows=page.locator('#file-health-results tbody tr').count()
        assert rows>1,rows
        page.select_option('#file-health-status','unverified')
        page.wait_for_function('document.querySelector("#file-health-status").value==="unverified"')
        page.wait_for_function('document.querySelector("#file-health-results tbody tr")!==null')
        page.locator('#file-health-results [data-file-health-sort="title"] button').click()
        page.wait_for_function('document.querySelector("#file-health-results th[data-file-health-sort=title]")?.getAttribute("aria-sort")==="ascending"')
        page.locator('#file-health-results th[data-file-health-sort="cloud_location"] button').click()
        page.wait_for_function('''() => document.querySelector(
          "#file-health-results th[data-file-health-sort=cloud_location]").getAttribute("aria-sort")==="ascending"''')
        cloud_presence=page.locator('#file-health-results th[data-result-sort="page"] button')
        assert cloud_presence.get_attribute('aria-label')=='Sort visible rows by Cloud presence'
        cloud_presence.click()
        assert page.locator('#file-health-results th[aria-sort="ascending"][data-result-sort="page"]').count()==1
        assert page.locator('#file-health-results th[data-result-server-order="ascending"][data-file-health-sort="cloud_location"]').count()==1
        assert page.locator('#file-health-results th button').count()==7
        assert 'source=' not in page.locator('#file-health-state').inner_text()
        page.screenshot(path=str(output/'file-health-explorer.png'))
        page.emulate_media(reduced_motion='reduce')
        page.set_viewport_size({'width':1440,'height':600})
        page.locator('#file-health-find').click()
        page.wait_for_function('''() => {
          const results=document.querySelector("#file-health-results");
          const top=results.getBoundingClientRect().top;
          return document.activeElement===results && top>=0 && top<innerHeight;
        }''')
        position=page.evaluate('''() => {
          window.scrollTo({top:320,behavior:'instant'});
          return window.scrollY;
        }''')
        assert position>0,position
        watch.reload(wait_until='domcontentloaded')
        page.wait_for_function('''position =>
          document.querySelector("#file-health-state").textContent.includes("Scan local files: Complete")
          && Math.abs(window.scrollY-position)<2
        ''',arg=position)
        page.set_viewport_size({'width':1440,'height':980})

        # Reusable column sorting works for any bounded result table.
        # These labels and counts are invented; no external files are read.
        page.evaluate('''() => {
          const fixture=document.createElement('div');fixture.id='synthetic-result-sort-fixture';
          fixture.innerHTML='<table><thead><tr><th>Title</th><th data-sort-type="number">Count</th></tr></thead>'+
            '<tbody><tr><td>Zulu</td><td>12</td></tr><tr><td>Alpha</td><td>3</td></tr><tr><td>Echo</td><td>8</td></tr>'+
            '<tr><td>Missing</td><td data-sort-value="">Unknown</td></tr></tbody></table>';
          document.querySelector('#view-file-health').append(fixture);
        }''')
        page.wait_for_selector('#synthetic-result-sort-fixture [data-sort-column="0"]')
        page.locator('#synthetic-result-sort-fixture [data-sort-column="0"]').click()
        assert page.locator('#synthetic-result-sort-fixture tbody tr td:first-child').all_inner_texts()==['Alpha','Echo','Missing','Zulu']
        page.locator('#synthetic-result-sort-fixture [data-sort-column="1"]').click()
        assert page.locator('#synthetic-result-sort-fixture tbody tr td:last-child').all_inner_texts()==['3','8','12','Unknown']
        page.locator('#synthetic-result-sort-fixture [data-sort-column="1"]').click()
        assert page.locator('#synthetic-result-sort-fixture tbody tr td:last-child').all_inner_texts()==['12','8','3','Unknown']
        assert page.locator('#synthetic-result-sort-fixture th[aria-sort="descending"]').count()==1
        page.evaluate("document.querySelector('#synthetic-result-sort-fixture').remove()")

        # A saved snapshot can check recovery evidence for its visible page.
        status=page.locator('#file-health-status')
        expect(status).to_have_value('unverified')
        visible_tracks=page.locator('#file-health-results tr[data-file-track]')
        expect(visible_tracks.first).to_be_visible()
        visible_ids=set(visible_tracks.evaluate_all('(rows) => rows.map(row => row.dataset.fileTrack)'))
        recovery_rows=page.locator('#file-health-recovery-results tr[data-recovery-track]')
        expect(recovery_rows).to_have_count(0)
        action=page.locator('#file-health-recovery-find')
        expect(action).to_be_enabled()
        # While the check waits behind another job, the status line shows the server's message as written.
        # That message names the other job, so it is not looked up in the translation catalogue.
        waiting_message='Waiting for: Checking local file health';first_poll=[True]
        def held(route):
            if route.request.method=='GET' and first_poll:
                first_poll.clear()
                route.fulfill(json={'id':route.request.url.rsplit('/',1)[-1],'status':'running','progress':0,'queued':True,
                                    'ahead':1,'waiting_for':'Checking local file health','message':waiting_message})
            else:route.continue_()
        page.route('**/api/tasks/*',held)
        action.click()
        expect(page.locator('#file-health-recovery-state')).to_have_text(waiting_message)
        expect(recovery_rows.first).to_be_visible()
        page.unroute('**/api/tasks/*',held)
        assert not first_poll and waiting_message not in page.evaluate('[...I18n.missing]')
        recovery_ids=set(recovery_rows.evaluate_all('(rows) => rows.map(row => row.dataset.recoveryTrack)'))
        assert recovery_ids and recovery_ids <= visible_ids,(recovery_ids,visible_ids)
        expect(page.locator('#file-health-recovery-state')).to_have_attribute('role','status')
        expect(page.locator('#file-health-recovery-advanced')).to_be_hidden()

        # Applying another status discards recovery results for the old page.
        status.select_option('missing')
        expect(visible_tracks).to_have_count(0)
        expect(recovery_rows).to_have_count(0)

        # MusicBrainz quick targets use saved tags/playlist membership only.
        # Changing target criteria invalidates the prior preview; it must
        # never silently authorize a different enrichment selection.
        # This isolated fixture has no connected personal library. Provide an
        # explicit synthetic current context; availability gating is tested
        # separately by check_recovery_queue_ui against empty and active contexts.
        page.route('**/api/lab/musicbrainz/context',lambda route:route.fulfill(json={
            'sources':[{'id':'synthetic:targets','kind':'workspace','label':'Synthetic target collection'}],
            'snapshots':[{'id':sid,'scope_key':'synthetic:targets','label':'Synthetic target collection','created':'2026-01-01T00:00:00Z'}]}))
        page.locator('.nav[data-view="musicbrainz"]').click()
        page.wait_for_selector('#musicbrainz-snapshot option[value="'+sid+'"]',state='attached')
        page.locator('.musicbrainz-source details summary').click()
        page.select_option('#musicbrainz-snapshot',sid)
        page.select_option('#lab-pilot-target','random')
        assert page.locator('#musicbrainz-target-value-label').is_hidden()
        assert 'seed' in page.locator('.musicbrainz-parameters').last.text_content().lower()
        page.select_option('#lab-pilot-target','missing_genre')
        # Changing the snapshot can refresh the shared library context.
        expect(page.locator('#lab-pilot-preview')).to_be_enabled()
        assert page.locator('#lab-pilot-start').is_disabled()
        page.select_option('#lab-pilot-target','genre')
        page.wait_for_selector('#lab-pilot-target-value option',state='attached')
        page.wait_for_function('document.querySelector("#lab-pilot-target-value").options.length>1')
        assert page.locator('#musicbrainz-target-value-label').is_visible()
        assert page.locator('#lab-pilot-start').is_disabled()

        assert not errors,errors
        return {'scanned_rows':rows,'global_filter':True,'global_sort':True,'scroll_after_apply_and_reload':True,
                'visible_rows_sort':True,'aria_sort':True,'visible_page_recovery':True,
                'quick_targets':True,'no_page_errors':True}
    finally:
        context.close()

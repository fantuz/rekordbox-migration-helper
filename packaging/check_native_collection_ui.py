"""Browser regressions using a tiny, invented native SQLite collection only."""
from ui_navigation import select_collection, open_collection_picker
from pathlib import Path
import json
from urllib.parse import parse_qs, urlsplit

from analyzer import analyze_folder
from test_discovery_history import native_fixture


def check_duplicate_size_filters(page, store):
    from playwright.sync_api import expect

    tracks = []
    for group, sizes, duration in (
        ('Stale path', [100000, 101024], 180),
        ('Five records', [100000, 100512, 100000, 100000, 100000], 190),
        ('Six records', [100000, 700000, 100000, 100000, 100000, 100000], 200),
        ('Outside duration', [100000, 101024], 60),
    ):
        for index, size in enumerate(sizes):
            recorded_path = f'/Synthetic/{group}/{0 if group in ("Stale path", "Outside duration") else index}.mp3'
            tracks.append({
                'id': f'{group}-{index}', 'title': group, 'artist': 'Synthetic',
                'current_path': recorded_path, 'duration': duration, 'size': size,
            })
    record = store.save_snapshot(
        {'schema': 1, 'scope_key': 'synthetic:review-size-filters', 'tracks': tracks,
         'playlists': [], 'source_kind': 'test', 'capabilities': {}},
        'Browser duplicate size fixture',
    )
    source = 'snapshot:' + record['id']
    page.evaluate('() => Journeys.load()')
    page.wait_for_selector(f'#journey-context-source option[value="{source}"]', state='attached')
    select_collection(page, '#journey-context-source', source)
    page.wait_for_function('source=>Journeys.context()?.source===source', arg=source)

    def duplicate_response(response, **query):
        url = urlsplit(response.url)
        args = parse_qs(url.query)
        return (response.ok and url.path == '/api/collection/duplicates'
                and args.get('source') == [source]
                and all(args.get(key) == [value] for key, value in query.items()))

    page.locator('.nav[data-view=statistics]').click()
    stale_button = page.locator('#stats-stale-paths')
    expect(stale_button).to_contain_text('2')
    page.locator('#stats-min').fill('2')
    page.locator('#stats-apply').click()
    expect(stale_button).to_contain_text('1')
    with page.expect_response(lambda response: duplicate_response(response, basis='stale_path', min='2')) as listing:
        stale_button.click()
    assert listing.value.json()['groups'] == 1
    review = page.locator('#view-review .native-collection')
    rows = review.locator('.native-table tbody tr')
    form = review.locator('.native-filter')
    expect(form.locator('select[name=mode]')).to_have_value('stale_path')
    expect(rows).to_have_count(1)
    expect(rows.locator('td.native-size-delta')).to_contain_text('1,024')
    rows.locator('[data-native-group]').click()
    expect(review.locator('.native-detail-size-delta')).to_contain_text('1,024')
    cards = review.locator('.native-compare-record')
    expect(cards).to_have_count(2)
    expect(cards.first).to_contain_text('100,000')
    expect(cards.last).to_contain_text('101,024')
    expect(review.locator('.native-save')).to_have_count(0)

    form.locator('select[name=mode]').select_option('metadata')
    with page.expect_response(lambda response: duplicate_response(response, basis='metadata')):
        form.get_by_role('button', name='Apply', exact=True).click()
    expect(rows).to_have_count(4)
    minimum_five = form.locator('[data-native-count="5"]')
    expect(minimum_five.locator('b')).to_have_text('2')
    with page.expect_response(lambda response: duplicate_response(response, basis='metadata', min_records='5')):
        minimum_five.click()
    expect(minimum_five).to_have_attribute('aria-pressed', 'true')
    expect(rows).to_have_count(2)
    expect(rows.locator('td strong')).to_have_text(['Six records', 'Five records'])

    advanced = form.locator('.native-review-more')
    if not advanced.evaluate('node=>node.open'):
        advanced.locator('summary').click()
    form.locator('select[name=size_choice]').select_option('small_bytes')
    with page.expect_response(lambda response: duplicate_response(
        response, basis='metadata', min_records='5', size_delta_mode='within_bytes', size_delta_limit='4096'
    )):
        form.get_by_role('button', name='Apply', exact=True).click()
    expect(rows.locator('td strong')).to_have_text(['Five records'])
    expect(minimum_five.locator('b')).to_have_text('1')
    form.locator('select[name=size_choice]').select_option('custom_bytes')
    form.locator('input[name=custom_size]').fill('256')
    with page.expect_response(lambda response: duplicate_response(
        response, basis='metadata', min_records='5', size_delta_mode='within_bytes', size_delta_limit='256'
    )):
        form.get_by_role('button', name='Apply', exact=True).click()
    expect(review.locator('.native-result-count')).to_contain_text('0 candidate groups')


def check_native_collection_ui(browser, base, data, output, root):
    from playwright.sync_api import expect

    folder = root / 'native-fixture'
    folder.mkdir()
    original = folder / 'master.db'
    with native_fixture(original) as db:
        db.execute("INSERT INTO djmdContent VALUES('copy','Track A','/Music/a.mp3','artist',243,'2023-03-01',0)")
        db.executescript("""CREATE TABLE djmdPlaylist(ID TEXT,Name TEXT,Attribute INTEGER);
            ALTER TABLE djmdContent ADD COLUMN ISRC TEXT;
            UPDATE djmdContent SET ISRC='US-ABC-24-00123' WHERE ID='a';
            UPDATE djmdContent SET ISRC='USABC2400123' WHERE ID='copy';
            CREATE TABLE djmdSongPlaylist(ID TEXT,PlaylistID TEXT,ContentID TEXT,TrackNo INTEGER);
            INSERT INTO djmdPlaylist VALUES('p','Synthetic set',0),('q','Related set',0);
            INSERT INTO djmdSongPlaylist VALUES('1','p','a',1),('2','p','b',2),('3','p','a',3),('4','q','b',1),('5','q','a',2);""")
    db.close()
    before = original.read_bytes()
    identity = 'e' * 32
    analyze_folder(original, data / 'analyzers' / identity, lambda *_: None)
    context = browser.new_context(locale='en-US', viewport={'width':1715, 'height':1000})
    context.add_init_script("localStorage.setItem('library-workbench.language.v1','en')")
    page = context.new_page()
    errors = []
    failures = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.on('response', lambda r: failures.append(r.status) if '/api/' in r.url and r.status >= 400 else None)
    try:
        page.goto(base, wait_until='networkidle')
        open_collection_picker(page,'#journey-context-source')
        select_collection(page,'#journey-context-source', 'capture:' + identity)
        page.wait_for_function('(id)=>window.Journeys.context()?.source==="capture:"+id', arg=identity)
        assert page.locator('#session-cleanup-note').inner_text() == 'Analysis copies are temporary. Originals stay unchanged.'
        assert page.locator('#session-cleanup-note summary').count() == 0
        action = page.locator('[data-journey-context-capture]')
        assert action.evaluate('(e)=>getComputedStyle(e).borderStyle') == 'solid'
        for width in (1715, 768, 390):
            page.set_viewport_size({'width':width, 'height':1000})
            open_collection_picker(page,'#journey-context-source')
            label = page.locator('.journey-context-row>label>span').bounding_box()
            select = page.locator('#journey-context-source').bounding_box()
            assert select['x'] >= label['x'] + label['width'] + 8 or select['y'] >= label['y'] + label['height'] + 8
        page.locator('#journey-context-source').press('Escape')
        page.set_viewport_size({'width':1715, 'height':1000})
        page.locator('.nav[data-view=intelligence]').click()
        page.wait_for_function('(id)=>document.querySelector("#intelligence-source").value==="capture:"+id',arg=identity)
        page.wait_for_selector('#intelligence-playlist option[value="p"]',state='attached')
        assert page.locator('#intelligence-duplicates').is_disabled()
        page.select_option('#intelligence-playlist','p');page.locator('#intelligence-contents').click()
        page.wait_for_function('document.querySelectorAll("#intelligence-results tbody tr").length===3')
        page.locator('#intelligence-playlists').click()
        page.wait_for_function('document.querySelector("#intelligence-results").textContent.includes("Related set")')
        page.select_option('#intelligence-history','h');page.locator('#intelligence-session').click()
        page.wait_for_function('document.querySelectorAll("#intelligence-results tbody tr").length===5')
        page.locator('#intelligence-save').click();page.wait_for_selector('#intelligence-download',state='visible')
        assert page.context.request.get(base+page.locator('#intelligence-download').get_attribute('href')).ok
        # Remove this temporary test report so the later archive test has no dependency blocker.
        saved=page.locator('#intelligence-download').get_attribute('href').split('/')[4]
        from workbench_store import Store
        with Store(data/'workbench-sidecar.sqlite3').connection() as db:
            db.execute('DELETE FROM report_rows WHERE report_id=?',(saved,));db.execute('DELETE FROM reports WHERE id=?',(saved,))
        page.select_option('#intelligence-lens','all');page.locator('#intelligence-lenses').click()
        page.wait_for_function('document.querySelectorAll("#intelligence-results tbody tr").length===3')
        page.screenshot(path=str(output/'native-library-intelligence.png'))
        page.locator('.nav[data-view=statistics]').click()
        page.wait_for_selector('#stats-cards .stat-card')
        page.wait_for_function("document.querySelector('#stats-cards .stat-card strong').textContent==='3'")
        assert page.locator('#stats-cohort').is_disabled()
        page.locator('.nav[data-view=review]').click()
        page.wait_for_selector('[data-native-group]')
        page.locator('[data-native-group]').first.click()
        page.wait_for_selector('.native-detail .native-compare-record')
        assert page.locator('.native-detail .native-compare-record').count() == 2
        page.wait_for_selector('.native-file-summary .file-status-unverified')
        assert page.locator('.native-detail .native-file-status .file-status-unverified').count() == 2
        page.select_option('.native-file-filter','playable')
        assert page.locator('.native-detail .native-compare-record:visible').count() == 0
        page.select_option('.native-file-filter','all')
        assert page.locator('.native-detail .native-compare-record:visible').count() == 2
        # An explicit file check still bypasses the persistent evidence cache.
        with page.expect_request(
            lambda request: request.url.endswith('/api/playback/availability')
            and request.method == 'POST'
            and isinstance(request.post_data_json, dict)
            and request.post_data_json.get('refresh') is True,
            timeout=10000
        ):
            page.locator('.native-file-refresh').click()
        page.wait_for_function('!document.querySelector(".native-file-refresh").disabled')
        assert page.locator('.native-file-summary .file-status-unverified').count() == 1
        page.select_option('.native-status', 'keep_separate')
        page.locator('.native-save').click()
        # Saving refreshes the inspector and moves focus back to its heading.
        expect(page.locator('#toast')).to_contain_text('Review saved locally')
        review_form = page.locator('#view-review .native-filter')
        review_form.locator('select[name=mode]').select_option('isrc')
        review_form.locator('.native-review-more summary').click()
        review_form.locator('select[name=criterion]').select_option('duration_close')
        review_form.get_by_role('button', name='Apply', exact=True).click()
        page.wait_for_function('document.querySelector("#view-review .native-result-count")?.textContent.includes("0 candidate groups")')
        review_form.locator('select[name=criterion]').select_option('duration_differs')
        review_form.locator('select[name=review_status]').select_option('unreviewed')
        review_form.get_by_role('button', name='Apply', exact=True).click()
        page.locator('[data-native-group]').click()
        page.wait_for_selector('.native-compare-record')
        assert page.locator('.native-compare-record').count() == 2
        assert 'US-ABC-24-00123' in page.locator('.native-compare-record').first.inner_text()
        page.select_option('.native-status', 'keep_separate')
        page.locator('.native-save').click()
        page.wait_for_function('document.querySelector("#view-review .native-result-count")?.textContent.includes("0 candidate groups")')
        review_form.locator('select[name=mode]').select_option('path')
        review_form.locator('select[name=criterion]').select_option('')
        review_form.locator('select[name=review_status]').select_option('')
        review_form.get_by_role('button', name='Apply', exact=True).click()
        page.wait_for_selector('[data-native-group]')
        page.locator('.nav[data-view=reference]').click()
        page.wait_for_selector('#view-reference .native-table tbody tr')
        assert page.locator('#view-reference .native-table tbody tr').count() == 3
        assert page.locator('#reference-form').is_hidden()
        page.locator('.nav[data-view=history]').click()
        page.wait_for_selector('[data-history-id="h"]')
        page.locator('[data-history-id="h"]').click()
        page.wait_for_selector('#history-tracks tbody tr')
        assert page.locator('#history-tracks tbody tr').count() == 5
        page.screenshot(path=str(output / 'native-collection-context.png'))
        # Explicit snapshot action captures the chosen source and updates the shared context.
        open_collection_picker(page,'[data-journey-context-capture]')
        action.click()
        page.wait_for_selector('#preparation-dialog[open]')
        assert not page.locator('#preparation-scan').is_checked()
        page.locator('#preparation-form button[type="submit"]').click()
        page.wait_for_function('Boolean(window.Journeys.context()?.snapshot)')
        assert page.locator('[data-journey-context-capture]').count() == 0
        page.locator('.nav[data-view=investigations]').click()
        page.wait_for_selector('[data-investigation="captures"]')
        page.locator('[data-investigation="captures"][value="captures:' + identity + '"]').check()
        page.locator('#investigations-preview').click()
        page.wait_for_selector('#investigations-confirm')
        page.locator('#investigations-confirm').click()
        page.wait_for_selector('[data-restore-investigations]')
        assert page.locator('[data-investigation="captures"][value="captures:' + identity + '"]').count() == 0
        page.locator('[data-restore-investigations]').first.click()
        page.wait_for_selector('[data-investigation="captures"][value="captures:' + identity + '"]')
        page.screenshot(path=str(output / 'saved-investigations.png'))
        from check_review_workspace_ui import check_review_workspace_ui
        review_workspace=check_review_workspace_ui(browser,base,'capture:'+identity,output)
        assert original.read_bytes() == before

        # A second disposable collection checks that native column headers
        # reorder ALL groups, rather than only the first 50 visible rows.
        many = []
        for i in range(60):
            for sibling in range(2):
                many.append({'id': f'sort-{i:03}-{sibling}', 'title': f'Sort {59-i:03}',
                             'artist': 'Synthetic', 'current_path': f'/Synthetic/{i:03}.mp3',
                             'duration': 120 + sibling,
                             'tonality': ('8A', 'A minor')[sibling] if i == 0 else ('C' if i == 1 else '')})
        sorted_snapshot = Store(data/'workbench-sidecar.sqlite3').save_snapshot(
            {'schema':1, 'scope_key':'synthetic:native-global-sort', 'tracks': many,
             'playlists': [], 'source_kind': 'test', 'capabilities': {}}, 'Browser sort fixture')
        # Refresh the collection selector without reloading the whole page:
        # the saved fixture is created while the SPA is already open.
        page.evaluate('() => Journeys.load()')
        page.wait_for_selector('#journey-context-source option[value="snapshot:' + sorted_snapshot['id'] + '"]',state='attached')
        select_collection(page,'#journey-context-source', 'snapshot:' + sorted_snapshot['id'])
        page.wait_for_function('(id)=>window.Journeys.context()?.source==="snapshot:"+id',arg=sorted_snapshot['id'])
        page.locator('.nav[data-view=review]').click()
        page.wait_for_function('document.querySelectorAll("#view-review .native-collection .native-table tbody tr").length===50')
        page.locator('#view-review .native-collection [data-native-sort="title"]').click()
        page.wait_for_function('document.querySelector("#view-review .native-collection th[aria-sort=ascending] [data-native-sort=title]")!==null')
        assert page.locator('#view-review .native-collection .native-table tbody tr td:first-child strong').first.inner_text() == 'Sort 000'
        assert page.locator('#view-review .native-collection [data-native-sort]').count() == 5
        assert page.locator('#view-review .native-collection [data-sort-column]').count() == 0
        assert '1–50' in page.locator('#view-review .native-collection .native-page-range').inner_text()
        page.locator('#view-review .native-collection [data-native-next="review"]').click()
        page.wait_for_function('document.querySelector("#view-review .native-collection .native-page-range")?.textContent.includes("51")')
        assert page.locator('#view-review .native-collection .native-table tbody tr td:first-child strong').first.inner_text() == 'Sort 050'
        page.locator('#view-review .native-collection [data-native-sort="title"]').click()
        page.wait_for_function('document.querySelector("#view-review .native-collection th[aria-sort=descending] [data-native-sort=title]")!==null')
        assert page.locator('#view-review .native-collection .native-table tbody tr td:first-child strong').first.inner_text() == 'Sort 059'
        page.locator('.nav[data-view=reference]').click()
        page.wait_for_selector('#view-reference .native-collection [data-native-sort=current_path]')
        page.locator('#view-reference .native-collection [data-native-sort=current_path]').click()
        page.wait_for_function('document.querySelector("#view-reference .native-collection th[aria-sort=ascending] [data-native-sort=current_path]")!==null')
        references = page.locator('#view-reference .reference-browser')
        assert references.locator('th [data-native-sort]').count() == 6
        references.locator('select[name=group_by]').select_option('folder')
        references.get_by_role('button', name='Apply', exact=True).click()
        page.wait_for_function('document.querySelector("[data-reference-group]")?.textContent.includes("/Synthetic · 120")')
        key_filter = references.get_by_label('Quick key filter')
        assert key_filter.locator('option[value="key:9:minor"]').inner_text() == 'Am · 2'
        key_filter.select_option('key:9:minor')
        page.wait_for_function('''() =>
          [...document.querySelectorAll("#view-reference td.reference-key")].map(cell=>cell.textContent).join(",")==="Am,Am"
        ''')
        references.get_by_label('Key notation').select_option('camelot')
        page.wait_for_function('''() =>
          [...document.querySelectorAll("#view-reference td.reference-key")].map(cell=>cell.textContent).join(",")==="8A,8A"
            && document.querySelector("#reference-key-filter").value==="key:9:minor"
            && document.querySelector('#reference-key-filter option[value="key:9:minor"]').textContent==="8A · 2"
        ''')
        badge = references.locator('td.reference-key [data-key-wheel="8"]').first
        assert badge.evaluate('node=>Number(getComputedStyle(node).fontWeight)>=600')
        key_filter.select_option('')
        page.wait_for_function('document.querySelector("[data-reference-group]")?.textContent.includes("/Synthetic · 120")')
        references.get_by_label('Quick search').fill('key:Am')
        references.get_by_label('Quick search').press('Enter')
        page.wait_for_function('''() =>
          document.querySelector("#reference-key-filter").value==="key:9:minor"
          && document.querySelector("#reference-filters [name=query]").value===""
          && document.querySelectorAll("#view-reference [data-reference-track]").length===2
        ''')
        key_filter.select_option('')
        page.wait_for_function('document.querySelector("[data-reference-group]")?.textContent.includes("/Synthetic · 120")')
        references.get_by_label('Quick search').fill('Sort 059')
        references.locator('[data-reference-mode=shared_path]').click()
        page.wait_for_function('document.querySelectorAll("#view-reference [data-reference-track]").length===2')
        assert references.locator('[data-reference-group]').inner_text().strip() == '/Synthetic · 2 tracks'
        assert references.locator('[data-reference-mode=shared_path]').get_attribute('aria-pressed') == 'true'
        search = references.get_by_label('Quick search')
        search.fill('Sort 058')
        search.evaluate('field=>field.setSelectionRange(4,4)')
        search.press('Enter')
        page.wait_for_function('''() => {
          const field=document.querySelector("#reference-filters [name=query]");
          return document.querySelector("#view-reference [data-reference-track] strong")?.textContent==="Sort 058"
            && document.activeElement===field && field.selectionStart===4;
        }''')
        references.get_by_role('button', name='File health', exact=True).click()
        page.wait_for_function('(id)=>document.querySelector("#file-health-source")?.value==="snapshot:"+id',arg=sorted_snapshot['id'])
        check_duplicate_size_filters(page, Store(data/'workbench-sidecar.sqlite3'))
        assert not errors, errors
        assert not failures, failures
        return {'direct_intelligence':True,'native_statistics':True, 'candidate_review':True, 'recorded_references':True,
                'direct_history':True, 'snapshot_action':True, 'archive_restore':True,
                'context_spacing':True, 'source_unchanged':True, 'synthetic':True,'review_workspace':review_workspace,
                'duplicate_size_filters':True}
    finally:
        context.close()

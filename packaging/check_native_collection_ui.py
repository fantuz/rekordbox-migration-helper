"""Browser regressions using a tiny, invented native SQLite collection only."""
from ui_navigation import select_collection, open_collection_picker
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import parse_qs, urlsplit
import csv
import wave

from analyzer import analyze_folder
from test_discovery_history import native_fixture


def check_duplicate_advice_ui(browser, base, store):
    from playwright.sync_api import expect

    media = TemporaryDirectory()
    audio_paths = tuple(Path(media.name) / name for name in ('one.wav', 'two.wav'))
    with wave.open(str(audio_paths[0]), 'wb') as audio:
        audio.setparams((1, 2, 8000, 0, 'NONE', 'not compressed'))
        audio.writeframes(b'\x00\x01' * 100)
    audio_paths[1].write_bytes(audio_paths[0].read_bytes())
    tracks = []
    for key, title, paths, sizes, durations in (
        ('same', 'Identical paths', ('/Synthetic/same.mp3', '/Synthetic/same.mp3'), (100000, 100000), (180, 180)),
        ('normalized', 'Normalized paths', ('C:/Synthetic/name.mp3', 'file:///c:/Synthetic/name.mp3'),
         (100000, 100000), (180, 180)),
        ('tags', 'Close duration', tuple(str(path) for path in audio_paths), (100000, 100000), (180, 181)),
        ('limited', 'Unknown duration', ('/Synthetic/third.mp3', '/Synthetic/fourth.mp3'), (None, None), (None, None)),
        ('conflict', 'Conflicting sizes', ('/Synthetic/changed.mp3', '/Synthetic/changed.mp3'),
         (100000, 101024), (180, 180)),
    ):
        for index, path in enumerate(paths):
            tracks.append({
                'id': f'{key}-{index}', 'title': title, 'artist': 'Synthetic', 'current_path': path,
                'size': sizes[index], 'duration': durations[index],
            })
    tracks[0].update(manual_cues=2, auto_cues=0, rating=0, play_count=0)
    tracks[1].update(manual_cues=0, auto_cues=10, rating=5, play_count=20)
    fixture = {
        'schema': 1, 'scope_key': 'synthetic:duplicate-advice', 'source_kind': 'test',
        'tracks': tracks, 'capabilities': {'playlist_membership': True},
        'playlists': [{'id': 'fixture-playlist', 'name': 'Synthetic set', 'tracks': ['same-0']}],
    }
    identity = store.save_snapshot(fixture, 'Browser duplicate advice fixture')['id']
    source = 'snapshot:' + identity
    context = browser.new_context(locale='en-US', viewport={'width': 1715, 'height': 1000})
    context.add_init_script("localStorage.setItem('library-workbench.language.v1','en')")
    page = context.new_page()
    facets = []
    comparisons = []
    pending = set()
    released = False

    def request_args(url):
        parsed = urlsplit(url)
        return parsed.path, parse_qs(parsed.query)

    def record_request(request):
        path, args = request_args(request.url)
        if path == '/api/collection/duplicate-facets' and args.get('source') == [source]:
            facets.append(request)

    def duplicate_response(response, **expected):
        path, args = request_args(response.url)
        return (response.ok and path == '/api/collection/duplicates' and args.get('source') == [source]
                and all(args.get(key) == [value] for key, value in expected.items()))

    def verify_bytes(route):
        comparisons.append(route.request.post_data_json)
        response = route.fetch()
        assert response.ok, response.text()
        pending.add(response.json()['job'])
        route.fulfill(response=response)

    def show_running_status(route):
        identity = urlsplit(route.request.url).path.rsplit('/', 1)[-1]
        if identity in pending and not released:
            route.fulfill(json={'status': 'running', 'progress': 51,
                                'message': 'Reading local audio for SHA-256 comparison'})
            return
        route.continue_()

    page.route('**/api/collection/duplicates/*/verify-bytes?*', verify_bytes)
    page.route('**/api/tasks/*', show_running_status)
    page.on('request', record_request)
    try:
        page.goto(base, wait_until='networkidle')
        select_collection(page, '#journey-context-source', source)
        page.wait_for_function('source=>Journeys.context()?.source===source', arg=source)
        page.locator('.nav[data-view=review]').click()
        review = page.locator('#view-review .native-collection')
        form = review.locator('.native-filter')
        mode = form.locator('select[name=mode]')
        expect(mode).to_have_value('path')
        expect(mode).to_have_attribute('title', 'Same recorded path is used first. Workbench remembers your choice in this tab. Counts cover the selected collection before review filters.')
        expect(mode.locator('option[value=path]')).to_have_text('Same recorded path · 2')
        expect(mode.locator('option[value=metadata]')).to_have_text('Same artist and title · 5')
        assert len(facets) == 1
        presets = review.locator('.native-duplicate-presets')
        expect(presets.locator('button')).to_have_count(4)
        expect(presets.locator('[data-native-preset=stale_path] [data-native-preset-count]')).to_have_text('1')
        expect(presets.locator('[data-native-preset=relative_path]')).to_have_attribute(
            'title', 'Group records with the same relative folder and filename under at least two recorded roots.'
        )
        mode.select_option('metadata')
        with page.expect_response(lambda response: duplicate_response(response, basis='metadata')):
            form.get_by_role('button', name='Apply', exact=True).click()
        expect(mode.locator('option[value=metadata]')).to_have_text('Same artist and title · 5')
        assert len(facets) == 1

        rows = review.locator('.native-table tbody tr')
        with page.expect_response(lambda response: duplicate_response(
            response, basis='metadata', sort='confidence_tier', direction='asc'
        )):
            review.locator('[data-native-sort=confidence_tier]').click()
        expect(rows.locator('td.native-confidence')).to_have_text([
            'Same path', 'Path and size', 'Tags and duration', 'Limited evidence', 'Conflicting evidence',
        ])
        expect(rows.last.locator('.native-confidence .native-confidence-label')).to_have_attribute(
            'title', 'Recorded sizes differ'
        )
        rows.first.locator('[data-native-group]').click()
        keeper = review.locator('.native-keeper-summary')
        expect(keeper).to_contain_text('Manual cues gave this record priority.')
        expect(keeper).to_contain_text('Keeper suggestions are advisory.')
        track = review.locator('.native-compare-record[data-file-track="same-0"]')
        expect(track.locator('.native-keeper-badge')).to_have_text('Suggested keeper')
        expect(track.locator('dl div').filter(has_text='Keeper score').locator('dd')).to_have_text('104')
        expect(track.locator('dl div').filter(has_text='Playlist membership').locator('dd')).to_have_text('1')
        track.locator('.native-keeper-playlists summary').click()
        expect(track.locator('.native-keeper-playlists li')).to_have_text('Synthetic set')
        expect(track.locator('dl div').filter(has_text='Saved file accessibility').locator('dd')).to_have_text('Not checked')

        # Read only the invented files, preserve the group's original tier,
        # and reopen detail to exercise persisted evidence rather than DOM state.
        assert not comparisons
        matching = rows.filter(has_text='Close duration')
        matching.locator('[data-native-group]').click()
        compare = review.locator('.native-audio-hash')
        expect(compare).to_contain_text('Equal audio files can have different cues, ratings and playlists.')
        budget = compare.locator('[data-native-byte-budget]')
        # Keep older presets and a small explicit override, while bounding the new default.
        expect(budget).to_have_value('4096')
        assert budget.locator('option').evaluate_all('options => options.map(option => option.value)') == [
            '64', '256', '1024', '4096', '8192',
        ]
        budget.select_option('64')
        compare.get_by_role('button',name='Compare audio bytes').click()
        expect(compare.locator('progress')).to_have_attribute('value', '51')
        expect(compare.locator('progress')).to_be_visible()
        released = True
        expect(compare.locator('[data-native-byte-status]')).to_contain_text('Byte-identical when checked')
        expect(matching.locator('td.native-confidence [data-native-byte-badge]')).to_have_text('Byte-identical when checked')
        expect(matching.locator('td.native-confidence')).to_contain_text('Tags and duration')
        assert comparisons == [{'budget_mib': 64}]
        rows.first.locator('[data-native-group]').click()
        matching.locator('[data-native-group]').click()
        expect(compare.locator('[data-native-byte-status]')).to_contain_text('Byte-identical when checked')
        assert len(comparisons) == 1

        advanced = form.locator('.native-review-more')
        if not advanced.evaluate('node=>node.open'):
            advanced.locator('summary').click()
        form.locator('select[name=confidence]').select_option('conflicting')
        with page.expect_response(lambda response: duplicate_response(response, basis='metadata', confidence='conflicting')):
            form.get_by_role('button', name='Apply', exact=True).click()
        expect(rows.locator('td.native-confidence')).to_have_text(['Conflicting evidence'])
        page.set_viewport_size({'width': 390, 'height': 844})
        expect(rows.locator('td.native-confidence')).to_be_hidden()
        expect(rows.locator('.native-confidence-inline')).to_have_text('Conflicting evidence', use_inner_text=True)
        expect(rows.locator('.native-confidence-inline')).to_be_visible()
        expect(presets).to_be_visible()
        assert presets.locator('button').evaluate_all('nodes=>nodes.every(node=>node.scrollWidth<=node.clientWidth+1)')
        assert page.evaluate('document.documentElement.scrollWidth<=innerWidth+1')

        page.set_viewport_size({'width': 1715, 'height': 1000})
        page.reload(wait_until='networkidle')
        expect(mode).to_have_value('metadata')
        expect(form.locator('select[name=confidence]')).to_have_value('conflicting')
        expect(rows).to_have_count(1)
        expect(review.locator('[data-review-missing-artists]')).to_be_visible()
        if not advanced.evaluate('node=>node.open'):
            advanced.locator('summary').click()
        form.locator('select[name=confidence]').select_option('')
        with page.expect_response(lambda response: duplicate_response(response, basis='metadata')):
            form.get_by_role('button', name='Apply', exact=True).click()
        expect(rows).to_have_count(5)
        if not advanced.evaluate('node=>node.open'):
            advanced.locator('summary').click()
        status = form.locator('select[name=review_status]')
        status.select_option('candidate')
        expect(presets.locator('[data-native-preset-count]')).to_have_text(['0'] * 4)
        for preset, expected in (
            ('relative_path', {'basis': 'relative_path', 'min_roots': '2'}),
            ('stale_path', {'basis': 'stale_path', 'criterion': 'size_differs'}),
            ('missing_artist', {'basis': 'path', 'flag': 'missing_artist'}),
            ('usb_export', {'basis': 'usb_export'}),
        ):
            chip = presets.locator(f'[data-native-preset={preset}]')
            with page.expect_response(lambda response: duplicate_response(response, review_status='candidate', **expected)):
                chip.click()
            expect(chip).to_have_attribute('aria-pressed', 'true')
            expect(status).to_have_value('candidate')
            expect(rows).to_have_count(0)
    finally:
        context.close()
        media.cleanup()


def check_quality_upgrades_ui(browser, base, store, output):
    """Collection statistics lists low-bitrate tracks in frequent use for the selected collection."""
    from playwright.sync_api import expect
    from localization import catalogues

    hostile = '</script><img src=x onerror="window.upgradeExecuted=1">'
    # Titles and artists of ordinary length: a squeezed Track column would break them every few characters.
    mix, artist = ' (Extended Synthetic Club Mix)', 'Synthetic Artist feat. Invented Singer'
    tracks = [{'id': f'upgrade-{index:02}', 'title': f'Upgrade {index:02}' + mix, 'artist': artist, 'format': 'MP3',
               'bitrate': 128, 'play_count': 200 - index, 'rating': index % 6, 'playlists': ['Synthetic set'],
               'current_path': f'/Synthetic/upgrade-{index:02}.mp3'} for index in range(55)]
    tracks[0].update(title=hostile, artist='=1+1', playlists=['Synthetic set', 'Second set'])
    tracks.extend([
        {'id': 'lossless', 'title': 'Lossless', 'artist': 'Synthetic', 'format': 'FLAC', 'bitrate': None, 'play_count': 999},
        {'id': 'unjudged', 'title': 'No bitrate', 'artist': 'Synthetic', 'format': 'MP3', 'bitrate': None, 'play_count': 999},
        {'id': 'good', 'title': 'High bitrate', 'artist': 'Synthetic', 'format': 'MP3', 'bitrate': 320, 'play_count': 999},
        {'id': 'rare', 'title': 'Rarely played', 'artist': 'Synthetic', 'format': '', 'bitrate': 96, 'play_count': 2,
         'rating': None},
    ])

    def save(scope, records, label):
        return 'snapshot:' + store.save_snapshot(
            {'schema': 1, 'scope_key': 'synthetic:' + scope, 'source_kind': 'test', 'tracks': records,
             'playlists': [], 'capabilities': {}}, label)['id']

    source = save('quality-upgrades', tracks, 'Browser quality upgrade fixture')
    other = save('quality-upgrades-other', [dict(tracks[1], id='only', title='Only candidate')],
                 'Browser quality upgrade second fixture')
    context = browser.new_context(locale='en-US', viewport={'width': 1440, 'height': 1000})
    context.add_init_script("localStorage.setItem('library-workbench.language.v1','en')")
    page = context.new_page()
    errors = []
    failures = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.on('response', lambda r: failures.append((r.url, r.status)) if '/api/' in r.url and r.status >= 400 else None)

    def listing(response, **expected):
        parsed = urlsplit(response.url)
        args = parse_qs(parsed.query)
        return (response.ok and parsed.path == '/api/collection/quality-upgrades'
                and all(args.get(key) == [value] for key, value in expected.items()))

    try:
        page.goto(base, wait_until='networkidle')
        select_collection(page, '#journey-context-source', source)
        page.wait_for_function('source=>Journeys.context()?.source===source', arg=source)
        # Both requests decode the whole collection, so the list is requested once the statistics have arrived.
        order = []
        watched = {'/api/collection/statistics': 'statistics', '/api/collection/quality-upgrades': 'upgrades'}
        page.on('request', lambda r: order.append(('request', watched.get(urlsplit(r.url).path))))
        page.on('response', lambda r: order.append(('response', watched.get(urlsplit(r.url).path))))
        with page.expect_response(lambda response: urlsplit(response.url).path == '/api/collection/statistics'):
            with page.expect_response(lambda response: listing(response, source=source, max_bitrate='256', min_plays='10')):
                page.locator('.nav[data-view=statistics]').click()
        order = [event for event in order if event[1]]
        assert order.index(('response', 'statistics')) < order.index(('request', 'upgrades')), order
        section = page.locator('#stats-upgrades')
        expect(section).to_be_visible()
        expect(section.locator('h3')).to_have_text('Quality upgrade candidates')
        expect(section.locator('thead th')).to_have_text(['Track', 'Format', 'Bitrate', 'Plays', 'Rating', 'Playlists'])
        # The ranking covers every page, so the table offers no sorting of the visible rows alone.
        assert section.locator('[data-sort-column]').count() == 0
        rows = section.locator('tbody tr')
        expect(rows).to_have_count(50)
        # Saved tags are shown as text: markup in a title is neither parsed nor run.
        expect(rows.first.locator('td')).to_have_text([hostile + '=1+1', 'MP3', '128 kbps', '200', '0', '2'])
        assert section.locator('img').count() == 0
        assert page.evaluate('window.upgradeExecuted') is None
        counts = section.locator('[data-upgrade-counts]')
        expect(counts).to_have_text(
            'Tracks considered: 59 · lossless, skipped: 1 · no recorded bitrate, not judged: 1')
        pages = section.locator('.native-page-range')
        expect(pages).to_have_text('1–50 of 55 results')

        # The section stays compact at every width. It follows the charts instead of pushing them down, its
        # fifty rows scroll inside a bounded table, and the Track column keeps a readable width while the
        # other columns are reached by scrolling the table sideways, not the page.
        region = section.locator('.native-table')
        measure = '''() => {
          const section = document.querySelector('#stats-upgrades'), charts = document.querySelector('.statistics-chart-grid');
          const region = section.querySelector('.native-table'), heading = section.querySelector('thead th');
          const rows = [...section.querySelectorAll('tbody tr')].map(row => row.getBoundingClientRect().height);
          return {follows: Boolean(charts.compareDocumentPosition(section) & Node.DOCUMENT_POSITION_FOLLOWING),
            section: section.getBoundingClientRect().height, region: region.getBoundingClientRect().height,
            scrolls: region.scrollHeight > region.clientHeight + 1, sideways: region.scrollWidth > region.clientWidth + 1,
            stop: region.getAttribute('tabindex') === '0', track: heading.getBoundingClientRect().width,
            row: Math.max(...rows), page: document.documentElement.scrollWidth, width: innerWidth, height: innerHeight};
        }'''
        # Keyboard scrolling is animated. A key pressed during the animation, or in the frame in which it ends,
        # can be dropped (seen in WebKit and Chromium), so the next key waits until the position has stopped changing.
        scroll_rest = '''() => new Promise(resolve => {
          const node = document.querySelector("#stats-upgrades .native-table");
          let last = node.scrollTop, calm = 0;
          const tick = () => {
            if (node.scrollTop === last) calm += 1; else { last = node.scrollTop; calm = 0; }
            if (calm >= 12) resolve(last); else requestAnimationFrame(tick);
          };
          requestAnimationFrame(tick);
        })'''
        for width, height in ((1440, 1000), (768, 1024), (390, 844)):
            page.set_viewport_size({'width': width, 'height': height})
            page.wait_for_function('width=>innerWidth===width', arg=width)
            layout = page.evaluate(measure)
            assert layout['follows'], layout
            assert layout['scrolls'] and layout['region'] <= .62 * height, layout
            assert layout['section'] <= 1.5 * height, layout
            assert layout['track'] >= 200 and layout['row'] <= 100, layout
            assert layout['page'] <= layout['width'] + 1, layout
            assert layout['sideways'] == (width < 1440), layout
            # A table that scrolls is in the tab order and carries the section's name; the keyboard scrolls it.
            page.wait_for_function('document.querySelector("#stats-upgrades .native-table").tabIndex===0')
            assert region.get_attribute('aria-labelledby') == 'stats-upgrades-title', width
            region.focus()
            # A reader scrolls a table they can see. After the window changed size the focused table can lie
            # outside it, and Firefox ignores scroll keys for a focused box that is out of view.
            region.scroll_into_view_if_needed()
            page.keyboard.press('End')
            page.wait_for_function('document.querySelector("#stats-upgrades .native-table").scrollTop>0')
            bottom = page.evaluate(scroll_rest)
            assert region.evaluate('node => node.scrollTop + node.clientHeight >= node.scrollHeight - 2'), (width, bottom)
            # The column headings stay in view above the scrolled rows.
            assert region.evaluate('''node => Math.abs(node.querySelector("thead th").getBoundingClientRect().top
                - node.getBoundingClientRect().top) <= 2'''), width
            page.keyboard.press('Home')
            page.wait_for_function('from => document.querySelector("#stats-upgrades .native-table").scrollTop < from',
                                   arg=bottom)
            assert page.evaluate(scroll_rest) == 0, width
        section.scroll_into_view_if_needed()
        section.screenshot(path=str(output / 'quality-upgrade-candidates-390.png'))
        page.set_viewport_size({'width': 1440, 'height': 1000})
        page.wait_for_function('innerWidth===1440')
        # Updating the counters above requests the list again. An unchanged page is left as it is, so the
        # table keeps its scroll position.
        region.evaluate('node=>{node.scrollTop=120;node.dataset.kept="1";}')
        with page.expect_response(lambda response: listing(response, source=source, offset='0')):
            page.locator('#stats-apply').click()
        page.wait_for_function('!document.querySelector("#stats-upgrade-results").hasAttribute("aria-busy")')
        assert region.evaluate('node=>node.dataset.kept==="1"&&node.scrollTop===120')
        region.evaluate('node=>{node.scrollTop=0;}')
        previous = section.get_by_role('button', name='Previous', exact=True)
        following = section.get_by_role('button', name='Next', exact=True)
        expect(previous).to_be_disabled()
        with page.expect_response(lambda response: listing(response, offset='50')):
            following.click()
        expect(pages).to_have_text('51–55 of 55 results')
        expect(rows).to_have_count(5)
        expect(rows.last.locator('td').first).to_have_text('Upgrade 54' + mix + artist)
        # Five rows fit: the table no longer scrolls, so it leaves the tab order.
        page.wait_for_function('!document.querySelector("#stats-upgrades .native-table").hasAttribute("tabindex")')
        expect(following).to_be_disabled()
        # The replaced page keeps keyboard focus inside the pager.
        assert page.evaluate('document.activeElement?.closest("#stats-upgrades .native-pagination")!==null')
        with page.expect_response(lambda response: listing(response, offset='0')):
            previous.click()
        expect(rows).to_have_count(50)
        section.screenshot(path=str(output / 'quality-upgrade-candidates.png'))
        # A page that cannot be loaded replaces the list, and the pager button with it, by a message. Keyboard
        # focus moves to the message instead of falling to the document body.
        page.route('**/api/collection/quality-upgrades?*', lambda route: route.abort())
        following.focus()
        with page.expect_event('requestfailed', lambda request: '/api/collection/quality-upgrades?' in request.url):
            page.keyboard.press('Enter')
        page.wait_for_function('!document.querySelector("#stats-upgrade-results").hasAttribute("aria-busy")')
        expect(section.locator('#stats-upgrade-results')).to_have_text('Quality upgrade candidates could not be loaded.')
        focused = 'document.activeElement===document.body?"BODY":document.activeElement.closest("#stats-upgrade-results")?"message":"elsewhere"'
        assert page.evaluate(focused) == 'message', page.evaluate(focused)
        page.unroute('**/api/collection/quality-upgrades?*')

        # Both limits narrow the list, and the download link carries exactly the applied limits.
        section.get_by_label('Bitrate maximum · kbps').fill('96')
        section.get_by_label('Minimum plays').fill('1')
        with page.expect_response(lambda response: listing(response, max_bitrate='96', min_plays='1', offset='0')):
            section.get_by_role('button', name='Apply', exact=True).click()
        expect(rows).to_have_count(1)
        expect(rows.first.locator('td')).to_have_text(['Rarely played' + 'Synthetic', 'Unknown', '96 kbps', '2', 'Unknown', 'Unknown'])
        assert region.get_attribute('tabindex') is None
        download = section.get_by_role('link', name='Download tracks CSV ↓', exact=True)
        link = urlsplit(download.get_attribute('href'))
        assert link.path == '/api/collection/quality-upgrades.csv'
        assert parse_qs(link.query) == {'source': [source], 'max_bitrate': ['96'], 'min_plays': ['1']}
        section.get_by_label('Minimum plays').fill('5000')
        with page.expect_response(lambda response: listing(response, min_plays='5000')):
            section.get_by_role('button', name='Apply', exact=True).click()
        expect(section.locator('table')).to_have_count(0)
        expect(section.get_by_role('link')).to_have_count(0)
        expect(section).to_contain_text('No tracks match these filters.')
        expect(counts).to_have_text(
            'Tracks considered: 59 · lossless, skipped: 1 · no recorded bitrate, not judged: 1')
        # A value outside the bounds is refused in the form and sends no request.
        section.get_by_label('Bitrate maximum · kbps').fill('5000')
        section.get_by_role('button', name='Apply', exact=True).click()
        assert section.get_by_label('Bitrate maximum · kbps').evaluate('field=>!field.validity.valid')
        section.get_by_label('Bitrate maximum · kbps').fill('256')
        section.get_by_label('Minimum plays').fill('10')
        with page.expect_response(lambda response: listing(response, max_bitrate='256', min_plays='10')):
            section.get_by_role('button', name='Apply', exact=True).click()
        expect(rows).to_have_count(50)

        # The CSV holds every candidate, not one page, and keeps a formula-like tag as text.
        response = context.request.get(base + download.get_attribute('href'))
        assert response.ok and response.headers['content-type'].startswith('text/csv')
        exported = list(csv.reader(StringIO(response.text().lstrip('\ufeff'), newline='')))
        assert exported[0] == ['id', 'title', 'artist', 'format', 'bitrate_kbps', 'play_count', 'rating', 'playlists']
        assert len(exported) == 56
        assert exported[1] == ['upgrade-00', hostile, "'=1+1", 'MP3', '128', '200', '0', '2']
        assert '/Synthetic/' not in response.text()

        # The interface language changes the section without losing the list.
        german = catalogues(Path(__file__).resolve().parents[1] / 'static')['de']
        page.select_option('#language', 'de')
        page.wait_for_function('document.documentElement.lang==="de" && document.documentElement.dataset.languageBusy!=="true"')
        expect(section.locator('h3')).to_have_text(german['Quality upgrade candidates'])
        expect(section.locator('thead th').nth(3)).to_have_text(german['Plays'])
        expect(counts).to_have_text(german[
            'Tracks considered: {considered} · lossless, skipped: {lossless} · no recorded bitrate, not judged: {unknown}'
        ].replace('{considered}', '59').replace('{lossless}', '1').replace('{unknown}', '1'))
        expect(rows).to_have_count(50)
        # In a right-to-left language the values sit at the same edge as their headings: the right one.
        page.select_option('#language', 'ar')
        page.wait_for_function('document.documentElement.lang==="ar" && document.documentElement.dir==="rtl" '
                               '&& document.documentElement.dataset.languageBusy!=="true"')
        expect(rows).to_have_count(50)
        sides = page.evaluate('''() => {
          const side = cell => {
            const text = document.createRange();
            text.selectNodeContents(cell);
            const inner = text.getBoundingClientRect(), box = cell.getBoundingClientRect(), style = getComputedStyle(cell);
            const left = inner.left - box.left - parseFloat(style.paddingLeft);
            const right = box.right - parseFloat(style.paddingRight) - inner.right;
            return left <= 2 && right <= 2 ? 'fills' : right <= 2 ? 'right' : left <= 2 ? 'left' : 'between';
          };
          const table = document.querySelector('#stats-upgrades table');
          return {heads: [...table.querySelectorAll('thead th')].map(side),
            cells: [...table.querySelectorAll('tbody tr:first-child td')].map(side)};
        }''')
        assert all(side in ('right', 'fills') for side in sides['heads'] + sides['cells']), sides
        assert 'right' in sides['cells'], sides
        page.select_option('#language', 'en')
        page.wait_for_function('document.documentElement.lang==="en" && document.documentElement.dataset.languageBusy!=="true"')
        expect(section.locator('h3')).to_have_text('Quality upgrade candidates')

        # The list follows the page-wide collection selection.
        with page.expect_response(lambda response: listing(response, source=other, offset='0')):
            select_collection(page, '#journey-context-source', other)
        expect(rows).to_have_count(1)
        expect(rows.first.locator('td').first).to_have_text('Only candidate' + artist)
        expect(counts).to_have_text('Tracks considered: 1 · lossless, skipped: 0 · no recorded bitrate, not judged: 0')
        expect(pages).to_have_text('1–1 of 1 results')
        assert not errors, errors
        assert not failures, failures
        return True
    finally:
        context.close()


def check_duplicate_path_evidence(page, store):
    from playwright.sync_api import expect

    roots = ('C:/Users/Alpha/Music', 'C:/Users/Beta/Music',
             '/Volumes/Archive/Music', '/mnt/backup/Music')
    tracks = [
        {'id': f'a-{index}', 'title': 'Track A', 'artist': 'Synthetic',
         'current_path': prefix + '/Compilations/Foo.mp3', 'duration': 180, 'size': 100000}
        for index, prefix in enumerate((*roots, roots[0]))
    ]
    long_name = 'Long synthetic original recording prefix for a USB copy'
    usb = '/contents_12345/Artist/Album/'
    for index, path in enumerate((
        roots[0] + '/' + long_name + '.mp3',
        roots[1] + '/Unrelated filename one.mp3',
        roots[2] + '/Unrelated filename two.mp3',
        roots[3] + '/Unrelated filename three.mp3',
        roots[1] + '/Unrelated filename one.mp3',
        usb + long_name[:40] + '(3).mp3',
    )):
        tracks.append({
            'id': f'b-{index}', 'title': 'Track B', 'artist': 'Synthetic',
            'current_path': path, 'duration': 200, 'size': 200000,
        })
    reference_name = 'Direct synthetic source filename used for a single reference'
    recorded_original = roots[0] + '/' + reference_name + '.mp3'
    tracks.append({
        'id': 'c', 'title': 'Track C', 'artist': 'Synthetic',
        'current_path': usb + reference_name[:40] + '(2).mp3',
        'original_path': recorded_original, 'duration': 250, 'size': 300000,
    })
    folder_bytes = {f'usbanlz/p999/unlinked-{index:03}': 1024 + index for index in range(101)}
    for track in tracks:
        identity = track['id']
        if identity == 'c':
            continue
        track['analysis_path'] = f'/PIONEER/USBANLZ/P001/{identity}/ANLZ0000.DAT'
        track['manual_cues'] = 2 if identity in ('a-0', 'b-0') else 0
        if identity != 'a-4':
            folder_bytes[f'usbanlz/p001/{identity}'] = {
                'a-0': 4096, 'a-1': 512, 'a-2': 1024, 'a-3': 2048, 'b-0': 16384,
            }.get(identity, 2048)
    record = store.save_snapshot(
        {'schema': 1, 'scope_key': 'synthetic:review-path-evidence', 'tracks': tracks,
         'playlists': [], 'source_kind': 'test', 'capabilities': {'analysis_references': True},
         'asset_references': [track['analysis_path'] for track in tracks if 'analysis_path' in track],
         'analysis_folder_bytes': folder_bytes},
        'Browser duplicate path evidence fixture',
    )
    source = 'snapshot:' + record['id']
    page.evaluate('() => Journeys.load()')
    page.wait_for_selector(f'#journey-context-source option[value="{source}"]', state='attached')
    select_collection(page, '#journey-context-source', source)
    page.wait_for_function('source=>Journeys.context()?.source===source', arg=source)
    page.locator('.nav[data-view=review]').click()

    def response_for(response, path, **expected):
        url = urlsplit(response.url)
        args = parse_qs(url.query)
        return response.ok and url.path == path and all(args.get(key) == [value] for key, value in expected.items())

    review = page.locator('#view-review .native-collection')
    rows = review.locator('.native-table tbody tr')
    form = review.locator('.native-filter')
    advanced = form.locator('.native-review-more')

    def apply(basis, **filters):
        form.locator('select[name=mode]').select_option(basis)
        with page.expect_response(lambda response: response_for(
            response, '/api/collection/duplicates', source=source, basis=basis, **filters
        )):
            form.get_by_role('button', name='Apply', exact=True).click()

    apply('relative_path')
    expect(rows).to_have_count(1)
    expect(rows.locator('.native-record-count-value')).to_have_text('5', use_inner_text=True)
    expect(rows.locator('td.native-roots')).to_have_text('4')
    expect(rows.locator('.native-analysis-mark')).to_have_attribute(
        'aria-label', 'Each record has its own saved analysis folder'
    )
    disclosure = review.locator('.native-unlinked-analysis')
    expect(disclosure.locator('.native-unlinked-content')).to_be_empty()
    with page.expect_response(lambda response: response_for(
        response, '/api/collection/analysis-inventory', source=source, offset='0'
    )) as inventory:
        disclosure.locator('summary').click()
    first_page = inventory.value.json()
    assert first_page['count'] == 101
    expect(disclosure.locator('.native-unlinked-table tbody')).to_contain_text('unlinked-000')
    expect(disclosure.locator('.native-unlinked-table tbody')).not_to_contain_text('p001/a-0')
    with page.expect_response(lambda response: response_for(
        response, '/api/collection/analysis-inventory', source=source, offset=str(first_page['limit'])
    )):
        disclosure.locator('[data-unlinked-page=next]').click()
    expect(disclosure.locator('.native-unlinked-table tbody')).to_contain_text(f"unlinked-{first_page['limit']:03}")
    disclosure.locator('summary').click()
    viewport = page.viewport_size
    page.set_viewport_size({'width': 520, 'height': viewport['height']})
    try:
        expect(rows.locator('td.native-roots')).to_be_hidden()
        expect(rows.locator('.native-roots-inline')).to_have_text('Roots · 4')
        expect(rows.locator('.native-roots-inline')).to_be_visible()
    finally:
        page.set_viewport_size(viewport)
    rows.locator('[data-native-group]').click()
    for root in ('Alpha', 'Beta', 'Archive', 'backup'):
        expect(review.locator('.native-recorded-roots')).to_contain_text(root)
    expect(review.locator('.native-stripped-roots')).to_contain_text('/Music')
    expect(review.locator('.native-compare-record')).to_have_count(5)
    expect(review.locator('.native-save')).to_have_count(0)
    analysis = review.locator('.native-group-analysis')
    expect(analysis).to_contain_text('Each record has its own saved analysis folder')
    expect(analysis.locator('dl div').filter(has_text='Folders with saved size evidence').locator('dd')).to_have_text('4 / 5')
    expect(analysis.locator('[data-analysis-bytes]')).to_have_attribute('data-analysis-bytes', '3584')
    expect(analysis).to_contain_text('Estimated additional analysis size')
    expect(review.locator('[data-file-track="a-0"] .native-record-path code').last).to_contain_text('a-0/ANLZ0000.DAT')

    if not advanced.evaluate('node=>node.open'):
        advanced.locator('summary').click()
    root_override = roots[0] + '/Compilations'
    form.locator('textarea[name=custom_roots]').fill(root_override)
    with page.expect_response(lambda response: response_for(response, '/api/collection/duplicate-roots')) as saved:
        form.locator('[data-native-save-roots]').click()
    assert saved.value.request.post_data_json == {'source': source, 'roots': [root_override]}
    expect(rows.locator('td.native-roots')).to_have_text('3')
    expect(form.locator('[data-native-save-roots]')).to_be_disabled()

    form.locator('select[name=min_roots]').select_option('3')
    apply('metadata', min_roots='3')
    track_b = rows.filter(has_text='Track B')
    expect(track_b.locator('td.native-roots')).to_have_text('5')
    expect(rows).to_have_count(2)
    expect(track_b.locator('.native-analysis-mark')).to_be_visible()
    track_b.locator('[data-native-group]').click()
    expect(analysis.locator('[data-analysis-bytes]')).to_have_attribute('data-analysis-bytes', '10240')

    form.locator('select[name=min_roots]').select_option('')
    apply('usb_export')
    expect(rows.filter(has_text='Track B')).to_contain_text('Same recorded size')
    linked = rows.filter(has_text='Track C')
    expect(linked).to_contain_text('Recorded path link')
    expect(linked).to_contain_text('Collision suffix')
    expect(linked).to_contain_text('Truncated filename')
    linked.locator('[data-native-group]').click()
    expect(review.locator('.native-compare-record')).to_have_count(1)
    expect(review.locator('.native-record-path code').last).to_have_text(recorded_original)
    expect(review.locator('.native-save')).to_have_count(0)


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
        assert page.locator('#view-review .native-collection [data-native-sort]').count() == 7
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
          return document.querySelector("#view-reference [data-reference-track] [data-reference-metadata]")?.textContent==="Sort 058"
            && document.activeElement===field && field.selectionStart===4;
        }''')
        references.get_by_role('button', name='File health', exact=True).click()
        page.wait_for_function('(id)=>document.querySelector("#file-health-source")?.value==="snapshot:"+id',arg=sorted_snapshot['id'])
        store = Store(data/'workbench-sidecar.sqlite3')
        check_duplicate_path_evidence(page, store)
        check_duplicate_size_filters(page, store)
        quality_upgrades = check_quality_upgrades_ui(browser, base, store, output)
        check_duplicate_advice_ui(browser, base, store)
        assert not errors, errors
        assert not failures, failures
        return {'direct_intelligence':True,'native_statistics':True, 'candidate_review':True, 'recorded_references':True,
                'direct_history':True, 'snapshot_action':True, 'archive_restore':True,
                'context_spacing':True, 'source_unchanged':True, 'synthetic':True,'review_workspace':review_workspace,
                'duplicate_size_filters':True,'duplicate_path_evidence':True,'quality_upgrades':quality_upgrades}
    finally:
        context.close()

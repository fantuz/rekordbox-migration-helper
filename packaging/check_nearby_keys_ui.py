"""Exercise the optional Tonality & Tempo filter with a real saved snapshot."""
import csv
from io import StringIO
from urllib.parse import parse_qs, urlsplit

from ui_navigation import select_collection
from ui_requests import RequestWatch


def check_nearby_keys_ui(browser, base, store, output, original_sid):
    from playwright.sync_api import expect

    examples = [
        ('2', 'A · Exact', 'Am', 121.2),
        ('3', 'B · Outside tempo', '8A', 119.9),
        ('10', 'C · Relative', 'C', 122.9),
        ('11', 'D · Previous', '7A', 120.05),
        ('12', 'E · Next', '2m', 123.95),
        ('13', 'F · Unrelated', '10A', 120.1),
        ('14', 'G · No BPM', '9A', None),
        ('15', 'H · Wraparound', '12A', 120.7),
        ('16', 'I · Unrecognized key', 'Unsupported', 121.3),
    ]
    tracks = [dict(id=identity, title=title, tonality=key, bpm=bpm, artist='Synthetic artist')
              for identity, title, key, bpm in examples]
    saved = store.save_snapshot({'scope_key': 'synthetic:nearby-keys', 'source_kind': 'Synthetic UI fixture',
                                 'tracks': tracks, 'playlists': [], 'capabilities': {}}, 'Synthetic nearby keys')
    identity = saved['id']
    before = store.snapshot(identity)
    context = browser.new_context(locale='en-US', viewport={'width': 1440, 'height': 1000})
    context.add_init_script("""localStorage.setItem('library-workbench.language.v1','en');
        localStorage.setItem('library-workbench.display.v1','{"key_notation":"camelot"}');""")
    page = context.new_page()
    watch = RequestWatch(page)
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    results = page.locator('#tonal-tracks [data-insight-open]')
    scope = page.locator('#tonal-nearby-summary')
    key = page.locator('#tonal-tone')
    matching = page.locator('#tonal-key-matching')
    dialog = page.locator('#track-detail-dialog')
    nearby_action = dialog.locator('#track-find-nearby')

    def expect_rows(identities):
        page.wait_for_function('''ids=>JSON.stringify([...document.querySelectorAll('#tonal-tracks [data-insight-open]')]
            .map(button=>button.dataset.insightOpen))===JSON.stringify(ids)''', arg=identities)

    def apply_filters():
        page.locator('#tonal-filter-form [type=submit]').click()

    def inspect_dj_track(track_id):
        page.locator('.nav[data-view="insights"]').click()
        page.wait_for_function('(sid)=>insightState.dj.options?.snapshot.id===sid', arg=identity)
        perspective = page.locator('#dj-perspective')
        if perspective.input_value() != 'all':
            perspective.select_option('all')
        page.locator(f'#dj-tracks [data-insight-open="{track_id}"]').click()
        expect(dialog).to_be_visible()

    try:
        page.goto(base, wait_until='networkidle')
        page.locator('.nav[data-view="tonality"]').click()
        select_collection(page, '#tonal-snapshot', identity)
        page.wait_for_function('(sid)=>insightState.tonal.result?.snapshot.id===sid', arg=identity)
        expect(results).to_have_count(len(tracks))
        expect(matching).to_be_disabled()
        expect(scope).to_be_hidden()
        key.select_option('"key:9:minor"')
        expect(matching).to_have_value('exact')
        page.fill('#tonal-bpm-min', '120.05')
        page.fill('#tonal-bpm-max', '123.95')
        apply_filters()
        expect_rows(['2'])

        matching.select_option('nearby')
        expect(scope).to_be_hidden()
        title_header = page.locator('#tonal-tracks th').first
        title_header.locator('button').click()
        expect(title_header).to_have_attribute('aria-sort', 'ascending')
        expect_rows(['2'])
        expect(scope).to_be_hidden()
        expect(matching).to_have_value('nearby')
        exact_query = parse_qs(urlsplit(page.locator('#tonal-csv').get_attribute('href')).query)
        assert exact_query['tone'] == ['key:9:minor'] and 'nearby_key' not in exact_query
        apply_filters()
        expect_rows(['2', '10', '11', '12'])
        expect(scope.locator('[data-key-badge]')).to_have_text(['8A', '8B', '7A', '9A'])
        expect(scope).to_contain_text('120.05–123.95 BPM')
        expect(page.locator('#tonal-summary strong').first).to_have_text('4')
        csv_path = page.locator('#tonal-csv').get_attribute('href')
        query = parse_qs(urlsplit(csv_path).query)
        assert query['nearby_key'] == ['key:9:minor'] and 'tone' not in query
        response = context.request.get(base + csv_path)
        assert response.ok, response.status
        rows = list(csv.DictReader(StringIO(response.text().lstrip('\ufeff'))))
        assert [row['id'] for row in rows] == ['2', '10', '11', '12']
        for selector in ('#tonal-keys', '#tonal-tracks'):
            expect(page.locator(selector + ' th button')).to_have_count(page.locator(selector + ' th').count())

        median_header = page.locator('#tonal-keys th').last
        median_header.locator('button').click()
        expect(median_header).to_have_attribute('aria-sort', 'ascending')
        expect(page.locator('#tonal-keys tbody [data-key-badge]').first).to_have_text('7A')
        tonality_header = page.locator('#tonal-tracks').get_by_role('columnheader').filter(has_text='Tonality')
        tonality_header.locator('button').press('Enter')
        expect_rows(['11', '2', '10', '12'])
        expect(tonality_header).to_have_attribute('aria-sort', 'ascending')
        expect(tonality_header.locator('button')).to_be_focused()
        local_access = page.locator('#tonal-tracks').get_by_role('columnheader').filter(has_text='Local access')
        expect(local_access).to_have_count(1)
        expect(page.locator('#tonal-tracks th').filter(has_text='File health')).to_have_count(0)
        local_access.locator('button').click()
        expect(local_access).to_have_attribute('aria-sort', 'ascending')
        assert parse_qs(urlsplit(page.locator('#tonal-csv').get_attribute('href')).query)['sort'] == ['file_status']
        page.locator('#tonal-tracks select').first.select_option('id')
        expect_rows(['2', '10', '11', '12'])
        expect(page.locator('#tonal-tracks .track-id')).to_have_count(0)

        # A key outside the snapshot can anchor the adjacent 12↔1 transition.
        expect(key.locator('optgroup option[value=\'"key:8:minor"\']')).to_have_text('1A · 0')
        key.select_option('"key:8:minor"')
        apply_filters()
        expect_rows(['15'])
        expect(scope.locator('[data-key-badge]')).to_have_text(['1A', '1B', '12A', '2A'])
        # Let the playback availability request for these rows finish, and reload just after a background
        # poll. WebKit reports a fetch cancelled by document teardown as an access-control error.
        watch.reload(wait_until='networkidle')
        expect_rows(['15'])
        expect(key).to_have_value('"key:8:minor"')
        expect(matching).to_have_value('nearby')

        page.set_viewport_size({'width': 390, 'height': 844})
        key.scroll_into_view_if_needed()
        expect(key).to_be_visible()
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth + 1')
        page.locator('#tonal-filter-form').screenshot(path=str(output / 'tonality-nearby-keys-mobile.png'))
        page.locator('#tonal-filter-reset').click()
        expect(results).to_have_count(len(tracks))
        expect(matching).to_be_disabled()
        expect(scope).to_be_hidden()

        page.set_viewport_size({'width': 1440, 'height': 1000})
        page.locator('#tonal-more-criteria > summary').click()
        page.fill('#tonal-search', 'Unrelated')
        apply_filters()
        expect_rows(['13'])

        inspect_dj_track('2')
        expect(nearby_action).to_have_text('Find nearby tracks')
        nearby_action.click()
        expect(dialog).to_be_hidden()
        expect(page.locator('#view-tonality')).to_be_visible()
        expect_rows(['2', '3', '10', '11', '12'])
        expect(page.locator('#tonal-snapshot')).to_have_value(identity)
        expect(page.locator('#tonal-search')).to_have_value('')
        expect(matching).to_have_value('nearby')
        expect(key).to_have_value('"key:9:minor"')
        expect(scope.locator('[data-key-badge]')).to_have_text(['8A', '8B', '7A', '9A'])
        assert page.locator('#tonal-bpm-min').evaluate('(input)=>input.valueAsNumber') == 117.2
        assert page.locator('#tonal-bpm-max').evaluate('(input)=>input.valueAsNumber') == 125.2

        page.fill('#tonal-bpm-min', '120.05')
        page.fill('#tonal-bpm-max', '122.9')
        apply_filters()
        expect_rows(['2', '10', '11'])

        inspect_dj_track('14')
        page.evaluate('(id)=>Journeys.selectContext("snapshot:"+id)', original_sid)
        expect(page.locator('#journey-context-source')).to_have_value('snapshot:'+original_sid)
        nearby_action.click()
        expect_rows(['2', '3', '12', '13', '14'])
        expect(page.locator('#tonal-snapshot')).to_have_value(identity)
        expect(page.locator('#journey-context-source')).to_have_value('snapshot:'+identity)
        expect(scope.locator('[data-key-badge]')).to_have_text(['9A', '9B', '8A', '10A'])
        expect(page.locator('#tonal-bpm-min')).to_have_value('')
        expect(page.locator('#tonal-bpm-max')).to_have_value('')

        inspect_dj_track('16')
        expect(nearby_action).to_be_hidden()
        dialog.locator('.close-dialog').click()
        assert store.snapshot(identity) == before
        assert not errors, errors
        return {'bpm_boundaries': True, 'canonical_aliases': True, 'relative_and_adjacent': True,
                'uncaptured_anchor_wraparound': True, 'csv_matches_filter': True, 'columns_sortable': True, 'sort_preserves_applied_filters': True,
                'keyboard_sort_focus': True, 'track_id_sort': True, 'reload': True, 'narrow_layout': True,
                'track_detail_shortcut': True, 'editable_bpm_shortlist': True,
                'unbounded_unknown_bpm': True, 'unrecognized_key_action_hidden': True,
                'track_detail_snapshot_overrides_previous_context': True}
    except Exception:
        page.screenshot(path=str(output / 'tonality-nearby-keys-failure.png'))
        raise
    finally:
        page.evaluate('(id)=>Journeys.selectContext("snapshot:"+id,true)', original_sid)
        context.close()

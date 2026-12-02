"""Restore portable view filters using synthetic collection data only."""
from urllib.parse import parse_qs, urlsplit

from ui_navigation import select_collection


def check_bookmark_ui(browser, base, store):
    from playwright.sync_api import expect

    original_source = store.setting('collection_context', '')
    tracks = [{'id': f'bookmark-{index}', 'title': 'Synthetic recording', 'artist': 'Synthetic artist',
               'current_path': '/Synthetic/recording.mp3', 'tonality': 'Am', 'duration': 180,
               'size': 100000 + 512 * index} for index in range(3)]
    snapshot = store.save_snapshot(
        {'schema': 1, 'scope_key': 'synthetic:bookmark-views', 'source_kind': 'test',
         'tracks': tracks, 'playlists': [], 'capabilities': {}},
        'Synthetic bookmark filters',
    )['id']
    source = 'snapshot:' + snapshot
    private = 'PRIVATE_BOOKMARK Alice@example.test C:/Private/music.mp3'
    context = browser.new_context(locale='en-US', viewport={'width': 1715, 'height': 1000})
    context.add_init_script("localStorage.setItem('library-workbench.language.v1','en')")
    page = context.new_page()
    failures = []

    def addresses(url):
        fragment = urlsplit(url).fragment
        view, _, query = fragment.partition('?')
        return view, {key: values[-1] for key, values in parse_qs(query).items()}

    def watch(tab):
        tab.on('response', lambda response: failures.append(response.url) if response.status >= 400 and
               urlsplit(response.url).path in ('/api/collection/duplicates', '/api/collection/references') else None)

    watch(page)
    try:
        page.goto(base, wait_until='networkidle')
        select_collection(page, '#journey-context-source', source)
        page.wait_for_function('source=>Journeys.context()?.source===source', arg=source)
        page.locator('.nav[data-view=review]').click()
        review = page.locator('#view-review .native-collection')
        review_form = review.locator('.native-filter')
        review_form.locator('select[name=mode]').select_option('metadata')
        review_form.locator('.native-review-more summary').click()
        review_form.locator('[name=criterion]').select_option('size_differs')
        review_form.locator('[name=confidence]').select_option('conflicting')
        review_form.locator('[name=min_records]').fill('3')
        review_form.locator('[name=size_choice]').select_option('custom_bytes')
        review_form.locator('[name=custom_size]').fill('1024')
        review_form.locator('[name=query]').fill(private)
        review_form.get_by_role('button', name='Apply', exact=True).click()
        page.wait_for_function("new URLSearchParams(location.hash.split('?')[1]).get('size_limit')==='1024'")
        review.locator('[data-native-sort=title]').click()
        page.wait_for_function("new URLSearchParams(location.hash.split('?')[1]).get('sort')==='title'")
        expected_review = {
            'basis': 'metadata', 'criterion': 'size_differs', 'confidence': 'conflicting',
            'min_records': '3', 'size_choice': 'custom_bytes', 'size_limit': '1024',
            'sort': 'title', 'direction': 'asc',
        }
        assert addresses(page.url) == ('review', expected_review), page.url
        assert not any(value in page.url for value in ('PRIVATE_BOOKMARK', 'Alice', snapshot))

        page.reload(wait_until='networkidle')
        expect(review_form.locator('select[name=mode]')).to_have_value('metadata')
        expect(review_form.locator('[name=confidence]')).to_have_value('conflicting')
        expect(review_form.locator('[name=min_records]')).to_have_value('3')
        expect(review_form.locator('[name=custom_size]')).to_have_value('1024')
        expect(review_form.locator('[name=query]')).to_have_value('')
        expect(review.locator('th:has([data-native-sort=title])')).to_have_attribute('aria-sort', 'ascending')

        page.locator('.nav[data-view=reference]').click()
        references = page.locator('#view-reference .reference-browser')
        reference_form = references.locator('#reference-filters')
        reference_form.locator('select[name=mode]').select_option('shared_path')
        reference_form.locator('select[name=group_by]').select_option('platform')
        reference_form.locator('[name=key]').select_option('key:9:minor')
        page.wait_for_function("new URLSearchParams(location.hash.split('?')[1]).get('key')==='key:9:minor'")
        reference_form.locator('[name=query]').fill(private)
        with page.expect_response(lambda response: response.ok and urlsplit(response.url).path == '/api/collection/references'
                                  and parse_qs(urlsplit(response.url).query).get('q') == [private]):
            reference_form.get_by_role('button', name='Apply', exact=True).click()
        assert addresses(page.url) == ('reference', {
            'mode': 'shared_path', 'group_by': 'platform', 'key': 'key:9:minor',
        }), page.url
        reference_url = page.url

        page.go_back()
        expect(review_form.locator('select[name=mode]')).to_have_value('metadata')
        assert addresses(page.url) == ('review', expected_review)
        page.go_forward()
        expect(reference_form.locator('[name=key]')).to_have_value('key:9:minor')
        expect(reference_form.locator('[name=query]')).to_have_value('')

        copied = context.new_page()
        watch(copied)
        copied.goto(reference_url, wait_until='networkidle')
        copied_form = copied.locator('#reference-filters')
        expect(copied_form.locator('[name=mode]')).to_have_value('shared_path')
        expect(copied_form.locator('[name=group_by]')).to_have_value('platform')
        expect(copied_form.locator('[name=key]')).to_have_value('key:9:minor')

        copied.goto(base+'/#reference?mode=old&group_by=invalid&key=key:13:minor&q=PRIVATE_BOOKMARK')
        expect(copied_form.locator('[name=mode]')).to_have_value('all')
        expect(copied_form.locator('[name=group_by]')).to_have_value('none')
        expect(copied_form.locator('[name=key]')).to_have_value('')
        copied.wait_for_function("location.hash==='#reference?mode=all'")
        copied.goto(base+'/#review?basis=old&sort=prototype&min_records=-7&size_choice=custom_bytes&size_limit=bad')
        copied_review = copied.locator('#view-review .native-filter')
        expect(copied_review.locator('select[name=mode]')).to_have_value('path')
        expect(copied_review.locator('[name=min_records]')).to_have_value('')
        expect(copied_review.locator('[name=size_choice]')).to_have_value('')
        copied.wait_for_function("location.hash==='#review?basis=path'")
        assert not failures, failures
        return {'review_filters': True, 'file_reference_filters': True, 'reload_and_history': True,
                'private_queries_omitted': True, 'invalid_values_default': True}
    finally:
        context.close()
        store.set_setting('collection_context', original_source)

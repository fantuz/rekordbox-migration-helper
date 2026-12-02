"""Synthetic saved journey flow, capability labels and unrestricted navigation."""

from urllib.parse import parse_qs, urlsplit


def check_guided_journeys_ui(page,base,sid,output):
    def start_journey():
        # Headed Firefox can miss native pointer events near the viewport's
        # bottom edge. Scroll the real button inward, then use a normal click.
        button=page.locator('#guide-start')
        button.evaluate('el=>el.scrollIntoView({block:"center",inline:"nearest"})')
        button.click();page.wait_for_selector('#guide-notes')
    page.locator('.nav[data-view="journeys"]').click()
    # Navigation refreshes saved plans. Await that render before a pointer click
    # can target a button which the pending response is about to replace.
    page.evaluate('()=>GuidedJourneys.load()')
    page.wait_for_selector('[data-guide="guide-rb-serato"]')
    assert page.locator('[data-guide]').count()==8
    page.locator('[data-guide="guide-serato-rb"]').click()
    assert 'not implemented' in page.locator('.guided-plan').inner_text()
    start_journey()
    page.locator('#guide-notes').fill('Synthetic migration notes · 日本 🎧')
    with page.expect_response(lambda r:'/api/journeys/' in r.url and r.request.method=='POST' and (r.request.post_data_json or {}).get('step')=='backup'):
        page.locator('[data-guide-step="backup"]').check()
    page.wait_for_function('document.querySelector("[data-guide-step=backup]").checked')
    page.locator('.nav[data-view="bubbles"]').click()
    page.locator('.nav[data-view="journeys"]').click();page.evaluate('()=>GuidedJourneys.load()');page.wait_for_selector('#guide-notes')
    assert '日本' in page.locator('#guide-notes').input_value()
    assert page.locator('[data-guide-step="backup"]').is_checked()
    page.locator('#guide-notes').fill('Unsaved multilingual note Ελληνικά')
    page.select_option('#language','it');page.wait_for_function('document.documentElement.dataset.languageBusy!=="true"')
    assert page.locator('#guide-notes').input_value()=='Unsaved multilingual note Ελληνικά'
    page.select_option('#language','en');page.wait_for_function('document.documentElement.dataset.languageBusy!=="true"')
    page.locator('[data-guide="guide-rb-serato"]').click();start_journey()
    assert 'draft' in page.locator('.guided-plan .callout').inner_text()
    page.screenshot(path=str(output/'guided-migration.png'))
    page.locator('[data-guide-open="4"]').click();page.wait_for_selector('#view-intelligence',state='visible')
    page.wait_for_selector('.serato-entry[open]',state='visible')
    page.locator('.serato-entry summary').click()  # Restore the next test's initial panel state.
    page.locator('.nav[data-view="journeys"]').click();page.evaluate('()=>GuidedJourneys.load()');page.wait_for_selector('[data-guide="guide-sharing"]')
    page.locator('[data-guide="guide-sharing"]').click()
    assert 'audio files are not included' in page.locator('.guided-plan').inner_text()
    assert page.locator('#guided-journeys h3').first.inner_text() == 'Library integrity check'
    card = page.locator('#journey-integrity-card')
    card.locator('[data-integrity-step="readiness"]').wait_for()
    assert card.locator('[data-integrity-step]').count() == 7
    missing_paths = card.locator('[data-integrity-action="reference:missing_path"]')
    assert int(missing_paths.locator('b').inner_text()) > 0

    def filtered_reference(response):
        url = urlsplit(response.url)
        return url.path == '/api/collection/references' and parse_qs(url.query).get('mode') == ['missing_path']

    with page.expect_response(filtered_reference) as response:
        missing_paths.click()
    assert response.value.json()['source'] == 'snapshot:' + sid
    reference = page.locator('#view-reference #reference-filters select[name="mode"]')
    reference.wait_for()
    assert reference.input_value() == 'missing_path'
    return {'eight_guides':True,'external_reverse_migration_label':True,'saved_progress':True,'free_navigation':True,
            'language_preserves_draft':True,'snapshot_integrity_card_and_filter':True}

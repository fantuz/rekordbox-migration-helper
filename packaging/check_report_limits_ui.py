"""Findings kept per list and deleting one saved report in Library lab, with invented reports only."""
from pathlib import Path
import sqlite3


def invented_rows(count):
    return [{'section': 'artist_roles', 'severity': 'info', 'title': f'Invented track {i}', 'artist': 'Invented artist',
             'track_id': str(i), 'detail': 'Invented finding'} for i in range(count)]


def stems_rows(sections):
    return [{'section': section, 'severity': 'info', 'title': f'Invented {section} {i}', 'detail': 'Invented finding'}
            for section, count in sections.items() for i in range(count)]


def save_stems_reports(store):
    """Two invented STEMS reports whose capped lists did not keep every finding, as stems_report summarizes them.

    One holds rows that no limit caps (one or two per inspected file) beside two capped lists that each stopped at 4.
    The other is shaped as a report saved by 1.3.18, whose summaries had no row limit.
    """
    current = store.save_report('stems', [], {
        'format_inspection': {'provider_cache': {'chunk_sets_present': 8, 'findings': 11, 'retained_findings': 4,
                                                 'row_limit': 4, 'findings_complete': False, 'deadline_reached': False}},
        'stems_eligibility': {'tracks': 9, 'retained_findings': 4, 'row_limit': 4, 'findings_complete': False, 'profile': {}},
    }, stems_rows({'stems_related_asset': 18, 'provider_cache_metadata': 18, 'stems_cache_chunk': 4, 'stems_eligibility': 4}))
    earlier = store.save_report('stems', [], {
        'format_inspection': {'provider_cache': {'chunk_sets_present': 3, 'findings_complete': True}},
        'stems_eligibility': {'tracks': 25, 'retained_findings': 10, 'findings_complete': False, 'profile': {}},
    }, stems_rows({'asset_missing': 5, 'stems_eligibility': 10}))
    return current['id'], earlier['id']


def save_earlier_provider_reports(store):
    """Invented STEMS reports shaped as 1.3.18 saved them. Its provider list kept at most 10,000 findings and recorded
    neither that limit nor how many findings there were: only the chunk sets it counted and whether the list was complete.
    """
    chunks_capped = store.save_report('stems', [], {
        'format_inspection': {'provider_cache': {'chunk_sets_present': 12_000, 'chunk_sets_incomplete': 500,
                                                 'findings_complete': False}},
        'stems_eligibility': {'tracks': 30, 'retained_findings': 30, 'findings_complete': True, 'profile': {}},
    }, stems_rows({'stems_cache_chunk': 10_000, 'stems_eligibility': 30, 'asset_missing': 2}))
    manifests_capped = store.save_report('stems', [], {
        'format_inspection': {'provider_cache': {'chunk_sets_present': 4_000, 'manifest_associations_consistent': 6_000,
                                                 'findings_complete': False}},
        'stems_eligibility': {'tracks': 25_000, 'retained_findings': 10_000, 'findings_complete': False, 'profile': {}},
    }, stems_rows({'stems_cache_chunk': 4_000, 'stems_preparation': 6_000, 'stems_eligibility': 10_000}))
    # Stopped by the time budget, not by the limit: no list stopped at its limit, so there is no notice.
    deadline = store.save_report('stems', [], {
        'format_inspection': {'provider_cache': {'chunk_sets_present': 300, 'findings_complete': False}},
        'stems_eligibility': {'tracks': 12, 'retained_findings': 12, 'findings_complete': True, 'profile': {}},
    }, stems_rows({'stems_cache_chunk': 300, 'stems_eligibility': 12}))
    return chunks_capped['id'], manifests_capped['id'], deadline['id']


def check_earlier_provider_notices(page, notice, reports):
    """A provider list that 1.3.18 stopped at 10,000 findings is named, with the findings it is known not to have kept."""
    chunks_capped, manifests_capped, deadline = reports
    page.select_option('#lab-report-select', chunks_capped)
    page.wait_for_function('()=>document.querySelector(".lab-limit-notice p")?.textContent.startsWith("This report kept 10,032 ")')
    assert notice.locator('p').inner_text() == 'This report kept 10,032 findings. Some lists stopped at their limit:'
    assert notice.locator('li').all_inner_texts() == ['Provider cache evidence: 10,000 kept, at least 2,500 not kept (limit 10,000).']
    page.select_option('#lab-report-select', manifests_capped)
    page.wait_for_function('()=>document.querySelector(".lab-limit-notice p")?.textContent.startsWith("This report kept 20,000 ")')
    assert notice.locator('li').all_inner_texts() == ['Provider cache evidence: 10,000 kept, at least 1 not kept (limit 10,000).',
                                                     'STEMS eligibility: 10,000 of 25,000 kept, 15,000 not kept (limit 10,000).']
    page.select_option('#lab-report-select', deadline)
    page.wait_for_function('()=>document.querySelector("#lab-report-count").textContent.startsWith("312 findings")')
    assert notice.count() == 0
    return {'earlier_provider_notice': True}


def remove_reports(store, identities):
    with sqlite3.connect(store.path) as db:
        for identity in identities:
            for table in ('report_rows', 'report_facets'):
                db.execute('DELETE FROM ' + table + ' WHERE report_id=?', (identity,))
            db.execute('DELETE FROM reports WHERE id=?', (identity,))


def check_list_notices(page, base, store, output):
    """A report with several capped lists counts what it kept from its stored rows and names each list that stopped."""
    current, earlier = save_stems_reports(store)
    earlier_provider = save_earlier_provider_reports(store)
    notice = page.locator('.lab-limit-notice')
    try:
        page.goto(base, wait_until='networkidle')
        page.locator('.nav[data-view="lab"]').click()
        page.wait_for_selector(f'#lab-report-select option[value="{earlier}"]', state='attached')
        page.select_option('#lab-report-select', current)
        page.wait_for_function('()=>document.querySelector(".lab-limit-notice p")?.textContent.startsWith("This report kept 44 ")')
        assert notice.locator('p').inner_text() == 'This report kept 44 findings. Some lists stopped at their limit and counted the rest:'
        assert notice.locator('li').all_inner_texts() == ['Provider cache evidence: 4 of 11 kept, 7 not kept (limit 4).',
                                                         'STEMS eligibility: 4 of 9 kept, 5 not kept (limit 4).']
        assert page.locator('#lab-report-count').inner_text().startswith('44 findings')
        assert notice.locator('button').count() == 1
        page.set_viewport_size({'width': 390, 'height': 900})
        assert no_overflow(page)
        notice.screenshot(path=str(output / 'report-limits-lists-390.png'))
        page.set_viewport_size({'width': 1440, 'height': 1000})
        # 1.3.18 kept 10,000 STEMS eligibility rows at most and recorded no limit; a list that stopped kept exactly that.
        page.select_option('#lab-report-select', earlier)
        page.wait_for_function('()=>document.querySelector(".lab-limit-notice p")?.textContent.startsWith("This report kept 15 ")')
        assert notice.locator('p').inner_text() == 'This report kept 15 findings. Some lists stopped at their limit and counted the rest:'
        assert notice.locator('li').all_inner_texts() == ['STEMS eligibility: 10 of 25 kept, 15 not kept (limit 10).']
        earlier_provider_notice = check_earlier_provider_notices(page, notice, earlier_provider)
    finally:
        remove_reports(store, (current, earlier, *earlier_provider))
    return {'list_notices': True, 'earlier_list_notice': True, **earlier_provider_notice}


def no_overflow(page):
    """True when neither the page nor the saved reports card scrolls sideways."""
    return page.evaluate('''() => {
        const card=document.querySelector('.lab-report');
        return document.documentElement.scrollWidth<=innerWidth+1 && card.scrollWidth<=card.clientWidth+1;
    }''')


def check_report_limits_ui(browser, base, store, output):
    from localization import catalogues
    messages = catalogues(Path(__file__).resolve().parents[1] / 'static')
    summary = {'findings': 150, 'retained_findings': 120, 'row_limit': 120, 'findings_complete': False}
    identity = store.save_report('source_insights', [], summary, invented_rows(120))['id']
    context = browser.new_context(locale='en-US', viewport={'width': 1440, 'height': 1000})
    context.add_init_script("if(location.protocol==='http:')localStorage.setItem('library-workbench.language.v1','en')")
    page = context.new_page()
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    choices = '#lab-report-limit-choices input[name="lab-report-limit"]'

    def open_report():
        page.goto(base, wait_until='networkidle')
        page.locator('.nav[data-view="lab"]').click()
        page.wait_for_selector(f'#lab-report-select option[value="{identity}"]', state='attached')
        page.select_option('#lab-report-select', identity)
        page.wait_for_selector('.lab-limit-notice')

    def focused_value():
        return page.evaluate('()=>document.activeElement?.name==="lab-report-limit"?document.activeElement.value:null')

    try:
        open_report()
        notice = page.locator('.lab-limit-notice')
        assert notice.locator('p').inner_text() == 'This report kept 120 findings and did not keep 30 more.'
        assert notice.locator('li').count() == 0
        lists = check_list_notices(page, base, store, output)
        page.select_option('#lab-report-select', identity)
        page.wait_for_function('()=>document.querySelector(".lab-limit-notice p")?.textContent.startsWith("This report kept 120 ")')
        assert page.locator('#lab-report-limit-summary').inner_text() == 'Findings kept per list: 50,000'
        assert page.locator('#lab-report-limit').get_attribute('open') is None
        notice.locator('button').click()
        assert page.locator('#lab-report-limit').get_attribute('open') is not None
        assert focused_value() == '50000'
        labels = page.locator('.lab-limit-choice')
        assert labels.count() == 4
        texts = [labels.nth(i).inner_text() for i in range(4)]
        for text, count in zip(texts, ('50,000', '100,000', '250,000', '500,000')):
            assert text.startswith(count + ' findings'), texts
            assert 'Each list that reaches this limit takes ' in text and 'Sorting or searching that many findings' in text, text
        assert 'Default' in texts[0] and all('Default' not in text for text in texts[1:]), texts
        # Memory is part of the cost: a check holds the findings it keeps until the report is saved.
        assert ' to 103.8 MiB on disk, 23.4 MiB to 106.3 MiB of memory while the check runs, and about 1.5 s to save' \
            in texts[0], texts[0]
        assert ' to 1 GiB on disk, 233.7 MiB to 1 GiB of memory while the check runs, and about 13 s to save' in texts[3], texts[3]
        assert 'peak memory' not in page.locator('#lab-report-limit fieldset').inner_text()
        scope = page.locator('#lab-report-limit-scope').inner_text()
        assert scope.startswith('The limit applies to each list a check keeps:') and 'at most 300,000 files' in scope, scope
        # The keyboard moves the choice; the new limit is saved, announced and keeps focus.
        page.keyboard.press('ArrowDown')
        status = page.locator('#lab-report-status')
        page.wait_for_function('()=>document.querySelector("#lab-report-status").textContent.includes("100,000")')
        assert status.get_attribute('role') == 'status'
        assert status.inner_text() == 'New reports keep up to 100,000 findings in each list.'
        assert focused_value() == '100000'
        assert page.locator('#lab-report-limit-summary').inner_text() == 'Findings kept per list: 100,000'
        assert store.setting('report_row_limit') == 100_000
        open_report()
        assert page.locator(choices + ':checked').get_attribute('value') == '100000'
        page.locator('#lab-report-limit summary').click()
        page.locator('.lab-report').screenshot(path=str(output / 'report-limits-1440.png'))
        for language, width in (('en', 390), ('ar', 1440), ('ar', 390)):
            page.set_viewport_size({'width': width, 'height': 900})
            if page.evaluate('document.documentElement.lang') != language:
                page.select_option('#language', language)
                page.wait_for_function('(code)=>document.documentElement.lang===code', arg=language)
                page.wait_for_function("document.documentElement.dataset.languageBusy !== 'true'")
            assert no_overflow(page), (language, width)
            page.locator('#lab-report-limit').scroll_into_view_if_needed()
            page.locator('.lab-report').screenshot(path=str(output / f'report-limits-{language}-{width}.png'))
        assert page.evaluate('document.documentElement.dir') == 'rtl'
        label = messages['ar']['Findings kept per list: {count}'].split('{count}')[0].strip()
        assert page.locator('#lab-report-limit-summary').inner_text().startswith(label)
        assert page.locator('#lab-report-limit legend').inner_text() == messages['ar']['Findings kept per list']
        # The count line above the rows is in the page's language too.
        assert messages['ar']['{count} findings'].replace('{count}', '').strip() in page.locator('#lab-report-count').inner_text()
        assert page.locator('#lab-report-status').inner_text() == ''
        page.select_option('#language', 'en')
        page.wait_for_function("document.documentElement.lang==='en' && document.documentElement.dataset.languageBusy !== 'true'")
        page.set_viewport_size({'width': 1440, 'height': 1000})
        page.locator(choices + '[value="50000"]').check()
        page.wait_for_function('()=>document.querySelector("#lab-report-status").textContent.includes("50,000")')
        assert store.setting('report_row_limit') == 50_000
        deletion = check_deletion(page, base, store, output, messages, identity)
        assert not errors, errors
        return {'limit_choices': 4, 'costs_shown': True, 'keyboard_change': True, 'status_announced': True,
                'over_limit_notice': True, 'widths': [1440, 390], 'rtl': True, 'synthetic': True, **lists, **deletion}
    finally:
        context.close()
        # Leaves the shared invented store as the other checks expect it.
        with sqlite3.connect(store.path) as db:
            for table in ('report_rows', 'report_facets'):
                db.execute('DELETE FROM ' + table + ' WHERE report_id=?', (identity,))
            db.execute('DELETE FROM reports WHERE id=?', (identity,))


def report_ids(store):
    with sqlite3.connect(store.path) as db:
        return {row[0] for row in db.execute('SELECT id FROM reports')}


def check_deletion(page, base, store, output, messages, kept):
    """Delete one chosen report through its confirmation; a report that saved work uses is kept."""
    victim = store.save_report('formats', [], {'name': 'deleted'}, invented_rows(30))['id']
    others = report_ids(store) - {victim}
    dialog = page.locator('#lab-delete-dialog')

    def choose(identity):
        page.goto(base, wait_until='networkidle')
        page.locator('.nav[data-view="lab"]').click()
        page.wait_for_selector(f'#lab-report-select option[value="{identity}"]', state='attached')
        page.select_option('#lab-report-select', identity)
        page.wait_for_selector('#lab-report-delete:not([hidden])')

    def open_dialog():
        with page.expect_response(lambda r: r.url.endswith('/delete-preview')):
            page.locator('#lab-report-delete').click()
        page.wait_for_selector('#lab-delete-dialog[open]')

    def active_id():
        return page.evaluate('()=>document.activeElement?.id')

    def described():
        return dialog.get_attribute('aria-describedby').split()

    choose(victim)
    open_dialog()
    assert active_id() == 'lab-delete-cancel'
    # The dialog's description includes what deleting does to the database file.
    assert described() == ['lab-delete-report', 'lab-delete-scope', 'lab-delete-space'], described()
    assert page.locator('#lab-delete-name').inner_text().startswith('formats · ')
    # The kind and the time keep their own direction on a right-to-left page.
    assert page.locator('#lab-delete-name > bdi').count() == 2
    assert page.locator('#lab-delete-size').inner_text().startswith('30 findings · about ')
    space = page.locator('#lab-delete-space').inner_text()
    assert space.startswith('The database file (') or space.startswith('The disk has less than'), space
    assert page.locator('#lab-delete-blocked').is_hidden() and page.locator('#lab-delete-confirm').is_enabled()
    page.keyboard.press('Escape')
    page.wait_for_selector('#lab-delete-dialog:not([open])', state='attached')
    assert active_id() == 'lab-report-delete'
    assert victim in report_ids(store)
    for language, width in (('ar', 390), ('en', 390)):
        page.set_viewport_size({'width': width, 'height': 800})
        page.select_option('#language', language)
        page.wait_for_function(
            "(code)=>document.documentElement.lang===code && document.documentElement.dataset.languageBusy !== 'true'",
            arg=language)
        open_dialog()
        assert page.locator('#lab-delete-title').inner_text() == messages[language]['Delete this report?']
        assert dialog.evaluate('(node)=>node.scrollWidth<=node.clientWidth+1 && node.getBoundingClientRect().right<=innerWidth')
        dialog.screenshot(path=str(output / f'report-delete-{language}-{width}.png'))
        page.locator('#lab-delete-cancel').click()
    page.set_viewport_size({'width': 1440, 'height': 1000})
    # Confirmed: only this report goes, the status says what happened to the file, focus moves to the list.
    open_dialog()
    page.locator('#lab-delete-confirm').click()
    page.wait_for_function('()=>document.querySelector("#lab-report-status").textContent.startsWith("Report deleted.")')
    status = page.locator('#lab-report-status').inner_text()
    assert report_ids(store) == others, (report_ids(store), others)
    assert active_id() == 'lab-report-select'
    assert page.locator(f'#lab-report-select option[value="{victim}"]').count() == 0
    assert page.locator('#lab-report-select').input_value() in others
    # A report that a saved journey starts to use after its preview is refused at the confirmation; after the
    # error is dismissed, focus is back on the button that opened the dialog.
    plans = store.setting('journey_plans')
    try:
        choose(kept)
        open_dialog()
        store.set_setting('journey_plans', {**(plans or {}), 'f' * 32: {'kind': 'migration', 'updated': '2026-12-04',
                                                                        'report': {'id': kept}}})
        page.locator('#lab-delete-confirm').click()
        toast = page.locator('#toast[data-severity="error"]')
        toast.wait_for(state='visible')
        assert 'Saved investigations' in toast.inner_text(), toast.inner_text()
        toast.get_by_role('button', name='Dismiss').click()
        page.wait_for_selector('#toast', state='hidden')
        assert active_id() == 'lab-report-delete', active_id()
        # The same report, now in use: the dialog says why and by which journey, in the page's language.
        open_dialog()
        blocked = page.locator('#lab-delete-blocked')
        assert blocked.is_visible() and 'Saved investigations' in blocked.inner_text(), blocked.inner_text()
        assert 'Used by these journeys: Migrate a library' in blocked.inner_text(), blocked.inner_text()
        assert described() == ['lab-delete-report', 'lab-delete-scope', 'lab-delete-space', 'lab-delete-blocked']
        assert page.locator('#lab-delete-confirm').is_disabled()
        page.locator('#lab-delete-cancel').click()
        assert active_id() == 'lab-report-delete'
        page.select_option('#language', 'de')
        page.wait_for_function("document.documentElement.lang==='de' && document.documentElement.dataset.languageBusy !== 'true'")
        open_dialog()
        users = messages['de']['Used by these journeys: {names}'].replace('{names}', messages['de']['Migrate a library'])
        assert users in blocked.inner_text(), blocked.inner_text()
        page.locator('#lab-delete-cancel').click()
        page.select_option('#language', 'en')
        page.wait_for_function("document.documentElement.lang==='en' && document.documentElement.dataset.languageBusy !== 'true'")
    finally:
        if plans is None:
            with sqlite3.connect(store.path) as db:
                db.execute("DELETE FROM settings WHERE name='journey_plans'")
        else:
            store.set_setting('journey_plans', plans)
    assert kept in report_ids(store)
    return {'delete_confirmation': True, 'delete_focus': True, 'delete_status': status, 'delete_blocked_when_used': True,
            'delete_refusal_focus': True, 'delete_users_translated': True, 'delete_rtl_390': True}

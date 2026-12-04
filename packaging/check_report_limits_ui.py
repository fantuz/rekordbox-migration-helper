"""Findings kept per report in Library lab, with invented reports only."""
from pathlib import Path
import sqlite3


def invented_rows(count):
    return [{'section': 'artist_roles', 'severity': 'info', 'title': f'Invented track {i}', 'artist': 'Invented artist',
             'track_id': str(i), 'detail': 'Invented finding'} for i in range(count)]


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
        assert page.locator('#lab-report-limit-summary').inner_text() == 'Findings kept per report: 50,000'
        assert page.locator('#lab-report-limit').get_attribute('open') is None
        notice.locator('button').click()
        assert page.locator('#lab-report-limit').get_attribute('open') is not None
        assert focused_value() == '50000'
        labels = page.locator('.lab-limit-choice')
        assert labels.count() == 4
        texts = [labels.nth(i).inner_text() for i in range(4)]
        for text, count in zip(texts, ('50,000', '100,000', '250,000', '500,000')):
            assert text.startswith(count + ' findings'), texts
            assert 'on disk per report. Saving takes up to' in text and 'sorting or searching up to' in text, text
        assert 'Default' in texts[0] and all('Default' not in text for text in texts[1:]), texts
        assert '1 GiB' in texts[3] and '15 s' in texts[3], texts[3]
        # The keyboard moves the choice; the new limit is saved, announced and keeps focus.
        page.keyboard.press('ArrowDown')
        status = page.locator('#lab-report-status')
        page.wait_for_function('()=>document.querySelector("#lab-report-status").textContent.includes("100,000")')
        assert status.get_attribute('role') == 'status'
        assert status.inner_text() == 'New reports keep up to 100,000 findings.'
        assert focused_value() == '100000'
        assert page.locator('#lab-report-limit-summary').inner_text() == 'Findings kept per report: 100,000'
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
        label = messages['ar']['Findings kept per report: {count}'].split('{count}')[0].strip()
        assert page.locator('#lab-report-limit-summary').inner_text().startswith(label)
        assert page.locator('#lab-report-limit legend').inner_text() == messages['ar']['Findings kept per report']
        assert page.locator('#lab-report-status').inner_text() == ''
        page.select_option('#language', 'en')
        page.wait_for_function("document.documentElement.lang==='en' && document.documentElement.dataset.languageBusy !== 'true'")
        page.set_viewport_size({'width': 1440, 'height': 1000})
        page.locator(choices + '[value="50000"]').check()
        page.wait_for_function('()=>document.querySelector("#lab-report-status").textContent.includes("50,000")')
        assert store.setting('report_row_limit') == 50_000
        assert not errors, errors
        return {'limit_choices': 4, 'costs_shown': True, 'keyboard_change': True, 'status_announced': True,
                'over_limit_notice': True, 'widths': [1440, 390], 'rtl': True, 'synthetic': True}
    finally:
        context.close()
        # Leaves the shared invented store as the other checks expect it.
        with sqlite3.connect(store.path) as db:
            for table in ('report_rows', 'report_facets'):
                db.execute('DELETE FROM ' + table + ' WHERE report_id=?', (identity,))
            db.execute('DELETE FROM reports WHERE id=?', (identity,))

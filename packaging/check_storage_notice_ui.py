"""Real-browser check of the full data disk notice, using rewritten local responses only.

``check_browser_languages.py`` runs it against its synthetic app. The status reply is changed
to report a full disk; no file on the computer is filled.
"""

from pathlib import Path

from localization import catalogues
import storage_errors

ROOT = Path(__file__).resolve().parents[1]

FOLDER = '/synthetic/Library Workbench/data'


def check_storage_notice_ui(browser, base, output):
    from playwright.sync_api import expect

    messages = catalogues(ROOT / 'static')
    context = browser.new_context(locale='en-US', viewport={'width': 1440, 'height': 1000})
    context.add_init_script("localStorage.setItem('library-workbench.language.v1','en')")
    page = context.new_page()
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    disk = {'full': True}

    def status(route):
        response = route.fetch()
        body = response.json()
        if disk['full']:
            body.update(desktop=True, storage={'data_dir': FOLDER, 'free_bytes': 0, 'low': True})
        route.fulfill(response=response, json=body)

    context.route('**/api/status', status)
    try:
        page.goto(base, wait_until='networkidle')
        notice = page.locator('#storage-notice')
        expect(notice).to_be_visible()
        expect(notice).to_have_attribute('role', 'alert')
        expected = storage_errors.FULL.format(path=FOLDER, free='0 B')
        expect(page.locator('#storage-notice-text')).to_have_text(expected)
        # The page keeps its action token and its Stop button while the disk is full.
        assert page.evaluate('typeof token==="string" && token.length>20')
        expect(page.locator('#stop-desktop')).to_be_visible()
        page.select_option('#language', 'de')
        page.wait_for_function('document.documentElement.dataset.languageBusy!=="true"')
        expect(page.locator('#storage-notice-text')).to_have_text(
            messages['de'][storage_errors.FULL].format(path=FOLDER, free='0 B')
        )
        expect(page.locator('#storage-retry')).to_have_text(messages['de']['Retry'])
        # A reply that names the disk is shown in the chosen language.
        params = {'path': FOLDER, 'free': '0 bytes'}
        page.route(
            '**/api/discovery?storage-check=1',
            lambda route: route.fulfill(
                status=507,
                json={
                    'error': storage_errors.FULL.format(**params),
                    'error_key': storage_errors.FULL,
                    'error_params': params,
                },
            ),
        )
        shown = page.evaluate(
            "api('/api/discovery?storage-check=1',{feedback:false}).then(()=>'',error=>error.message)"
        )
        assert shown == messages['de'][storage_errors.FULL].format(**params), shown
        page.select_option('#language', 'ar')
        page.wait_for_function('document.documentElement.dataset.languageBusy!=="true"')
        assert page.locator('#storage-notice-text bdi').first.get_attribute('dir') == 'auto'
        for width in (1440, 390):
            page.set_viewport_size({'width': width, 'height': 900})
            assert page.evaluate('document.documentElement.scrollWidth<=window.innerWidth+1'), width
        page.screenshot(path=str(Path(output) / 'storage-notice-ar.png'))
        page.select_option('#language', 'en')
        page.set_viewport_size({'width': 1440, 'height': 1000})
        # Retry clears the notice once there is room again.
        disk['full'] = False
        page.locator('#storage-retry').click()
        expect(notice).to_be_hidden()
        assert not errors, errors
        return {'notice': True, 'token_kept': True, 'stop_visible': True, 'translated': True, 'retry_clears': True}
    finally:
        context.close()

"""Check the Library history view and the track History section in a real browser; synthetic data only."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright
from ui_policy import PolicyWatch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from analyzer import analyze_folder  # noqa: E402
import history_fixture  # noqa: E402

REPORT = 'd' * 32


def exercise(browser, base, output):
    context = browser.new_context(locale='en-US', timezone_id='Europe/Zurich', viewport={'width': 1280, 'height': 900})
    context.add_init_script("localStorage.setItem('library-workbench.language.v1','en')")
    page = context.new_page()
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    try:
        page.goto(base, wait_until='networkidle')
        page.locator('.nav[data-view="library-history"]').click()
        view = page.locator('#view-library-history')
        expect(view).to_be_visible()
        expect(page.locator('#page-title')).to_have_text('Library history')
        timeline = page.locator('#library-history-timeline')
        for label in ('here', 'elsewhere', 'unknown'):
            expect(timeline.locator('rect.lh-bar[data-label="' + label + '"]').first).to_be_attached()
        assert (
            timeline.locator('rect.lh-bar[data-label="elsewhere"]')
            .first.get_attribute('fill')
            .startswith('url(#lh-hatch-')
        )
        assert timeline.locator('rect.lh-bar[data-label="unknown"]').first.get_attribute('fill') == 'none'
        assert timeline.locator('rect.lh-bar title').count() >= 3
        expect(page.locator('#library-history-size path[data-series="cloud"]')).to_be_attached()

        raw = page.locator('#library-history-batches tr[data-kind="removed_cloud"][data-label="here"]')
        expect(raw).to_have_count(1)
        expect(raw).to_contain_text('16:57')
        expect(raw.locator('.lh-where')).to_have_text('here')
        morning = page.locator('#library-history-batches tr[data-label="unknown"]', has_text='start not recorded')
        expect(morning.first).to_be_visible()

        raw.get_by_role('button', name='Open', exact=True).click()
        entry = page.locator('#library-history-detail tr[data-entry="raw"]')
        expect(entry).to_be_visible()
        entry.get_by_role('button', name='History', exact=True).click()
        dialog = page.locator('#library-history-entry')
        expect(dialog).to_be_visible()
        expect(dialog).to_contain_text('removed here')
        expect(dialog).to_contain_text('Wrong File')
        expect(dialog).to_contain_text('added to the collection')
        page.screenshot(path=str(output / 'library-history.png'), full_page=True)
        dialog.locator('#library-history-entry-close').click()
        expect(dialog).to_be_hidden()

        plan = output / 'plan.json'
        plan.write_text(json.dumps(['raw', 'local']), encoding='utf-8')
        with page.expect_file_chooser() as chooser:
            raw.get_by_role('button', name='Check against a plan', exact=True).click()
        chooser.value.set_files(str(plan))
        guard = page.locator('#library-history-guard')
        expect(guard.locator('[data-lh-guard="listable"]')).to_have_text('Safe to list: 1')
        expect(guard.locator('[data-lh-guard="not_active"]')).to_have_text('Already removed or not in this capture: 1')
        with page.expect_download() as downloaded:
            page.locator('#library-history-guard-xml').click()
        assert b'edited.mp3' in Path(downloaded.value.path()).read_bytes()
        page.locator('#library-history-where input[value="here"]').uncheck()
        expect(page.locator('#library-history-batches tr[data-label="here"]')).to_have_count(0)
        page.locator('#library-history-where input[value="here"]').check()
        expect(raw).to_have_count(1)

        with page.expect_request(
            lambda request: urlsplit(request.url).path == '/api/history/settings' and request.method == 'POST'
        ) as saved:
            page.locator('#library-history-auto').uncheck()
        assert json.loads(saved.value.post_data) == {'auto_capture': False}
        expect(page.locator('#library-history-summary')).to_contain_text('Off')

        page.evaluate("source=>openTrackDetailsFromSource(source,'keep_raw')", 'capture:' + REPORT)
        details = page.locator('#track-detail-dialog')
        expect(details).to_be_visible()
        # The fixture's active entries have no StockDate, so the section shows their copies only.
        expect(details.locator('#track-history-panel')).to_have_attribute('open', '')
        expect(details.locator('#track-detail-history')).to_contain_text('Copies')
        expect(details.locator('#track-detail-history')).to_contain_text('Edited Here')
        small = page.evaluate(
            """()=>[...document.querySelectorAll('#view-library-history *')].filter(el=>el.offsetParent&&el.childElementCount===0&&el.textContent.trim()&&parseFloat(getComputedStyle(el).fontSize)<12).map(el=>el.textContent.trim().slice(0,30))"""
        )
        assert not small, small
        assert not errors, errors
        return {
            'timeline_patterns': True,
            'here_batch': True,
            'start_not_recorded': True,
            'entry_history': True,
            'plan_guard': True,
            'settings_post': True,
            'track_history': True,
            'text_at_least_12px': True,
        }
    finally:
        context.close()


def check(browser_name, output, browser_path=None):
    output.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix='workbench-library-history-') as directory:
        root = Path(directory)
        source = root / 'rekordbox'
        history_fixture.thirteenth_december(source)
        data = root / 'data'
        report = analyze_folder(
            str(source),
            data / 'analyzers' / REPORT,
            lambda *_: None,
            snapshot_root=root / 'temporary',
            history_store_path=data / 'workbench-sidecar.sqlite3',
        )
        assert report['history_available'], report['messages']
        env = {**os.environ, 'LIBRARY_WORKBENCH_DATA_DIR': str(data), 'LIBRARY_WORKBENCH_DISABLE_MUSICBRAINZ': '1'}
        with (root / 'application.log').open('w+') as log:
            with subprocess.Popen(
                [sys.executable, str(ROOT / 'desktop_launcher.py'), '--port', '0', '--no-browser'],
                env=env,
                stdout=log,
                stderr=subprocess.STDOUT,
            ) as process:
                try:
                    instance = data / 'instance.json'
                    deadline = time.monotonic() + 25
                    while not instance.is_file():
                        if process.poll() is not None or time.monotonic() > deadline:
                            log.seek(0)
                            raise RuntimeError(log.read())
                        time.sleep(0.1)
                    base = json.loads(instance.read_text(encoding='utf-8'))['url']
                    with sync_playwright() as playwright:
                        options = {'executable_path': browser_path} if browser_path else {}
                        browser = getattr(playwright, browser_name).launch(**options)
                        policy = PolicyWatch(browser)
                        result = exercise(browser, base, output)
                        policy.check()
                        browser.close()
                finally:
                    process.terminate()
                    try:
                        process.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=10)
    (output / 'library-history-ui.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--browser', choices=['chromium', 'firefox', 'webkit'], default='chromium')
    parser.add_argument('--browser-path')
    parser.add_argument('--output', type=Path, default=ROOT / 'ci-output' / 'library-history')
    args = parser.parse_args()
    print(json.dumps(check(args.browser, args.output, args.browser_path), indent=2))
    print('Library history checks passed: timeline patterns, batches, entry history, settings and track history.')

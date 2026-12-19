"""Real-browser check of Check audio against its beat grid: consent before any download, results and Stop.

The server runs in this process, so the model files come from a stand-in fetcher that serves synthetic
pickles with small random weights; nothing leaves the computer. The library is a generated XML + ZIP
pair whose tracks point at generated click tracks. FFmpeg must be installed, as for decoded playback.
"""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory
import threading

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

TRACKS = (
    ('801', 'On The Grid', 120.0, 120.0, 0.25),
    ('802', 'Shifted Grid', 120.0, 120.0, 0.31),
    ('803', 'Other Tempo', 126.0, 120.0, 0.25),
    ('804', 'Missing File', None, 120.0, 0.25),
    ('805', 'Second Click', 120.0, 120.0, 0.25),
    ('806', 'Third Click', 120.0, 120.0, 0.25),
)
LEAF_TEXT = """root=>[...root.querySelectorAll('*')].filter(el=>el.offsetParent&&el.childElementCount===0&&
  el.textContent.trim()&&parseFloat(getComputedStyle(el).fontSize)<12).map(el=>el.textContent.trim().slice(0,40))"""


def check_audio_grid_ui(browser, base, root, output, downloads, model_folder, fixture):
    from playwright.sync_api import expect

    sources = [fixture['xml'], fixture['backup'], *sorted(fixture['music'].iterdir())]
    before = {path: sha256(path.read_bytes()).digest() for path in sources}
    context = browser.new_context(locale='en-US', viewport={'width': 1280, 'height': 1000})
    context.add_init_script("localStorage.setItem('library-workbench.language.v1','en')")
    page = context.new_page()
    errors, download_posts = [], []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.on(
        'request', lambda r: download_posts.append(r.url) if r.url.endswith('/api/audio-grid/model/download') else None
    )
    card = page.locator('#audio-grid')

    def open_checks():
        page.locator('.nav[data-view="lab"]').click()
        page.locator('[data-lab-tab="checks"]').click()
        expect(card).to_be_visible()

    try:
        page.goto(base, wait_until='networkidle')
        open_checks()
        expect(page.locator('#audio-grid-model')).to_contain_text('not downloaded')
        expect(page.locator('#audio-grid-import')).to_be_visible()

        # Import the generated XML + ZIP pair from its local paths.
        page.locator('#audio-grid-import').click()
        page.locator('[data-import-mode="local"]').click()
        page.locator('#local-zip').fill(str(fixture['backup']))
        page.locator('#local-xml').fill(str(fixture['xml']))
        page.locator('#local-import-form button[type="submit"]').click()
        page.locator('#preparation-later').click()
        open_checks()
        expect(page.locator('#audio-grid-form')).to_be_visible()
        expect(page.locator('#audio-grid-run')).to_be_disabled()

        # A status request that fails is shown in the card, which still offers Download and Remove.
        def failing(route):
            route.fulfill(status=500, json={'error': 'Synthetic status failure'})

        page.route('**/api/audio-grid/model', failing)
        page.locator('.nav[data-view="start"]').click()
        open_checks()
        expect(page.locator('#audio-grid-model')).to_contain_text('Synthetic status failure')
        expect(page.locator('#audio-grid-download')).to_be_enabled()
        expect(page.locator('#audio-grid-remove')).to_be_visible()
        page.unroute('**/api/audio-grid/model', failing)
        page.locator('.nav[data-view="start"]').click()
        open_checks()
        expect(page.locator('#audio-grid-model')).to_contain_text('not downloaded')
        expect(page.locator('#audio-grid-remove')).to_be_hidden()

        # The dialog names the files, the source and the licence before anything is downloaded.
        page.locator('#audio-grid-download').click()
        dialog = page.locator('#audio-grid-consent')
        expect(dialog).to_be_visible()
        expect(dialog).to_contain_text('github.com/CPJKU/madmom_models')
        expect(dialog).to_contain_text('7e3dc1b')
        expect(dialog).to_contain_text('CC BY-NC-SA 4.0')
        expect(dialog).to_contain_text('non-commercial')
        expect(dialog.locator('#audio-grid-consent-files li')).to_have_count(3)
        link = dialog.get_by_role('link', name='Read the licence ↗')
        expect(link).to_have_attribute('href', 'https://creativecommons.org/licenses/by-nc-sa/4.0/')
        confirm = page.locator('#audio-grid-consent-confirm')
        expect(confirm).to_be_disabled()
        assert (
            page.locator('#audio-grid-consent label.audio-grid-option').evaluate(
                'el=>el.getBoundingClientRect().height'
            )
            >= 40
        )
        dialog.screenshot(path=str(output / 'audio-grid-consent.png'))
        page.locator('#audio-grid-consent-cancel').click()
        expect(dialog).to_be_hidden()
        assert download_posts == [] and downloads.requests == [], (download_posts, downloads.requests)

        page.locator('#audio-grid-download').click()
        page.locator('#audio-grid-consent-accept').check()
        expect(confirm).to_be_enabled()
        assert download_posts == [] and downloads.requests == [], 'nothing may be requested before consent'
        with page.expect_response(lambda r: r.url.endswith('/api/audio-grid/model/download')) as answer:
            confirm.click()
        assert answer.value.ok, answer.value.text()
        expect(page.locator('#audio-grid-model')).to_contain_text('downloaded and verified', timeout=30000)
        assert len(downloads.requests) == 3 and len(download_posts) == 1, (downloads.requests, download_posts)
        assert (model_folder / 'manifest.json').is_file()
        expect(page.locator('#audio-grid-remove')).to_be_visible()

        # Choose tracks.
        page.locator('#audio-grid-search button[type="submit"]').click()
        rows = page.locator('#audio-grid-tracks label.audio-grid-track')
        expect(rows).to_have_count(len(TRACKS))
        assert rows.evaluate_all('els=>els.every(el=>el.getBoundingClientRect().height>=40)')
        page.locator('#audio-grid-select-shown').click()
        expect(page.locator('#audio-grid-selected')).to_have_text('Selected tracks: 6')
        small = card.evaluate(LEAF_TEXT)
        assert not small, small

        # Stop ends the job at its next safe checkpoint and saves no report.
        page.locator('#audio-grid-run').click()
        cancel = page.locator('#progress-cancel')
        expect(cancel).to_be_visible(timeout=20000)
        expect(page.locator('#progress-label')).to_contain_text('Checking audio against beat grids')
        cancel.click()
        expect(page.locator('#toast')).to_contain_text('Operation cancelled', timeout=30000)
        reports = page.evaluate("api('/api/lab').then(info=>info.reports.filter(r=>r.kind==='audio grid').length)")
        assert reports == 0, reports

        # A full run of two tracks: one heard, one without a file.
        page.locator('#audio-grid-clear').click()
        for title in ('On The Grid', 'Missing File'):
            rows.filter(has_text=title).locator('input').check()
        expect(page.locator('#audio-grid-selected')).to_have_text('Selected tracks: 2')
        with page.expect_response(lambda r: r.url.endswith('/api/audio-grid/check')) as started:
            page.locator('#audio-grid-run').click()
        assert started.value.ok, started.value.text()
        expect(page.locator('#audio-grid-status')).to_contain_text('Tracks checked: 2', timeout=60000)
        results = page.locator('#lab-report-rows tbody tr')
        expect(results).to_have_count(2)
        expect(page.locator('#lab-report-rows')).to_contain_text(
            'Could not check: No readable local audio file at the recorded paths.'
        )
        expect(page.locator('#lab-report-summary')).to_contain_text('Tracks checked')
        options = page.locator('#lab-report-section option').all_inner_texts()
        assert 'Could not check · 1' in options, options
        page.locator('#lab-report-section').select_option('grid_not_checked')
        expect(results).to_have_count(1)
        expect(results).to_contain_text('Missing File')
        expect(page.locator('#lab-report-download')).to_have_attribute(
            'href', re.compile(r'/api/lab/reports/[0-9a-f]+/download')
        )
        page.locator('#lab-report-section').select_option('')
        expect(results).to_have_count(2)
        page.locator('.lab-report').screenshot(path=str(output / 'audio-grid-report.png'))
        saved = page.evaluate("api('/api/lab').then(info=>info.reports.find(r=>r.kind==='audio grid'))")
        assert saved['summary']['tracks_checked'] == 2 and saved['sources'][0].startswith('session:'), saved

        # The findings follow the interface language.
        page.select_option('#language', 'de')
        page.wait_for_function('document.documentElement.dataset.languageBusy!=="true"')
        expect(page.locator('#lab-report-rows')).to_contain_text('Nicht prüfbar:')
        expect(card).to_contain_text('Audio mit dem Beatgrid abgleichen')
        page.select_option('#language', 'en')
        page.wait_for_function('document.documentElement.dataset.languageBusy!=="true"')

        # Removing the model asks first and deletes only its folder.
        page.locator('#audio-grid-remove').click()
        expect(page.locator('#audio-grid-remove-dialog')).to_be_visible()
        page.locator('#audio-grid-remove-confirm').click()
        expect(page.locator('#audio-grid-model')).to_contain_text('not downloaded')
        assert not model_folder.exists()
        expect(page.locator('#audio-grid-run')).to_be_disabled()

        assert {path: sha256(path.read_bytes()).digest() for path in sources} == before
        assert not errors, errors
        return {
            'consent_before_download': True,
            'requests_after_consent': len(downloads.requests),
            'stop_saved_no_report': True,
            'results_rows': 2,
            'section_filter': True,
            'translated': True,
            'model_removed': True,
            'sources_unchanged': True,
            'failed_status_recovers': True,
        }
    except Exception:
        page.screenshot(path=str(output / 'audio-grid-failure.png'), full_page=True)
        raise
    finally:
        context.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--browser', default='chromium', choices=('chromium', 'firefox', 'webkit'))
    parser.add_argument('--output', default='ci-output/audio-grid')
    parser.add_argument('--headed', action='store_true')
    args = parser.parse_args()
    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix='workbench-audio-grid-ui-') as directory:
        root = Path(directory)
        # The data folder and the download switch are read when the app is imported.
        os.environ['LIBRARY_WORKBENCH_DATA_DIR'] = str(root / 'data')
        os.environ['LIBRARY_WORKBENCH_BEAT_MODEL_DOWNLOAD'] = '1'
        import app as owner
        import beat_models
        import ffmpeg_decoder
        from test_audio_grid_check import create_audio_grid_fixture
        from test_beat_models import LICENCE_TEXT, Downloads, madmom_pickle, pins
        from test_beat_tracker import synthetic_weights

        if ffmpeg_decoder.locate() is None:
            raise SystemExit('Install FFmpeg first: the check decodes its click tracks with it.')
        payloads = [madmom_pickle(synthetic_weights(7)), madmom_pickle(synthetic_weights(8)), LICENCE_TEXT]
        downloads = Downloads(payloads)
        # Synthetic pins and a stand-in fetcher: the real addresses are requested from nowhere.
        beat_models.FILES = pins(payloads)
        beat_models.fetch = downloads
        fixture = create_audio_grid_fixture(root / 'inputs', TRACKS)
        from playwright.sync_api import sync_playwright
        from werkzeug.serving import make_server
        from ui_policy import PolicyWatch

        server = make_server('127.0.0.1', 0, owner.app, threaded=True)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            with sync_playwright() as playwright:
                browser = getattr(playwright, args.browser).launch(headless=not args.headed)
                policy = PolicyWatch(browser)
                result = check_audio_grid_ui(
                    browser,
                    'http://127.0.0.1:%d' % server.server_port,
                    root,
                    output,
                    downloads,
                    owner.DATA / beat_models.FOLDER,
                    fixture,
                )
                policy.check()
                browser.close()
        finally:
            server.shutdown()
    (output / 'audio-grid-ui.json').write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')
    print('Audio grid UI passed:', json.dumps(result))


if __name__ == '__main__':
    main()

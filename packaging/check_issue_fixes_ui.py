"""Regression smoke for navigation, visible failures and valid evidence actions."""
import argparse
import json
import os
import re
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

from playwright.sync_api import expect, sync_playwright
from ui_policy import PolicyWatch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from metadata_export import track
from workbench_store import Store


def check(browser_name, browser_path=None):
    with TemporaryDirectory(prefix='workbench-issue-ui-') as temp:
        root = Path(temp)
        data = root / 'data'
        store = Store(data / 'workbench-sidecar.sqlite3')
        library = {
            'schema': 1, 'scope_key': 'test:issue-ui', 'source_kind': 'Synthetic issue fixture',
            'tracks': [track({'id': 'one', 'title': 'Issue fixture', 'artist': 'Synthetic artist'})],
            'playlists': [{'id': 'p1', 'name': 'Test playlist', 'tracks': ['one']}],
            'histories': [], 'capabilities': {'playlist_order': True},
        }
        identity = store.save_snapshot(library, 'Regression fixture')['id']
        capture_id = 'd' * 32
        capture = data / 'analyzers' / capture_id
        capture.mkdir(parents=True)
        (capture / 'report.json').write_text(json.dumps({
            'id': capture_id, 'format': 'Regression fixture', 'created': '2026-01-01T00:00:00+00:00',
        }), encoding='utf-8')
        (capture / 'metadata.json').write_text(json.dumps(library), encoding='utf-8')
        env = {**os.environ, 'LIBRARY_WORKBENCH_DATA_DIR': str(data)}
        with (root / 'application.log').open('w+') as log:
            with subprocess.Popen([sys.executable, str(ROOT / 'desktop_launcher.py'), '--port', '0', '--no-browser'],
                                  env=env, stdout=log, stderr=subprocess.STDOUT) as process:
                try:
                    instance = data / 'instance.json'
                    start = time.monotonic()
                    while not instance.is_file():
                        if process.poll() is not None or time.monotonic() - start > 25:
                            log.seek(0)
                            raise RuntimeError(log.read())
                        time.sleep(.1)
                    base = json.loads(instance.read_text(encoding='utf-8'))['url']
                    with sync_playwright() as playwright:
                        browser = getattr(playwright, browser_name).launch(
                            **({'executable_path': browser_path} if browser_path else {}))
                        policy = PolicyWatch(browser)
                        exercise(browser, base, identity)
                        policy.check()
                        browser.close()
                finally:
                    process.terminate()
                    try:
                        process.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=10)


def exercise(browser, base, identity):
    context = browser.new_context(locale='en-US', viewport={'width': 1440, 'height': 900})
    context.add_init_script("""
        localStorage.setItem('library-workbench.language.v1','en');
        Object.defineProperty(AbortSignal,'timeout',{value:undefined,configurable:true});
    """)
    page = context.new_page()
    page.goto(base + '/#start', wait_until='networkidle')
    page.keyboard.press('Tab')
    expect(page.locator('#skip-to-content')).to_be_focused()
    page.keyboard.press('Enter')
    expect(page.locator('#page-title')).to_be_focused()
    page.locator('.nav[data-view="insights"]').press('Enter')
    expect(page.locator('#view-insights')).to_be_visible()
    expect(page.locator('#page-title')).to_be_focused()
    assert page.locator('.insights-columns').evaluate(
        'el => getComputedStyle(el).gridTemplateColumns.split(" ").length') == 1
    page.evaluate('Journeys.load()')
    source = page.locator('#journey-context-source')
    expect(source.locator('option[value^="snapshot:"]')).to_contain_text('Saved snapshot')
    expect(source.locator('option[value^="capture:"]')).to_contain_text('Captured metadata')
    context_chip = page.locator('#collection-context-current')
    expect(context_chip).to_have_text('Regression fixture')
    expect(context_chip).to_have_attribute('dir', 'auto')
    expect(context_chip).to_have_attribute('title', re.compile('Regression fixture · Saved snapshot'))
    page.evaluate("Activity.notify('Synthetic notification')")
    expect(page.locator('#toast')).to_be_visible()
    # Status notices are deliberately click-through. Enable hit testing only
    # to verify their paint order cannot be hidden under the workspace header.
    assert page.locator('#toast').evaluate("""el=>{
        el.style.pointerEvents='auto';
        const r=el.getBoundingClientRect();
        const onTop=document.elementFromPoint(r.left+r.width/2,r.top+r.height/2)===el;
        el.style.removeProperty('pointer-events');
        return onTop;
    }""")
    page.evaluate('(identity)=>Journeys.selectContext("snapshot:"+identity,true)', identity)
    page.locator('.nav[data-view="file-health"]').click()
    expect(page.locator('#file-health-state')).to_contain_text('Scan local files: Not started')
    page.locator('.nav[data-view="onetagger"]').click()
    expect(page.locator(f'#onetagger-snapshot option[value="{identity}"]')).to_be_attached()
    expect(page.locator('#view-onetagger')).to_contain_text('Issue fixture')
    page.locator('.nav[data-view="intelligence"]').click()
    page.select_option('#intelligence-source', identity)
    expect(page.locator('#intelligence-playlist option[value="p1"]')).to_be_attached()
    expect(page.locator('#intelligence-playlist option[value=""]')).to_have_text('Choose a playlist')
    for action in ('contents', 'playlists', 'session', 'evolution'):
        expect(page.locator(f'#intelligence-{action}')).to_be_disabled()
    page.select_option('#intelligence-playlist', 'p1')
    page.locator('#intelligence-contents').click()
    expect(page.locator('#intelligence-results h3')).to_have_text('Test playlist')
    for width, height in [(1440, 900), (390, 844)]:
        page.set_viewport_size({'width': width, 'height': height})
        page.locator('.nav[data-view="start"]').click()
        page.locator('#view-start').get_by_role('button', name='Import XML + ZIP', exact=True).click()
        dialog = page.locator('#import-dialog')
        expect(dialog).to_be_visible()
        dialog.locator('#zip-input').set_input_files(
            {'name':'invalid.zip','mimeType':'application/zip','buffer':b'not a ZIP archive'})
        dialog.locator('#xml-input').set_input_files(
            {'name':'collection.xml','mimeType':'text/xml','buffer':b'<DJ_PLAYLISTS><COLLECTION/></DJ_PLAYLISTS>'})
        dialog.get_by_role('button', name='Copy files and analyze').click()
        error = dialog.locator('#toast[data-severity="error"]')
        expect(error).to_contain_text('Operation failed')
        expect(error).to_be_focused()
        alert = error.get_by_role('alert')
        assert alert.evaluate('el=>{const r=el.getBoundingClientRect();return r.top>=0 && r.bottom<=innerHeight;}')
        error.get_by_role('button', name='Dismiss').click()
        expect(dialog.get_by_role('button', name='Copy files and analyze')).to_be_focused()
        dialog.locator('.close-dialog').click()
        expect(dialog).to_be_hidden()
    page.locator('.nav[data-view="docs"]').click()
    chapter = page.locator('#docs-index [data-help-doc="overview"]')
    expect(chapter).to_be_visible()
    expect(chapter).to_have_text('rekordbox Migration Helper · Library Workbench')
    notes = page.locator('#docs-index details')
    expect(notes).not_to_have_attribute('open', '')
    notes.locator('summary').click()
    release_guide = notes.locator('[data-help-doc="releasing"]')
    expect(release_guide).to_be_visible()
    release_guide.click()
    expect(page.locator('#docs-source')).to_contain_text('docs/RELEASING.md')
    context.close()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--browser', choices=('chromium', 'firefox', 'webkit'), default='chromium')
    parser.add_argument('--browser-path')
    args = parser.parse_args()
    check(args.browser, args.browser_path)
    print('Issue regressions passed: layout, keyboard, readable status, notices and valid actions.')

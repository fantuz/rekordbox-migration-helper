"""Check the real track editor, browser dismissal, and local sidecar saves."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

from playwright.sync_api import expect, sync_playwright
from ui_navigation import select_collection
from ui_policy import PolicyWatch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from metadata_export import track
from workbench_store import Store


def exercise(browser, base, snapshot):
    context = browser.new_context(locale='en-US', viewport={'width': 960, 'height': 540})
    context.add_init_script("localStorage.setItem('library-workbench.language.v1','en')")
    page = context.new_page()
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.goto(base + '/#reference', wait_until='networkidle')
    select_collection(page, '#journey-context-source', 'snapshot:' + snapshot)
    title = page.locator('[data-reference-metadata="fixture"]')
    editor = page.locator('#track-detail-dialog')
    prompt = page.locator('#track-detail-dismiss')
    close = editor.get_by_role('button', name='Close track details', exact=True)
    comment = editor.locator('#track-comment-text')
    keep = prompt.get_by_role('button', name='Keep editing', exact=True)
    discard = prompt.get_by_role('button', name='Discard changes', exact=True)
    save = prompt.get_by_role('button', name='Save', exact=True)

    def open_editor():
        title.click()
        expect(editor).to_be_visible()
        expect(editor.locator('#track-detail-title')).to_have_text('Synthetic editor fixture')

    def outside():
        bounds = editor.bounding_box()
        assert bounds and bounds['x'] > 2, bounds
        return bounds['x'] / 2, bounds['y'] + 75

    def hidden_editor():
        expect(editor).to_be_hidden()
        expect(prompt).to_be_hidden()
        expect(title).to_be_focused()

    try:
        open_editor()
        close.click()
        hidden_editor()
        open_editor()
        page.keyboard.press('Escape')
        hidden_editor()
        open_editor()
        # Only clicks that start and finish outside dismiss the modal. Dragging
        # from inside to there doesn't lose either the editor or text selection.
        header = editor.locator('.track-detail-header').bounding_box()
        page.mouse.move(header['x'] + 16, header['y'] + 14)
        page.mouse.down()
        pos = outside()
        page.mouse.move(*pos)
        page.mouse.up()
        expect(editor).to_be_visible()
        page.mouse.click(*pos)
        hidden_editor()

        page.set_viewport_size({'width': 475, 'height': 405})
        open_editor()
        scroll = editor.locator('#track-detail-scroll')
        scroll.evaluate('el=>{el.scrollTop=el.scrollHeight}')
        assert scroll.evaluate('el=>el.scrollTop > 100')
        box = close.bounding_box()
        assert box and 0 <= box['y'] < 80, box
        assert close.evaluate('e=>{const r=e.getBoundingClientRect();return document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)===e;}')
        comment.fill('Do not lose my draft')
        close.click()
        expect(prompt).to_be_visible()
        expect(keep).to_be_focused()
        keep.click()
        expect(prompt).to_be_hidden()
        expect(comment).to_have_value('Do not lose my draft')

        comment.focus()
        page.keyboard.press('Escape')
        expect(keep).to_be_focused()
        page.keyboard.press('Escape')
        expect(comment).to_be_focused()
        expect(comment).to_have_value('Do not lose my draft')
        page.mouse.click(*outside())
        expect(prompt).to_be_visible()
        discard.click()
        hidden_editor()
        open_editor()
        expect(comment).to_have_value('')

        comment.fill('Verified working comment')
        advanced = editor.locator('#track-advanced-panel')
        advanced.locator('summary').click()
        advanced.locator('#track-detail-unlock').check()
        field = advanced.locator('[data-track-edit-field="artist"]')
        expect(field).to_be_enabled()
        field.fill('Updated synthetic artist')
        page.keyboard.press('Escape')
        expect(prompt).to_be_visible()

        # A failed second field after the comment committed must not pretend
        # that the whole attempt saved or wipe the remaining field.
        overrides = '**/api/lab/overrides'
        def fail_artist(route):
            if route.request.method == 'POST' and route.request.post_data_json.get('field') == 'artist':
                route.fulfill(status=409, json={'error':'Synthetic save conflict'})
            else:
                route.continue_()

        page.route(overrides, fail_artist)
        save.click()
        expect(prompt.locator('#track-detail-dismiss-status')).to_contain_text('Synthetic save conflict')
        expect(editor).to_be_visible()
        keep.click()
        expect(comment).to_have_value('Verified working comment')
        expect(editor.locator('#track-comment-save')).to_be_disabled()
        expect(field).to_have_value('Updated synthetic artist')
        page.unroute(overrides, fail_artist)
        close.click()
        expect(prompt).to_be_visible()
        save.click()
        hidden_editor()

        open_editor()
        expect(comment).to_have_value('Verified working comment')
        editor.locator('#track-advanced-panel summary').click()
        expect(field).to_have_value('Updated synthetic artist')
        editor.locator('[data-track-rating="3"]').click()
        expect(editor.locator('[data-track-rating="3"]')).to_have_attribute('aria-pressed','true')
        expect(editor.locator('#track-rating-palette')).to_have_attribute('aria-busy','false')
        close.click()
        hidden_editor()

        # Closing with Save stages typed catalog IDs locally. It cannot
        # approve either a tag preview or a write to the original MP3.
        file_writes = []
        page.on('request',lambda request: file_writes.append(request.url)
                if request.url.endswith('/api/onetagger/catalog-ids/write') else None)
        open_editor()
        catalog = editor.locator('#track-catalog-panel')
        catalog.locator('summary').click()
        catalog.locator('#track-catalog-id').fill('123456')
        close.click()
        expect(prompt).to_be_visible()
        save.click()
        hidden_editor()
        open_editor()
        catalog.locator('summary').click()
        expect(catalog.locator('#track-catalog-id')).to_have_value('123456')
        assert not file_writes, file_writes
        close.click()
        hidden_editor()
        assert not errors, errors
    finally:
        context.close()


def check(browser_name, browser_path=None):
    with TemporaryDirectory(prefix='workbench-track-editor-') as directory:
        root = Path(directory)
        data = root / 'data'
        store = Store(data / 'workbench-sidecar.sqlite3')
        snapshot = store.save_snapshot({
            'schema':1, 'scope_key':'test:track-editor', 'source_kind':'Synthetic metadata',
            'tracks':[track({'id':'fixture','title':'Synthetic editor fixture','artist':'Original synthetic artist'})],
            'playlists':[], 'histories':[], 'capabilities':{},
        }, 'Editor regression')['id']
        env = {**os.environ, 'LIBRARY_WORKBENCH_DATA_DIR': str(data), 'LIBRARY_WORKBENCH_DISABLE_MUSICBRAINZ':'1'}
        with (root / 'application.log').open('w+') as log:
            with subprocess.Popen([sys.executable, str(ROOT / 'desktop_launcher.py'), '--port','0','--no-browser'],
                                  env=env, stdout=log, stderr=subprocess.STDOUT) as process:
                try:
                    instance = data / 'instance.json'
                    deadline = time.monotonic()+25
                    while not instance.is_file():
                        if process.poll() is not None or time.monotonic() > deadline:
                            log.seek(0)
                            raise RuntimeError(log.read())
                        time.sleep(.1)
                    base = json.loads(instance.read_text(encoding='utf-8'))['url']
                    with sync_playwright() as playwright:
                        options = {'executable_path':browser_path} if browser_path else {}
                        browser = getattr(playwright, browser_name).launch(**options)
                        policy = PolicyWatch(browser)
                        exercise(browser, base, snapshot)
                        policy.check()
                        browser.close()
                finally:
                    process.terminate()
                    try:
                        process.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=10)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--browser', choices=['chromium','firefox','webkit'], default='chromium')
    parser.add_argument('--browser-path')
    args = parser.parse_args()
    check(args.browser,args.browser_path)
    print('Track editor checks passed: sticky exit, Escape, backdrop, retained drafts and save retry.')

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
            'tracks': [track({'id': 'one', 'title': 'Issue fixture', 'artist': 'Synthetic artist','rating':2,
                              'current_path': 'D:/Music/one.mp3'}),
                       track({'id': 'two', 'title': 'Issue fixture', 'artist': 'Synthetic artist','rating':0,
                              'current_path': 'D:/Other/two.mp3'})],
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
        Object.defineProperty(navigator,'clipboard',{value:null,configurable:true});
        document.execCommand=command=>{
            if(command==='copy')window.attemptedPathCopy=getSelection().toString();
            return false;
        };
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
    page.locator('.nav[data-view="activity"]').click()
    expect(page.locator('#activity-empty')).to_contain_text('Saved evidence reports are in Library lab.')
    expect(page.locator('#activity-empty')).to_be_visible()
    expect(page.locator('#report-download')).to_be_hidden()
    expect(page.locator('#activity-open-lab')).to_be_visible()
    expect(page.locator('#activity-open-preparation')).to_be_visible()
    expect(page.locator('#activity-list')).to_be_hidden()
    expect(page.locator('#collection-metrics')).to_be_hidden()
    expect(page.locator('.dataset-bar')).to_be_hidden()
    # No two records share a path, but two share artist and title: the review opens on that evidence.
    page.locator('.nav[data-view="review"]').click()
    expect(page.locator('#view-review select[name=mode]')).to_have_value('metadata')
    page.locator('.nav[data-view="file-health"]').click()
    expect(page.locator('#file-health-state')).to_contain_text('Scan local files: Not started')
    page.locator('.nav[data-view="onetagger"]').click()
    expect(page.locator(f'#onetagger-snapshot option[value="{identity}"]')).to_be_attached()
    expect(page.locator('#view-onetagger')).to_contain_text('Issue fixture')
    page.locator('.nav[data-view="intelligence"]').click()
    expect(page.locator('#intelligence-source option[value^="capture:"]')).to_contain_text('Captured metadata')
    expect(page.locator(f'#intelligence-source option[value="{identity}"]')).to_contain_text('Saved snapshot')
    expect(page.locator('#intelligence-before option[value=""]')).to_have_text('Choose the earlier snapshot')
    expect(page.locator('#intelligence-after option[value=""]')).to_have_text('Choose the later snapshot')
    page.select_option('#intelligence-source', identity)
    expect(page.locator('#intelligence-playlist option[value="p1"]')).to_be_attached()
    expect(page.locator('#intelligence-playlist option[value=""]')).to_have_text('Choose a playlist')
    for action in ('contents', 'playlists', 'session', 'evolution'):
        expect(page.locator(f'#intelligence-{action}')).to_be_disabled()
    page.select_option('#intelligence-playlist', 'p1')
    page.locator('#intelligence-contents').click()
    expect(page.locator('#intelligence-results h3')).to_have_text('Test playlist')
    stars=page.locator('#intelligence-results [data-inline-rating="one"]')
    selected_star=stars.locator('[data-inline-stars="2"]')
    expect(selected_star).to_be_enabled()
    expect(selected_star).to_have_attribute('tabindex','0')
    selected_star.press('ArrowRight')
    expect(stars.locator('[data-inline-stars="3"]')).to_be_focused()
    expect(selected_star).to_have_attribute('aria-pressed','true')
    expect(stars.locator('[data-inline-stars][tabindex="0"]')).to_have_count(1)
    page.locator('.nav[data-view="files"]').click()
    root_path = page.locator('#workspace-root')
    root_path.locator('xpath=ancestor::details').evaluate_all('(nodes)=>nodes.forEach(node=>node.open=true)')
    copy_path = page.locator('[data-copy-location="workspace-root"]')
    copy_path.click()
    expect(page.locator('#toast')).to_have_text('Could not copy the folder path. Select and copy it manually.')
    assert page.evaluate('window.attemptedPathCopy') == root_path.text_content()
    assert page.evaluate('getSelection().toString()') == root_path.text_content()
    page.evaluate("document.execCommand=command=>command==='copy' && Boolean(getSelection().toString())")
    copy_path.click()
    expect(page.locator('#toast')).to_have_text('Folder path copied')
    page.locator('.nav[data-view="statistics"]').click()
    # A pointer click moves focus to the new heading at wide widths as well.
    expect(page.locator('#page-title')).to_be_focused()
    expect(page.get_by_role('region',name='Release year distribution')).to_have_attribute('tabindex','0')
    assert page.evaluate('trackCount(1)') == '1 track'
    assert page.evaluate('trackCount(2)') == '2 tracks'
    page.evaluate("I18n.setLanguage('de')")
    assert 'Erfasste Sitzungen' in page.evaluate('labSummary({captured_sessions:2})')
    page.evaluate("I18n.setLanguage('en')")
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
    page.evaluate("I18n.setLanguage('de')")
    task_url='**/api/tasks/localized-queue-fixture'
    queued = {'status':'running','queued':True,'ahead':1,'progress':0,
              'waiting_for':'Uncatalogued task fixture','message':'Waiting for: Uncatalogued task fixture'}
    response={'state':queued}
    page.route(task_url,lambda route:route.fulfill(json=response['state']))
    page.evaluate("() => {window.localizedQueue= false;void poll('localized-queue-fixture').then(()=>window.localizedQueue=true);}")
    expect(page.locator('#progress-label')).to_have_text('Warten, bis ein anderer Vorgang abgeschlossen ist.')
    queued['waiting_for']='Working'
    expect(page.locator('#progress-label')).to_have_text('Warten auf: In Bearbeitung')
    response['state']={'status':'complete','progress':100,'result':{}}
    page.wait_for_function('window.localizedQueue')
    expect(page.locator('#progress')).to_be_hidden()
    context.close()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--browser', choices=('chromium', 'firefox', 'webkit'), default='chromium')
    parser.add_argument('--browser-path')
    args = parser.parse_args()
    check(args.browser, args.browser_path)
    print('Issue regressions passed: layout, keyboard, readable status, notices and valid actions.')

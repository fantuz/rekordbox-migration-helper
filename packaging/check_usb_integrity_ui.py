"""Browser smoke for the local USB integrity checker; no physical player or network."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

from playwright.sync_api import expect, sync_playwright
from ui_policy import PolicyWatch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from test_prolink_integrity import example
from test_asset_formats import extended_cue_file


def run(browser_name, browser_path=None):
    with TemporaryDirectory(prefix='workbench-usb-ui-') as directory:
        root = Path(directory)
        export = root / 'synthetic café USB'
        export.mkdir()
        sentinel = export / 'sentinel'
        sentinel.write_bytes(b'leave original intact')
        cue = export / 'PIONEER' / 'USBANLZ' / 'P001' / '日本' / 'ANLZ0000.EXT'
        cue.parent.mkdir(parents=True)
        cue.write_bytes(extended_cue_file(b''))
        invalid = cue.with_suffix('.DAT')
        invalid.write_bytes(b'PMAI malformed')
        before = {f: sha256(f.read_bytes()).digest() for f in (sentinel, cue, invalid)}
        report = example(kind='both', checked=True, severity='error')
        report['findings'][0]['code'] = 'audio_missing'
        report['findings'][0]['message'] = '<img src="/never-loaded" onerror="throw 1">'
        clean = example(kind='classic', checked=False)
        clean['counts']['warnings'] = 0
        clean['findings'] = []
        newer = root / 'dual catalog USB'
        newer.mkdir()
        inspected = example(checked=False)
        inspected.update(one_library_inspected=True, one_library_tracks=7, one_library_playlists=3)
        inspected['findings'][0].update(code='one_library_unsafe_path', relative_path='../outside.mp3')
        unreadable = example()
        unreadable.update(one_library_inspected=False, one_library_tracks=0, one_library_playlists=0)
        unreadable['findings'] = [dict(severity='warning', code='one_library_unreadable', message='Unreadable')]
        executable = root / 'prolink-offline'
        executable.write_text(
            f'#!{sys.executable}\nimport sys\n'
            f'if sys.argv[1:] == {["doctor", "--json", "--check-analysis", "--", str(export)]!r}:\n'
            f'    print({json.dumps(report, ensure_ascii=False)!r})\n'
            '    sys.exit(1)\n'
            f'if sys.argv[1:] == {["doctor", "--json", "--", str(newer)]!r}:\n'
            f'    print({json.dumps(inspected)!r})\n'
            '    sys.exit(0)\n'
            f'if sys.argv[1:] == {["doctor", "--json", "--check-analysis", "--", str(newer)]!r}:\n'
            f'    print({json.dumps(unreadable)!r})\n'
            '    sys.exit(0)\n'
            f'assert sys.argv[1:] == {["doctor", "--json", "--", str(export)]!r}\n'
            f'print({json.dumps(clean, ensure_ascii=False)!r})\n', encoding='utf-8',
        )
        executable.chmod(0o700)
        env = {
            **os.environ, 'LIBRARY_WORKBENCH_DATA_DIR': str(root / 'workspace'),
            'LIBRARY_WORKBENCH_PROLINK': str(executable),
            'LIBRARY_WORKBENCH_PROLINK_SHA256': sha256(executable.read_bytes()).hexdigest(),
        }
        with (root / 'app.log').open('w+') as log:
            server = subprocess.Popen(
                [sys.executable, str(ROOT / 'desktop_launcher.py'), '--port', '0', '--no-browser'],
                env=env, stdout=log, stderr=subprocess.STDOUT,
            )
            try:
                now = time.monotonic()
                instance = root / 'workspace' / 'instance.json'
                while not instance.exists():
                    if server.poll() is not None or time.monotonic() - now > 25:
                        log.seek(0)
                        raise RuntimeError(log.read())
                    time.sleep(.1)
                base = json.loads(instance.read_text(encoding='utf-8'))['url']
                with sync_playwright() as playwright:
                    browser = getattr(playwright, browser_name).launch(
                        **({'executable_path': browser_path} if browser_path else {}),
                    )
                    policy = PolicyWatch(browser)
                    context = browser.new_context(locale='en-US', accept_downloads=True)
                    page = context.new_page()
                    page.add_init_script("localStorage.setItem('library-workbench.language.v1', 'en')")
                    errors = []
                    page.on('pageerror', lambda error: errors.append(str(error)))
                    page.goto(base + '/#exports', wait_until='networkidle')
                    preparation = page.locator('#view-exports > #usb-set-preparation')
                    expect(preparation).to_be_visible()
                    expect(preparation.get_by_role('heading', name='USB export integrity')).to_be_visible()
                    assert page.locator('#usb-integrity-form').count() == 1
                    page.locator("#usb-integrity summary").click()
                    expect(page.locator('#usb-integrity-setup')).to_contain_text('Choose the root')
                    for view in ('lab', 'start'):
                        page.goto(base + f'/#{view}', wait_until='networkidle')
                        shortcut = page.locator(f'#view-{view} [data-open-usb-integrity]')
                        expect(shortcut).to_be_visible()
                        shortcut.press('Enter')
                        expect(preparation).to_be_visible()
                        expect(page.locator('#usb-integrity-root')).to_be_focused()
                    expect(page.locator('#usb-integrity-setup')).to_contain_text('Choose the root')
                    page.fill('#usb-integrity-root', str(export))
                    page.check('#usb-integrity-analysis')
                    page.click('#usb-integrity-submit')
                    expect(page.locator('#usb-integrity-result')).to_contain_text('OneLibrary detected by filename only')
                    expect(page.locator('#usb-integrity-local-outcome')).to_contain_text('The local check found errors')
                    expect(page.locator('#usb-integrity-result')).to_contain_text('including case and Unicode spelling')
                    expect(page.locator('#usb-integrity-result')).to_contain_text('known-good stereo PCM WAV')
                    expect(page.get_by_role('heading', name='Deck format compatibility')).to_be_visible()
                    expect(page.locator('#usb-integrity-result')).to_contain_text('Catalog inspected locally: CDJ-3000,')
                    expect(page.locator('#usb-integrity-result')).to_contain_text('contents not inspected: CDJ-3000X,')
                    expect(page.locator('#usb-integrity-result')).to_contain_text('Cue entries were verified in USB analysis sidecars')
                    expect(page.locator('#usb-integrity-result')).to_contain_text('Sidecar cues are not matched to catalog tracks')
                    page.locator('#usb-integrity-result details summary').click()
                    expect(page.locator('#usb-integrity-result')).to_contain_text('<img src="/never-loaded"')
                    assert page.locator('img[src="/never-loaded"]').count() == 0
                    with page.expect_download() as downloaded:
                        page.click('#usb-integrity-download')
                    downloaded.value.save_as(root / 'integrity.json')
                    saved = json.loads((root / 'integrity.json').read_text(encoding='utf-8'))
                    compatibility = saved.pop('deck_compatibility')
                    evidence = saved.pop('file_evidence')
                    assert saved == report
                    assert compatibility['classic']['status'] == 'inspected'
                    assert compatibility['one_library']['status'] == 'present_unchecked'
                    assert not compatibility['hardware_playback_verified']
                    assert evidence['classic_audio']['reported_tracks_with_problems'] == 1
                    assert evidence['cue_sidecars']['files_with_verified_entries'] == 1
                    assert evidence['cue_sidecars']['files_invalid_or_unreadable'] == 1
                    page.uncheck('#usb-integrity-analysis')
                    page.click('#usb-integrity-submit')
                    expect(page.locator('#usb-integrity-local-outcome')).to_contain_text('No errors were reported')
                    expect(page.locator('#usb-integrity-result')).to_contain_text('target deck still needs a playback test')
                    expect(page.locator('#usb-integrity-result')).not_to_contain_text('including case and Unicode spelling')
                    expect(page.locator('#usb-integrity-result')).not_to_contain_text('OneLibrary detected by filename only')
                    expect(page.locator('#usb-integrity-result')).to_contain_text('Required catalog not detected: CDJ-3000X,')
                    expect(page.locator('#usb-integrity-result')).to_contain_text('Cue sidecars were not checked.')
                    page.fill('#usb-integrity-root', str(newer))
                    page.click('#usb-integrity-submit')
                    result = page.locator('#usb-integrity-result')
                    expect(result).to_contain_text('Catalog inspected locally: CDJ-3000X,')
                    expect(result).to_contain_text('The check did not compare the two catalogs.')
                    expect(result).not_to_contain_text('OneLibrary detected by filename only')
                    for label, count in (('Classic Device Library · Tracks', '2'), ('OneLibrary · Tracks', '7'),
                                         ('Classic Device Library · Playlists', '1'), ('OneLibrary · Playlists', '3')):
                        expect(result.locator(f'dt:text-is("{label}") + dd')).to_have_text(count)
                    with page.expect_download() as downloaded:
                        page.click('#usb-integrity-download')
                    downloaded.value.save_as(root / 'dual.json')
                    saved = json.loads((root / 'dual.json').read_text(encoding='utf-8'))
                    assert saved['deck_compatibility']['one_library']['status'] == 'inspected'
                    assert saved['one_library_tracks'] == 7 and saved['one_library_playlists'] == 3
                    assert saved['findings'][0]['code'] == 'one_library_unsafe_path'
                    assert 'relative_path' not in saved['findings'][0]
                    page.check('#usb-integrity-analysis')
                    page.click('#usb-integrity-submit')
                    expect(result).to_contain_text('OneLibrary inspection failed: CDJ-3000X,')
                    expect(result).not_to_contain_text('OneLibrary detected by filename only')
                    expect(result).not_to_contain_text('OneLibrary · Tracks')
                    assert not errors, errors
                    policy.check()
                    browser.close()
                assert {f: sha256(f.read_bytes()).digest() for f in before} == before
            finally:
                server.terminate()
                try:
                    server.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    server.kill()
                    server.wait(timeout=10)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--browser', default='chromium', choices=('chromium', 'firefox', 'webkit'))
    parser.add_argument('--browser-path')
    args = parser.parse_args()
    if os.name == 'nt':
        parser.error('The CI fixture uses a POSIX executable script; run on a Linux browser runner.')
    run(args.browser, args.browser_path)
    print('USB integrity UI passed; verified helper → browser → read-only JSON download.')

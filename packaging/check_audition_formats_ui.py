"""Audition synthetic AIFF as WAV, name ALAC and WMA at once, and report undecodable AIFF-C after a try."""

from array import array
from copy import deepcopy
from math import pi, sin
from pathlib import Path
import struct
from sys import byteorder

from ui_navigation import select_collection
from localization import catalogues
from metadata_export import track

ALAC_MESSAGE = ('Apple Lossless (ALAC) cannot be played in this browser. '
                'Safari can play it, or open it in your default media player.')
WMA_MESSAGE = 'Windows Media Audio cannot be played in a browser. Open it in your default media player.'
DECODE_MESSAGE = 'This browser could not decode the audio. Open it in your default media player.'


def write_aiff(path, duration, frequency, rate=16000):
    """Stereo 16-bit big-endian AIFF: a quiet first half, then a loud second half."""
    period = [sin(2 * pi * frequency * index / rate) for index in range(rate)]
    second = {level: array('h', (int(level * sample) for sample in period for _ in range(2))) for level in (1500, 12500)}
    if byteorder == 'little':
        for samples in second.values():
            samples.byteswap()
    sound = second[1500].tobytes() * (duration // 2) + second[12500].tobytes() * (duration - duration // 2)
    exponent = rate.bit_length() - 1
    common = struct.pack('>hIh', 2, rate * duration, 16) + struct.pack('>HQ', 16383 + exponent, rate << (63 - exponent))
    chunks = (b'COMM' + struct.pack('>I', len(common)) + common +
              b'SSND' + struct.pack('>III', len(sound) + 8, 0, 0) + sound)
    path.write_bytes(b'FORM' + struct.pack('>I', 4 + len(chunks)) + b'AIFF' + chunks)


def write_ima4_aifc(path, packets=64):
    """Mono IMA ADPCM AIFF-C, which Workbench sends unchanged because it does not decode compressed audio."""
    common = (struct.pack('>hIh', 1, 64 * packets, 16) + struct.pack('>HQ', 16383 + 13, 8000 << 50)
              + b'ima4' + b'\x0dIMA 4:1 ADPCM')
    sound = struct.pack('>II', 0, 0) + b'\0' * (34 * packets)
    chunks = (b'COMM' + struct.pack('>I', len(common)) + common + b'\0' * (len(common) & 1)
              + b'SSND' + struct.pack('>I', len(sound)) + sound)
    path.write_bytes(b'FORM' + struct.pack('>I', 4 + len(chunks)) + b'AIFC' + chunks)


def box(kind, *children, body=b''):
    payload = body + b''.join(children)
    return struct.pack('>I', 8 + len(payload)) + kind + payload


def write_alac_m4a(path):
    """Container headers of an Apple Lossless .m4a; the sample data is not needed for the hint."""
    entry = box(b'alac', body=b'\0' * 28)
    table = box(b'stbl', box(b'stsd', body=struct.pack('>II', 0, 1) + entry))
    path.write_bytes(box(b'ftyp', body=b'M4A \0\0\0\0') + box(b'moov', box(b'trak', box(b'mdia', box(b'minf', table))))
                     + box(b'mdat', body=b'\0' * 64))


def check_audition_formats_ui(browser, base, store, root, output, original_sid):
    from playwright.sync_api import expect

    folder = root / 'audition-formats'
    folder.mkdir()
    files = {'aiff': folder / 'Synthetic tone 日本語.aiff', 'alac': folder / 'Synthetic lossless.m4a',
             'wma': folder / 'Synthetic windows.wma', 'aifc': folder / 'Synthetic compressed.aifc'}
    write_aiff(files['aiff'], 8, 220)
    write_alac_m4a(files['alac'])
    write_ima4_aifc(files['aifc'])
    files['wma'].write_bytes(bytes.fromhex('3026b2758e66cf11a6d900aa0062ce6c') + b'\0' * 64)
    original_audio = {path: path.read_bytes() for path in files.values()}
    tracks = [track({'id': identity, 'title': 'Synthetic ' + identity, 'artist': 'Invented format artist',
                     'current_path': str(path), 'genre': 'Synthetic', 'duration': 8, 'bpm': 120, 'play_count': 1})
              for identity, path in files.items()]
    snapshot = {'schema': 1, 'scope_key': 'synthetic:audition-formats', 'source_kind': 'Synthetic audition formats',
                'tracks': tracks, 'playlists': [], 'capabilities': {}}
    sid = store.save_snapshot(snapshot, 'Audition formats synthetic collection')['id']
    original_snapshot = deepcopy(store.snapshot(sid))

    context = browser.new_context(locale='en-US', viewport={'width': 1440, 'height': 1000})
    context.add_init_script("localStorage.setItem('library-workbench.language.v1','en');")
    page = context.new_page()
    dock = page.locator('#audition-dock')
    status = dock.locator('#audition-status')
    toggle = dock.locator('#audition-toggle')
    errors, requests, launches = [], [], []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.on('request', lambda request: requests.append((request.method, request.url)))
    page.route('**/api/playback/open', lambda route: (launches.append(route.request.post_data_json),
                                                      route.fulfill(json={'opened': True})))
    grant_url = base + '/api/playback/preview'
    phase = 'load collection'

    def open_audition(identity):
        page.wait_for_function("""id => {
            const node=[...document.querySelectorAll('#dj-tracks:not(.insight-loading) [data-play-track]')]
              .find(row => row.dataset.playTrack===id);
            if(!node || !node.getClientRects().length)return false;
            node.scrollIntoView({block:'center'});
            return !node.disabled;
        }""", arg=identity, timeout=12000)
        button = page.locator('#dj-tracks [data-play-track="' + identity + '"]')
        with page.expect_response(lambda response: response.url == grant_url and response.request.method == 'POST') as grant:
            button.click()
        assert grant.value.ok, grant.value.status
        expect(dock).to_be_visible()
        return grant.value.json()

    def check_undecodable(identity, codec, media_type, message):
        before = len(requests)
        preview = open_audition(identity)
        assert (preview['codec'], preview['media_type']) == (codec, media_type), preview
        stream = grant_url + '/' + preview['id']
        if page.evaluate('type => document.createElement("audio").canPlayType(type)', media_type):
            # A browser with this decoder streams the file as before.
            page.wait_for_function('src => document.querySelector("#audition-audio").currentSrc===src', arg=stream)
            return 'decoder available'
        expect(status).to_have_text(message)
        expect(toggle).to_be_disabled()
        external = dock.locator('#audition-external')
        expect(external).to_be_enabled()
        assert page.locator('#audition-audio').evaluate('player => !player.getAttribute("src") && player.paused')
        assert not any(url.startswith(stream) for _, url in requests[before:]), requests[before:]
        return 'named at once'

    try:
        page.goto(base, wait_until='networkidle')
        page.evaluate('() => Journeys.load()')
        page.evaluate('(id) => Journeys.selectContext("snapshot:" + id, true)', sid)
        page.locator('.nav[data-view="insights"]').click()
        page.wait_for_selector('#dj-snapshot option[value="' + sid + '"]', state='attached')
        select_collection(page, '#dj-snapshot', sid)
        page.select_option('#dj-perspective', 'all')
        page.locator('#dj-filter-form button[type="submit"]').click()
        page.wait_for_selector('#dj-tracks [data-insight-open="aiff"]')

        phase = 'play AIFF as WAV'
        with page.expect_response(lambda response: response.url.endswith('/waveform')) as waveform:
            preview = open_audition('aiff')
            stream = grant_url + '/' + preview['id']
            assert (preview['codec'], preview['media_type']) == ('pcm', 'audio/wav'), preview
            page.wait_for_function("""src => {
                const player=document.querySelector('#audition-audio');
                return player.currentSrc===src && player.readyState>=2 && !player.paused && player.currentTime>0;
            }""", arg=stream)
        expect(status).to_have_text('')
        duration = page.evaluate('document.querySelector("#audition-audio").duration')
        assert abs(duration - 8) < 0.1, duration
        head = context.request.head(stream)
        assert head.status == 200 and head.headers['content-type'] == 'audio/wav', head.headers
        assert int(head.headers['content-length']) == preview['size'] == len(original_audio[files['aiff']]) - 54 + 44
        part = context.request.get(stream, headers={'Range': 'bytes=36-47'})
        assert part.status == 206 and part.headers['content-range'] == f'bytes 36-47/{preview["size"]}'
        assert part.body()[:4] == b'data'

        phase = 'waveform of the AIFF'
        assert waveform.value.ok
        peaks = waveform.value.json()['peaks']
        assert len(peaks) >= 8 and max(peaks[-len(peaks) // 4:]) > 2 * max(peaks[:len(peaks) // 4]) > 0, peaks
        page.wait_for_function('!document.querySelector("#audition-waveform").hidden')
        expect(dock.locator('#audition-waveform')).to_be_visible()

        phase = 'seek within the AIFF'
        dock.locator('#audition-seek').evaluate("""slider => {
          slider.value=String(Number(slider.max)*.75);
          slider.dispatchEvent(new Event('input',{bubbles:true}));
        }""")
        page.wait_for_function("""() => {const player=document.querySelector('#audition-audio');
            return !player.seeking && player.currentTime>5.9;}""")
        page.wait_for_function('document.querySelector("#audition-audio").currentTime>6.3')
        dock.screenshot(path=str(output / 'audition-aiff-dock.png'))
        toggle.click()
        page.wait_for_function('document.querySelector("#audition-audio").paused')

        phase = 'name Apple Lossless at once'
        alac = check_undecodable('alac', 'alac', 'audio/mp4; codecs="alac"', ALAC_MESSAGE)
        if alac == 'named at once':
            dock.screenshot(path=str(output / 'audition-alac-dock.png'))
        phase = 'report compressed AIFF-C after a decode attempt'
        before = len(requests)
        preview = open_audition('aifc')
        # No codec hint: the file is sent unchanged and the browser decides.
        assert (preview['codec'], preview['media_type']) == (None, 'audio/aiff'), preview
        stream = grant_url + '/' + preview['id']
        page.wait_for_function('src => document.querySelector("#audition-audio").currentSrc===src', arg=stream)
        if page.evaluate('() => document.createElement("audio").canPlayType("audio/aiff")'):
            aifc = 'decoder available'
        else:
            expect(status).to_have_text(DECODE_MESSAGE, timeout=10000)
            expect(toggle).to_be_disabled()
            expect(dock.locator('#audition-external')).to_be_enabled()
            assert page.locator('#audition-audio').evaluate('player => player.error && player.error.code') == 4
            assert ('HEAD', stream) in requests[before:], requests[before:]
            dock.screenshot(path=str(output / 'audition-aifc-dock.png'))
            aifc = 'decode failure reported'
        phase = 'name Windows Media Audio at once'
        wma = check_undecodable('wma', 'wma', 'audio/x-ms-wma', WMA_MESSAGE)
        if wma == 'named at once':
            # The reason follows a language change like every other dock status.
            german = catalogues(Path(__file__).resolve().parents[1] / 'static')['de'][WMA_MESSAGE]
            assert german != WMA_MESSAGE
            for code, message in (('de', german), ('en', WMA_MESSAGE)):
                page.select_option('#language', code)
                page.wait_for_function('code => document.documentElement.lang===code && '
                                       'document.documentElement.dataset.languageBusy!=="true"', arg=code)
                expect(status).to_have_text(message)

        phase = 'open externally and close'
        dock.locator('#audition-external').click()
        page.wait_for_function('document.querySelector("#toast").textContent.includes("default media player")')
        # A confirmed external launch closes the dock.
        expect(dock).to_be_hidden()
        assert launches == [{'snapshot': sid, 'track_id': 'wma'}], launches

        assert all(url.startswith(base) or url.startswith('blob:') for _, url in requests)
        assert not errors, errors
        assert store.snapshot(sid) == original_snapshot
        assert all(path.read_bytes() == before for path, before in original_audio.items())
        return {'aiff_as_wav': True, 'aiff_range': True, 'aiff_waveform': True, 'aiff_seek': True,
                'alac': alac, 'aifc': aifc, 'wma': wma}
    except Exception as error:
        page.screenshot(path=str(output / 'audition-formats-failure.png'))
        state = page.evaluate("""() => {const player=document.querySelector('#audition-audio');
            return {src: player.currentSrc, paused: player.paused, time: player.currentTime, ready: player.readyState,
                    error: player.error && [player.error.code, player.error.message],
                    status: document.querySelector('#audition-status').textContent};}""")
        raise AssertionError(f'Audition formats phase {phase}; media state {state}; requests '
                             f'{[r for r in requests if "/playback/" in r[1]][-8:]}') from error
    finally:
        try:
            if not page.is_closed():
                page.evaluate('(id) => Journeys.selectContext("snapshot:" + id, true)', original_sid)
        finally:
            context.close()

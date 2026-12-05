"""Audition synthetic AIFF as WAV; play ALAC, compressed AIFF-C and WMA through FFmpeg, or name them at once.

With FFmpeg, a large MP3 that the browser plays itself also gets its waveform from FFmpeg.
"""

from array import array
from copy import deepcopy
from math import pi, sin
import os
from pathlib import Path
import re
import struct
import subprocess
from sys import byteorder

from ui_navigation import select_collection
import ffmpeg_decoder
from localization import catalogues
from metadata_export import track

ALAC_MESSAGE = ('Apple Lossless (ALAC) cannot be played in this browser. '
                'Safari can play it, or open it in your default media player.')
WMA_MESSAGE = 'Windows Media Audio cannot be played in a browser. Open it in your default media player.'
AIFC_MESSAGE = ('This AIFF-C encoding cannot be played in this browser. '
                'Safari may play it, or open it in your default media player.')
DECODE_MESSAGE = 'This browser could not decode the audio. Open it in your default media player.'
UNAVAILABLE_MESSAGE = 'Audio preview unavailable'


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


# FFmpeg encoders and layouts for the synthetic files the player decodes with FFmpeg: (encoder, rate, channels).
ENCODINGS = {'alac': ('alac', 44100, 2), 'wma': ('wmav2', 44100, 2), 'aifc': ('adpcm_ima_qt', 22050, 1),
             # A WAV file that Chromium and Firefox fail to decode: the page retries it with FFmpeg.
             'adpcm': ('adpcm_ms', 22050, 2)}
MEDIA_TYPES = {'alac': 'audio/mp4; codecs="alac"', 'wma': 'audio/x-ms-wma', 'aifc': 'audio/aiff'}


def encode_tone(tools, path, identity, duration=8):
    """An invented tone encoded by the installed FFmpeg: quiet for the first half, loud for the second."""
    encoder, rate, channels = ENCODINGS[identity]
    half = duration / 2
    tone = f'aevalsrc=(0.05+0.55*gte(t\\,{half}))*sin(2*PI*220*t):s={rate}:d={duration}'
    subprocess.run([tools.ffmpeg, '-nostdin', '-hide_banner', '-loglevel', 'error', '-y', '-f', 'lavfi', '-i', tone,
                    '-ac', str(channels), '-c:a', encoder, str(path)], check=True, timeout=120)


def encode_mix(tools, path, minutes=6):
    """An invented 320 kbps MP3 larger than the page samples itself (12 MB): quiet first half, loud second half."""
    half = minutes * 30
    tone = f'aevalsrc=(0.05+0.55*gte(t\\,{half}))*sin(2*PI*220*t):s=44100:d={minutes * 60}'
    subprocess.run([tools.ffmpeg, '-nostdin', '-hide_banner', '-loglevel', 'error', '-y', '-f', 'lavfi', '-i', tone,
                    '-ac', '2', '-c:a', 'libmp3lame', '-b:a', '320k', str(path)], check=True, timeout=300)
    assert path.stat().st_size > 12 * 1024 * 1024, path.stat().st_size


def check_audition_formats_ui(browser, base, store, root, output, original_sid):
    from playwright.sync_api import TimeoutError as PlaywrightTimeout, expect

    # The checks find FFmpeg as the Workbench server does: both read WORKBENCH_FFMPEG and PATH.
    tools = ffmpeg_decoder.locate()
    if tools is None and os.environ.get('GITHUB_ACTIONS') == 'true':
        raise AssertionError('Install FFmpeg on the runner, so the decoded player path is checked')
    folder = root / 'audition-formats'
    folder.mkdir()
    files = {'aiff': folder / 'Synthetic tone 日本語.aiff', 'alac': folder / 'Synthetic lossless.m4a',
             'wma': folder / 'Synthetic windows.wma', 'aifc': folder / 'Synthetic compressed.aifc'}
    write_aiff(files['aiff'], 8, 220)
    if tools:
        files['adpcm'] = folder / 'Synthetic adpcm.wav'
        for identity in ENCODINGS:
            encode_tone(tools, files[identity], identity)
        files['mix'] = folder / 'Synthetic long mix.mp3'
        encode_mix(tools, files['mix'])
    else:
        write_alac_m4a(files['alac'])
        write_ima4_aifc(files['aifc'])
        files['wma'].write_bytes(bytes.fromhex('3026b2758e66cf11a6d900aa0062ce6c') + b'\0' * 64)
    original_audio = {path: path.read_bytes() for path in files.values()}
    tracks = [track({'id': identity, 'title': 'Synthetic ' + identity, 'artist': 'Invented format artist',
                     'current_path': str(path), 'genre': 'Synthetic',
                     'duration': 360 if identity == 'mix' else 8, 'bpm': 120, 'play_count': 1})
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

    def seek_to_three_quarters():
        dock.locator('#audition-seek').evaluate("""slider => {
          slider.value=String(Number(slider.max)*.75);
          slider.dispatchEvent(new Event('input',{bubbles:true}));
        }""")
        page.wait_for_function("""() => {const player=document.querySelector('#audition-audio');
            return !player.seeking && player.currentTime>5.9;}""")
        page.wait_for_function('document.querySelector("#audition-audio").currentTime>6.3')

    def check_decoded(identity):
        """With FFmpeg, a file the browser cannot decode plays as WAV from the decoded route at once."""
        media_type = MEDIA_TYPES[identity]
        if page.evaluate('type => document.createElement("audio").canPlayType(type)', media_type):
            preview = open_audition(identity)
            assert preview.get('decoder') == 'ffmpeg', preview
            stream = grant_url + '/' + preview['id']
            # A browser with this decoder streams the file as before.
            page.wait_for_function('src => document.querySelector("#audition-audio").currentSrc===src', arg=stream)
            toggle.click()
            return 'decoder available'
        before = len(requests)
        with page.expect_response(lambda response: response.url.endswith('/decoded/waveform')) as waveform:
            preview = open_audition(identity)
            assert (preview['codec'], preview['media_type'], preview.get('decoder')) == (
                identity, media_type, 'ffmpeg'), preview
            stream = grant_url + '/' + preview['id']
            page.wait_for_function("""src => {
                const player=document.querySelector('#audition-audio');
                return player.currentSrc===src && player.readyState>=2 && !player.paused && player.currentTime>0;
            }""", arg=stream + '/decoded')
        expect(status).to_have_text('')
        expect(toggle).to_be_enabled()
        duration = page.evaluate('document.querySelector("#audition-audio").duration')
        assert abs(duration - 8) < 0.1, duration
        _, rate, channels = ENCODINGS[identity]
        head = context.request.head(stream + '/decoded')
        assert head.status == 200 and head.headers['content-type'] == 'audio/wav', head.headers
        assert abs(int(head.headers['content-length']) - 44 - 8 * rate * channels * 2) <= 0.01 * rate * channels * 2
        # The page asks for the decoded audio only: the original file is never streamed to this browser.
        assert not any(url == stream for _, url in requests[before:]), requests[before:]
        assert waveform.value.ok
        peaks = waveform.value.json()['peaks']
        assert len(peaks) == 180 and min(peaks[100:170]) > 2 * max(peaks[:80]) >= 0, peaks
        page.wait_for_function('!document.querySelector("#audition-waveform").hidden')
        seek_to_three_quarters()
        dock.screenshot(path=str(output / f'audition-{identity}-decoded-dock.png'))
        toggle.click()
        page.wait_for_function('document.querySelector("#audition-audio").paused')
        return 'decoded with FFmpeg'

    def check_retry(identity):
        """With FFmpeg, a file the browser fails to decode is tried once more as FFmpeg's WAV."""
        before = len(requests)
        preview = open_audition(identity)
        assert (preview['codec'], preview.get('decoder')) == (None, 'ffmpeg'), preview
        stream = grant_url + '/' + preview['id']
        playing = """sources => {
            const player=document.querySelector('#audition-audio');
            return sources.includes(player.currentSrc) && player.readyState>=2 && !player.paused && player.currentTime>0;
        }"""
        if browser.browser_type.name == 'webkit':
            # WebKit on Linux may neither play a file it cannot decode nor report an error (see the AIFF-C
            # note in docs/TRACK-PLAYBACK.md); then the page has no failure to retry, as in 1.3.20.
            try:
                page.wait_for_function(playing, arg=[stream, stream + '/decoded'], timeout=15000)
            except PlaywrightTimeout:
                toggle.click()
                return 'no decode error reported'
        page.wait_for_function(playing, arg=[stream, stream + '/decoded'])
        if page.evaluate('document.querySelector("#audition-audio").currentSrc') == stream:
            toggle.click()
            return 'decoder available'
        # The browser was given the file first, and only its failure led to the decoded stream.
        assert any(url == stream for _, url in requests[before:]), requests[before:]
        expect(status).to_have_text('')
        page.wait_for_function('!document.querySelector("#audition-waveform").hidden')
        assert any(url == stream + '/decoded/waveform' for _, url in requests[before:]), requests[before:]
        seek_to_three_quarters()
        dock.screenshot(path=str(output / f'audition-{identity}-retried-dock.png'))
        toggle.click()
        page.wait_for_function('document.querySelector("#audition-audio").paused')
        return 'retried with FFmpeg'

    def check_server_waveform(identity):
        """With FFmpeg, an MP3 the browser plays itself still gets its waveform from FFmpeg, not from the page."""
        opened = {}
        with page.expect_response(lambda response: 'url' in opened and response.url == opened['url'],
                                  timeout=60000) as waveform:
            preview = open_audition(identity)
            opened['url'] = grant_url + '/' + preview['id'] + '/decoded/waveform'
            assert (preview['codec'], preview['media_type'], preview.get('decoder')) == (
                None, 'audio/mpeg', 'ffmpeg'), preview
            assert preview['size'] > 12 * 1024 * 1024, preview
            stream = grant_url + '/' + preview['id']
            page.wait_for_function("""src => {
                const player=document.querySelector('#audition-audio');
                return player.currentSrc===src && player.readyState>=2 && !player.paused && player.currentTime>0;
            }""", arg=stream)
        assert waveform.value.ok
        peaks = waveform.value.json()['peaks']
        assert len(peaks) == 180 and min(peaks[100:170]) > 2 * max(peaks[:80]) >= 0, peaks
        page.wait_for_function('!document.querySelector("#audition-waveform").hidden')
        # The browser plays the original file; the page did not sample it as well.
        assert page.evaluate('document.querySelector("#audition-audio").currentSrc') == stream
        assert page.evaluate('window.pageWaveformReads') == 0
        dock.screenshot(path=str(output / f'audition-{identity}-waveform-dock.png'))
        dock.locator('#audition-close').click()
        expect(dock).to_be_hidden()
        return 'waveform from FFmpeg'

    def check_page_waveform(identity):
        """Without FFmpeg, the same MP3 never asks for FFmpeg's waveform: the page falls back to its own."""
        before = len(requests)
        page.evaluate('window.pageWaveformReads=0')
        preview = open_audition(identity)
        assert 'decoder' not in preview, preview
        stream = grant_url + '/' + preview['id']
        page.wait_for_function('() => window.pageWaveformReads>0', timeout=30000)
        urls = [url for _, url in requests[before:]]
        assert stream + '/waveform' in urls and not any(url.endswith('/decoded/waveform') for url in urls), urls
        dock.locator('#audition-close').click()
        expect(dock).to_be_hidden()
        return 'page waveform only'

    def without_decoder(route):
        """The grant as a Workbench without FFmpeg sends it."""
        response = route.fetch()
        details = response.json()
        details.pop('decoder', None)
        route.fulfill(response=response, json=details)

    def check_undecodable(identity, codec, media_type, message):
        before = len(requests)
        preview = open_audition(identity)
        assert (preview['codec'], preview['media_type']) == (codec, media_type), preview
        assert 'decoder' not in preview, preview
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
        # Count the page's own waveform sampling, the fallback after the server's waveform routes.
        page.evaluate("""() => {const read=window.AuditionWaveform.read;window.pageWaveformReads=0;
            window.AuditionWaveform.read=(...args) => {window.pageWaveformReads++;return read(...args);};}""")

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
        seek_to_three_quarters()
        dock.screenshot(path=str(output / 'audition-aiff-dock.png'))
        toggle.click()
        page.wait_for_function('document.querySelector("#audition-audio").paused')

        decoded = {}
        if tools:
            for identity in MEDIA_TYPES:
                phase = f'play {identity} decoded by FFmpeg, seek and draw its waveform'
                decoded[identity] = check_decoded(identity)
            phase = 'retry a WAV the browser cannot decode with FFmpeg'
            decoded['adpcm'] = check_retry('adpcm')
            phase = 'draw the waveform of a large MP3 from FFmpeg'
            decoded['mix'] = check_server_waveform('mix')
            if decoded['alac'] == 'decoded with FFmpeg':
                phase = 'report a file that FFmpeg cannot decode either'
                refused = re.compile(re.escape(grant_url) + r'/[a-f0-9]{48}/decoded$')
                page.route(refused, lambda route: route.fulfill(status=415, body=''))
                open_audition('alac')
                expect(status).to_have_text(DECODE_MESSAGE)
                expect(toggle).to_be_disabled()
                expect(dock.locator('#audition-external')).to_be_enabled()
                page.unroute(refused)
                decoded['undecodable'] = 'general message'

                phase = 'keep a busy decoder retryable'
                # All FFmpeg slots are taken: the stream is refused with 503 while its headers still answer 200.
                # That is no decode failure: the bar keeps the general message and Retry, as in 1.3.20.
                def busy(route):
                    if route.request.method == 'GET':
                        route.fulfill(status=503, body='Too many audio decodes. Try again.')
                    else:
                        route.continue_()

                page.route(refused, busy)
                open_audition('alac')
                expect(status).to_have_text(UNAVAILABLE_MESSAGE)
                expect(toggle).to_be_enabled()
                page.unroute(refused)
                with page.expect_response(lambda response: response.url == grant_url
                                          and response.request.method == 'POST'):
                    toggle.click()
                page.wait_for_function("""() => {const player=document.querySelector('#audition-audio');
                    return player.currentSrc.endsWith('/decoded') && !player.paused && player.currentTime>0;}""")
                expect(status).to_have_text('')
                # Close the dock, so the next check starts a new preview of this track.
                dock.locator('#audition-close').click()
                expect(dock).to_be_hidden()
                decoded['busy'] = 'retryable'

            # The same files on a computer without FFmpeg: the page names them at once, as in 1.3.20.
            page.route(grant_url, without_decoder)
            phase = 'fall back to the page waveform of a large MP3 without FFmpeg'
            decoded['mix_without_ffmpeg'] = check_page_waveform('mix')

        phase = 'name Apple Lossless at once'
        alac = check_undecodable('alac', 'alac', 'audio/mp4; codecs="alac"', ALAC_MESSAGE)
        if alac == 'named at once':
            dock.screenshot(path=str(output / 'audition-alac-dock.png'))
        phase = 'name compressed AIFF-C at once'
        # WebKit on Linux neither plays IMA ADPCM AIFF-C nor reports an error, so the page must not wait for one.
        aifc = check_undecodable('aifc', 'aifc', 'audio/aiff', AIFC_MESSAGE)
        if aifc == 'named at once':
            dock.screenshot(path=str(output / 'audition-aifc-dock.png'))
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

        if tools:
            page.unroute(grant_url, without_decoder)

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
                'ffmpeg': decoded or 'not installed', 'alac': alac, 'aifc': aifc, 'wma': wma}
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

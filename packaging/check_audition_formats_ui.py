"""Audition synthetic AIFF as WAV; play ALAC, compressed AIFF-C and WMA through FFmpeg, or name them at once.

With FFmpeg, the page still samples a large MP3 that the browser plays itself, and FFmpeg measures it only
when the page gives no waveform.
"""

from copy import deepcopy
import json
import os
from pathlib import Path
import re
import struct
import subprocess
import time

import numpy as np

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
# How long the page waits for the length of a file that never reports one, in the silent failure checks (ms).
SILENT_WAIT = 4000
# An engine that neither plays a file it cannot decode nor reports it: while window.silentMediaFailure is set, media
# errors never reach the page and the promise of play() never settles.
SILENT_MEDIA = """(() => {
  const play = HTMLMediaElement.prototype.play;
  HTMLMediaElement.prototype.play = function () {
    if (!window.silentMediaFailure) return play.call(this);
    play.call(this).catch(() => {});
    return new Promise(() => {});
  };
  window.swallowedMediaErrors = 0;
  window.addEventListener('error', event => {
    if (!window.silentMediaFailure || !(event.target instanceof HTMLMediaElement)) return;
    window.swallowedMediaErrors++;
    event.stopImmediatePropagation();
  }, true);
})();"""


# Sample layouts Workbench sends as WAV, by track: (bits, channels, floating point, seconds).
# Besides 16-bit stereo, each browser plays 8-, 24- and 32-bit integer, 32-bit float and six channels,
# which the server sends with WAVE_FORMAT_EXTENSIBLE.
AIFF_LAYOUTS = {
    'aiff': (16, 2, False, 8),
    'aiff8': (8, 2, False, 6),
    'aiff24': (24, 2, False, 6),
    'aiff32': (32, 2, False, 6),
    'aiff-float': (32, 2, True, 6),
    'aiff-6ch': (16, 6, False, 6),
}


def layout_name(identity):
    bits, channels, floating, _ = AIFF_LAYOUTS[identity]
    return f'{bits}-bit {"float" if floating else "integer"} {channels}-channel AIFF'


def write_aiff(path, duration, frequency, rate=16000, bits=16, channels=2, floating=False):
    """Big-endian AIFF, or AIFF-C 'fl32' for float samples: a quiet first half, then a loud second half.

    Every channel carries the same tone.
    """
    frames = rate * duration
    index = np.arange(frames)
    level = np.where(index < rate * (duration // 2), 1500 / 32768, 12500 / 32768)
    tone = np.repeat((level * np.sin(2 * np.pi * frequency * index / rate))[:, None], channels, axis=1)
    if floating:
        sound = tone.astype('>f4').tobytes()
    else:
        # Signed samples, left-aligned in four big-endian bytes, keep their leading bytes.
        width = (bits + 7) // 8
        scaled = np.round(tone * (2 ** (bits - 1) - 1)).astype(np.int64) << (32 - bits)
        sound = scaled.astype('>i4').view(np.uint8).reshape(-1, 4)[:, :width].tobytes()
    exponent = rate.bit_length() - 1
    common = struct.pack('>hIh', channels, frames, bits) + struct.pack('>HQ', 16383 + exponent, rate << (63 - exponent))
    if floating:
        name = b'32-bit floating point'
        common += b'fl32' + bytes([len(name)]) + name + b'\0' * (len(name) % 2 == 0)
    chunks = (b'COMM' + struct.pack('>I', len(common)) + common + b'\0' * (len(common) & 1) +
              b'SSND' + struct.pack('>III', len(sound) + 8, 0, 0) + sound)
    kind = b'AIFC' if floating else b'AIFF'
    path.write_bytes(b'FORM' + struct.pack('>I', 4 + len(chunks)) + kind + chunks)


def wav_format(header):
    """(extensible, sample format tag, channels, rate, bits, data bytes) from the start of a WAV stream."""
    assert header[:4] == b'RIFF' and header[8:16] == b'WAVEfmt ', header[:16]
    length = int.from_bytes(header[16:20], 'little')
    tag, channels, rate, _, _, bits = struct.unpack('<HHIIHH', header[20:36])
    extensible = tag == 0xFFFE
    if extensible:
        tag = int.from_bytes(header[44:46], 'little')
    data = 20 + length
    assert header[data : data + 4] == b'data', header
    return extensible, tag, channels, rate, bits, int.from_bytes(header[data + 4 : data + 8], 'little')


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


def check_wma_size(tools, path, size, rate, channels):
    """Compare the served WAV with the encoded fixture, including ASF packet padding."""
    # FFmpeg builds can assign slightly different durations to the same eight-second
    # source. Probe the fixture independently of Workbench's stream and WAV metadata.
    metadata = json.loads(subprocess.check_output([
        tools.ffprobe, '-v', 'error', '-select_streams', 'a:0', '-show_entries',
        'stream=duration:format=duration', '-of', 'json', str(path),
    ], timeout=15))
    seconds = float(metadata['streams'][0].get('duration') or metadata['format']['duration'])
    assert abs(seconds - 8) < 0.1, metadata
    frames, extra = divmod(size - 44, channels * 2)
    # ffprobe prints decimal seconds. Allow one PCM frame for rounding.
    assert not extra and abs(frames - round(seconds * rate)) <= 1, (size, rate, channels, metadata)
    return {'encoded_seconds': seconds, 'wav_frames': frames, 'wav_bytes': size}


def encode_mix(tools, path, minutes=6):
    """An invented 320 kbps MP3 larger than 12 MiB, which the page samples instead of decoding it whole.

    Quiet for the first half, loud for the second.
    """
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
    durations = {'mix': 360}
    for identity, (bits, channels, floating, seconds) in AIFF_LAYOUTS.items():
        files.setdefault(identity, folder / f'Synthetic {identity}.{"aifc" if floating else "aiff"}')
        write_aiff(files[identity], seconds, 220, bits=bits, channels=channels, floating=floating)
        durations[identity] = seconds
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
                     'current_path': str(path), 'genre': 'Synthetic', 'duration': durations.get(identity, 8),
                     'bpm': 120, 'play_count': 1})
              for identity, path in files.items()]
    snapshot = {'schema': 1, 'scope_key': 'synthetic:audition-formats', 'source_kind': 'Synthetic audition formats',
                'tracks': tracks, 'playlists': [], 'capabilities': {}}
    sid = store.save_snapshot(snapshot, 'Audition formats synthetic collection')['id']
    original_snapshot = deepcopy(store.snapshot(sid))

    context = browser.new_context(locale='en-US', viewport={'width': 1440, 'height': 1000})
    context.add_init_script("localStorage.setItem('library-workbench.language.v1','en');")
    context.add_init_script(SILENT_MEDIA)
    page = context.new_page()
    dock = page.locator('#audition-dock')
    status = dock.locator('#audition-status')
    toggle = dock.locator('#audition-toggle')
    errors, requests, launches = [], [], []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.on('request', lambda request: requests.append((request.method, request.url)))
    page.route('**/api/playback/open', lambda route: (launches.append(route.request.post_data_json),
                                                      route.fulfill(json={'opened': True})))
    reveals = []
    page.route('**/api/playback/reveal', lambda route: (reveals.append(route.request.post_data_json),
                                                        route.fulfill(json={'revealed': True})))
    grant_url = base + '/api/playback/preview'
    phase = 'load collection'

    def open_audition(identity, *, keyboard=False):
        page.wait_for_function("""id => {
            const node=[...document.querySelectorAll('#dj-tracks:not(.insight-loading) [data-play-track]')]
              .find(row => row.dataset.playTrack===id);
            if(!node || !node.getClientRects().length)return false;
            node.scrollIntoView({block:'center'});
            return !node.disabled;
        }""", arg=identity, timeout=12000)
        button = page.locator('#dj-tracks [data-play-track="' + identity + '"]')
        with page.expect_response(lambda response: response.url == grant_url and response.request.method == 'POST') as grant:
            if keyboard:
                button.focus()
                expect(button).to_be_focused()
                button.press('Enter')
            else:
                button.click()
        assert grant.value.ok, grant.value.status
        expect(dock).to_be_visible()
        return grant.value.json()

    def play_aiff_as_wav(identity, bits, channels, floating, seconds):
        """Play, read, seek and draw one AIFF sample layout, which the server sends as WAV."""
        nonlocal phase
        name = layout_name(identity)
        phase = f'play {name} as WAV in {browser.browser_type.name}'
        with page.expect_response(lambda response: response.url.endswith('/waveform')) as waveform:
            preview = open_audition(identity)
            stream = grant_url + '/' + preview['id']
            assert (preview['codec'], preview['media_type']) == ('pcm', 'audio/wav'), preview
            outcome = page.wait_for_function("""src => {
                const player=document.querySelector('#audition-audio');
                if(player.currentSrc!==src)return false;
                if(player.error)return {error:[player.error.code,player.error.message]};
                return player.readyState>=2 && !player.paused && player.currentTime>0 && {playing:true};
            }""", arg=stream).json_value()
            # A browser without a decoder for this WAV layout fails here by name. The assertion stays inside the
            # block: the page asks for the waveform only once playback starts, so leaving the block first would
            # wait out the response timeout instead.
            assert outcome.get('playing'), f'{browser.browser_type.name} cannot play {name} sent as WAV: {outcome}'
        expect(status).to_have_text('')
        duration = page.evaluate('document.querySelector("#audition-audio").duration')
        assert abs(duration - seconds) < 0.1, (name, duration)

        phase = f'read {name} as WAV'
        head = context.request.head(stream)
        assert head.status == 200 and head.headers['content-type'] == 'audio/wav', head.headers
        assert int(head.headers['content-length']) == preview['size'], (head.headers, preview)
        part = context.request.get(stream, headers={'Range': 'bytes=0-79'})
        assert part.status == 206 and part.headers['content-range'] == f'bytes 0-79/{preview["size"]}'
        width = (bits + 7) // 8
        expected = (channels > 2, 3 if floating else 1, channels, 16000, width * 8, 16000 * seconds * channels * width)
        assert wav_format(part.body()) == expected, (name, wav_format(part.body()), expected)
        if identity == 'aiff':
            # 16-bit stereo: a plain 44-byte header in place of the 54-byte AIFF header.
            assert preview['size'] == len(original_audio[files['aiff']]) - 54 + 44
            part = context.request.get(stream, headers={'Range': 'bytes=36-47'})
            assert part.status == 206 and part.headers['content-range'] == f'bytes 36-47/{preview["size"]}'
            assert part.body()[:4] == b'data'

        phase = f'waveform of the {name}'
        assert waveform.value.ok
        peaks = waveform.value.json()['peaks']
        assert len(peaks) >= 8 and max(peaks[-len(peaks) // 4:]) > 2 * max(peaks[:len(peaks) // 4]) > 0, (name, peaks)
        page.wait_for_function('!document.querySelector("#audition-waveform").hidden')
        expect(dock.locator('#audition-waveform')).to_be_visible()

        phase = f'seek within the {name}'
        target = seconds / 2
        before = page.evaluate('document.querySelector("#audition-audio").currentTime')
        assert before < target - 1, (name, before)
        dock.locator('#audition-seek').evaluate("""(slider, target) => {
          slider.value=String(target);
          slider.dispatchEvent(new Event('input',{bubbles:true}));
        }""", target)
        page.wait_for_function("""target => {const player=document.querySelector('#audition-audio');
            return !player.seeking && player.currentTime>target-.1;}""", arg=target)
        # Playback goes on from the new position.
        page.wait_for_function('target => document.querySelector("#audition-audio").currentTime>target+.3', arg=target)
        if identity == 'aiff':
            dock.screenshot(path=str(output / 'audition-aiff-dock.png'))
        toggle.click()
        page.wait_for_function('document.querySelector("#audition-audio").paused')
        return name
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
        size = int(head.headers['content-length'])
        if identity == 'wma':
            decoded['wma_length'] = check_wma_size(tools, files[identity], size, rate, channels)
        else:
            assert abs(size - 44 - 8 * rate * channels * 2) <= 0.01 * rate * channels * 2, (identity, size)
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
            # note in docs/TRACK-PLAYBACK.md). Until the file gives its length, the page stops waiting after
            # 10 seconds and retries with FFmpeg; once WebKit has read the length, there is no failure to retry.
            try:
                page.wait_for_function(playing, arg=[stream, stream + '/decoded'], timeout=25000)
            except PlaywrightTimeout:
                assert page.evaluate('document.querySelector("#audition-audio").readyState') >= 1
                toggle.click()
                return 'no decode error reported after its length'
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

    def unreadable_stream(route):
        """The file as a 200 response no browser can decode; header requests reach the server."""
        if route.request.method == 'GET':
            route.fulfill(status=200, content_type='audio/wav', body=b'Not audio, only synthetic text.\n' * 512)
        else:
            route.continue_()

    def silent_failure(identity, waiting):
        """Open a track whose file the browser can neither decode nor report, until `waiting` returns."""
        original = re.compile(re.escape(grant_url) + r'/[a-f0-9]{48}$')
        # Close the bar, so that Play starts a new preview of a track that is still open there.
        if dock.is_visible():
            dock.locator('#audition-close').click()
            expect(dock).to_be_hidden()
        page.evaluate('wait => {window.silentMediaFailure=true;window.auditionLoadTimeout=wait;'
                      'window.swallowedMediaErrors=0;}', SILENT_WAIT)
        page.route(original, unreadable_stream)
        try:
            before = len(requests)
            started = time.monotonic()
            # The failure dialog transfers focus only if it is still on the
            # trigger or in the player. A pointer click can focus the list on macOS.
            preview = open_audition(identity, keyboard=True)
            stream = grant_url + '/' + preview['id']
            # The bar waits for the file at first, as for any file.
            expect(status).to_have_text('Loading audio…')
            waiting(stream)
            waited = time.monotonic() - started
        finally:
            page.unroute(original, unreadable_stream)
            page.evaluate('() => {window.silentMediaFailure=false;delete window.auditionLoadTimeout;}')
        assert waited >= SILENT_WAIT / 1000 * 0.9, waited
        urls = [url for _, url in requests[before:]]
        assert stream in urls, urls
        return {'seconds': round(waited, 1), 'swallowed_errors': page.evaluate('window.swallowedMediaErrors')}

    def check_silent_retry(identity):
        """With FFmpeg, a file the browser neither plays nor reports, while play() never settles, is played
        from FFmpeg's output once the page stops waiting for its length."""
        result = silent_failure(identity, lambda stream: page.wait_for_function("""src => {
            const player=document.querySelector('#audition-audio');
            return player.currentSrc===src && player.readyState>=2 && !player.paused && player.currentTime>0;
        }""", arg=stream + '/decoded', timeout=SILENT_WAIT + 20000))
        expect(status).to_have_text('')
        dock.locator('#audition-close').click()
        expect(dock).to_be_hidden()
        return {'outcome': 'retried with FFmpeg after the wait', **result}

    def check_silent_failure(identity):
        """Without FFmpeg, the same file ends the wait with the message that this browser could not decode it.
        Retry stays: the browser reported nothing, and the file may only have been slow to arrive."""
        result = silent_failure(identity, lambda stream: expect(status).to_have_text(
            DECODE_MESSAGE, timeout=SILENT_WAIT + 20000))
        expect(toggle).to_be_enabled()
        expect(toggle).to_have_attribute('data-transport', 'retry')
        expect(dock.locator('#audition-external')).to_be_enabled()
        assert not page.evaluate('document.querySelector("#audition-audio").currentSrc').endswith('/decoded')
        # #280: the failure itself offers the ways to the file, and focus moves to the first of them.
        fallback = dock.locator('#audition-fallback')
        expect(fallback).to_be_visible()
        expect(dock.locator('#audition-fallback-open')).to_be_focused()
        expect(dock.locator('#audition-fallback-retry')).to_be_visible()
        expect(dock.locator('#audition-fallback-ffmpeg')).to_be_visible()
        expect(dock.locator('#audition-fallback-ffmpeg [data-help-doc="track-playback"]')).to_be_visible()
        dock.locator('#audition-fallback-reveal').click()
        page.wait_for_function('document.querySelector("#toast").textContent.includes("file manager")')
        assert reveals == [{'snapshot': sid, 'track_id': identity}], reveals
        dock.screenshot(path=str(output / 'audition-fallback-dock.png'))
        dock.locator('#audition-close').click()
        expect(dock).to_be_hidden()
        expect(fallback).to_be_hidden()
        # The list remembers the failure: its Play button now opens the file instead of failing again.
        button = page.locator('#dj-tracks [data-play-track="' + identity + '"]')
        expect(button).to_have_attribute('data-play-hint', 'failed')
        grants = sum(1 for method, url in requests if method == 'POST' and url == grant_url)
        opened = len(launches)
        button.click()
        for _ in range(100):
            if len(launches) > opened:
                break
            page.wait_for_timeout(50)
        assert len(launches) == opened + 1 and launches[-1] == {'snapshot': sid, 'track_id': identity}, launches
        assert sum(1 for method, url in requests if method == 'POST' and url == grant_url) == grants
        expect(dock).to_be_hidden()
        return {'outcome': 'named after the wait, with a working fallback', **result}

    def check_page_first(identity):
        """With FFmpeg, the page still samples a large MP3 the browser plays itself and does not ask FFmpeg."""
        before = len(requests)
        page.evaluate('window.pageWaveformReads=0')
        preview = open_audition(identity)
        assert (preview['codec'], preview['media_type'], preview.get('decoder')) == (
            None, 'audio/mpeg', 'ffmpeg'), preview
        assert preview['size'] > 12 * 1024 * 1024, preview
        stream = grant_url + '/' + preview['id']
        page.wait_for_function('!document.querySelector("#audition-waveform").hidden', timeout=30000)
        assert page.evaluate('window.pageWaveformReads') == 1
        urls = [url for _, url in requests[before:]]
        assert not any(url.endswith('/decoded/waveform') for url in urls), urls
        # The page sampled the file with byte ranges of the stream the browser plays.
        assert page.evaluate('document.querySelector("#audition-audio").currentSrc') == stream
        dock.locator('#audition-close').click()
        expect(dock).to_be_hidden()
        return 'page waveform first'

    def check_server_waveform(identity):
        """With FFmpeg, an MP3 the page gives no waveform for gets its waveform from FFmpeg."""
        opened = {}
        # The page's own reading gives no levels, as when its byte ranges fail.
        page.evaluate('window.pageWaveformReads=0;window.pageWaveformFails=true')
        with page.expect_response(lambda response: 'url' in opened and response.url == opened['url'],
                                  timeout=60000) as waveform:
            preview = open_audition(identity)
            opened['url'] = grant_url + '/' + preview['id'] + '/decoded/waveform'
            assert (preview['codec'], preview['media_type'], preview.get('decoder')) == (
                None, 'audio/mpeg', 'ffmpeg'), preview
            stream = grant_url + '/' + preview['id']
            page.wait_for_function("""src => {
                const player=document.querySelector('#audition-audio');
                return player.currentSrc===src && player.readyState>=2 && !player.paused && player.currentTime>0;
            }""", arg=stream)
        assert waveform.value.ok
        peaks = waveform.value.json()['peaks']
        assert len(peaks) == 180 and min(peaks[100:170]) > 2 * max(peaks[:80]) >= 0, peaks
        page.wait_for_function('!document.querySelector("#audition-waveform").hidden')
        # The browser plays the original file; the page tried its own waveform first.
        assert page.evaluate('document.querySelector("#audition-audio").currentSrc') == stream
        assert page.evaluate('window.pageWaveformReads') == 1
        page.evaluate('window.pageWaveformFails=false')
        dock.screenshot(path=str(output / f'audition-{identity}-waveform-dock.png'))
        dock.locator('#audition-close').click()
        expect(dock).to_be_hidden()
        return 'waveform from FFmpeg after the page gave none'

    def check_page_waveform(identity):
        """Without FFmpeg, the same MP3 never asks for FFmpeg's waveform: the page samples it with byte ranges."""
        before = len(requests)
        page.evaluate('window.pageWaveformReads=0')
        preview = open_audition(identity)
        assert 'decoder' not in preview, preview
        stream = grant_url + '/' + preview['id']
        page.wait_for_function('() => window.pageWaveformReads>0', timeout=30000)
        page.wait_for_function('!document.querySelector("#audition-waveform").hidden', timeout=30000)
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
        # Count the page's own waveform reading, which comes before FFmpeg's waveform; a check can make it
        # give no levels.
        page.evaluate("""() => {const read=window.AuditionWaveform.read;window.pageWaveformReads=0;
            window.AuditionWaveform.read=(...args) => {window.pageWaveformReads++;
              return window.pageWaveformFails ? Promise.resolve([]) : read(...args);};}""")

        played = {}
        for identity, (bits, channels, floating, seconds) in AIFF_LAYOUTS.items():
            played[identity] = play_aiff_as_wav(identity, bits, channels, floating, seconds)

        decoded = {}
        if tools:
            for identity in MEDIA_TYPES:
                phase = f'play {identity} decoded by FFmpeg, seek and draw its waveform'
                decoded[identity] = check_decoded(identity)
            phase = 'retry a WAV the browser cannot decode with FFmpeg'
            decoded['adpcm'] = check_retry('adpcm')
            phase = 'retry with FFmpeg a file the browser neither plays nor reports'
            decoded['silent'] = check_silent_retry('adpcm')
            phase = 'sample a large MP3 in the page with FFmpeg offered'
            decoded['mix'] = check_page_first('mix')
            phase = 'draw the waveform of a large MP3 from FFmpeg when the page gives none'
            decoded['mix_page_failed'] = check_server_waveform('mix')
            if decoded['alac'] == 'decoded with FFmpeg':
                phase = 'report a file that FFmpeg cannot decode either'
                refused = re.compile(re.escape(grant_url) + r'/[a-f0-9]{48}/decoded$')
                page.route(refused, lambda route: route.fulfill(status=415, body=''))
                open_audition('alac')
                expect(status).to_have_text(DECODE_MESSAGE)
                expect(toggle).to_be_disabled()
                expect(dock.locator('#audition-external')).to_be_enabled()
                # #280: FFmpeg could not decode it either, so FFmpeg's help is not offered, and the list remembers.
                expect(dock.locator('#audition-fallback')).to_be_visible()
                expect(dock.locator('#audition-fallback-ffmpeg')).to_be_hidden()
                expect(dock.locator('#audition-fallback-retry')).to_be_hidden()
                expect(page.locator('#dj-tracks [data-play-track="alac"]')).to_have_attribute('data-play-hint', 'failed')
                page.unroute(refused)
                # A later successful play forgets the failure; the next check needs a new preview of this track.
                page.evaluate("id => document.dispatchEvent(new CustomEvent('workbench-audition-played',"
                              "{detail: {source: {snapshot: id}, trackId: 'alac'}}))", sid)
                expect(page.locator('#dj-tracks [data-play-track="alac"]')).not_to_have_attribute('data-play-hint', 'failed')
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
            phase = 'sample a large MP3 in the page without FFmpeg'
            decoded['mix_without_ffmpeg'] = check_page_waveform('mix')

        phase = 'name a file the browser neither plays nor reports, without FFmpeg'
        silent = check_silent_failure('aiff')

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
        # The list's Play opened the file that failed earlier (#280); the bar opened this one.
        assert launches == [{'snapshot': sid, 'track_id': 'aiff'}, {'snapshot': sid, 'track_id': 'wma'}], launches

        assert all(url.startswith(base) or url.startswith('blob:') for _, url in requests)
        assert not errors, errors
        assert store.snapshot(sid) == original_snapshot
        assert all(path.read_bytes() == before for path, before in original_audio.items())
        return {'aiff_as_wav': list(played.values()), 'aiff_range': True, 'aiff_waveform': True, 'aiff_seek': True,
                'ffmpeg': decoded or 'not installed', 'alac': alac, 'aifc': aifc, 'wma': wma, 'silent': silent}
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

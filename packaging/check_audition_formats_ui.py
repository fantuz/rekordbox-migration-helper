"""Audition synthetic AIFF as WAV, and name ALAC, compressed AIFF-C and WMA at once."""

from copy import deepcopy
from pathlib import Path
import struct

import numpy as np

from ui_navigation import select_collection
from localization import catalogues
from metadata_export import track

ALAC_MESSAGE = ('Apple Lossless (ALAC) cannot be played in this browser. '
                'Safari can play it, or open it in your default media player.')
WMA_MESSAGE = 'Windows Media Audio cannot be played in a browser. Open it in your default media player.'
AIFC_MESSAGE = ('This AIFF-C encoding cannot be played in this browser. '
                'Safari may play it, or open it in your default media player.')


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


def check_audition_formats_ui(browser, base, store, root, output, original_sid):
    from playwright.sync_api import expect

    folder = root / 'audition-formats'
    folder.mkdir()
    files = {'aiff': folder / 'Synthetic tone 日本語.aiff', 'alac': folder / 'Synthetic lossless.m4a',
             'wma': folder / 'Synthetic windows.wma', 'aifc': folder / 'Synthetic compressed.aifc'}
    durations = {}
    for identity, (bits, channels, floating, seconds) in AIFF_LAYOUTS.items():
        files.setdefault(identity, folder / f'Synthetic {identity}.{"aifc" if floating else "aiff"}')
        write_aiff(files[identity], seconds, 220, bits=bits, channels=channels, floating=floating)
        durations[identity] = seconds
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

        played = {}
        for identity, (bits, channels, floating, seconds) in AIFF_LAYOUTS.items():
            played[identity] = play_aiff_as_wav(identity, bits, channels, floating, seconds)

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
        return {'aiff_as_wav': list(played.values()), 'aiff_range': True, 'aiff_waveform': True, 'aiff_seek': True,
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

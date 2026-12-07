"""Draw the player waveform for an MP3, which the page measures itself and FFmpeg measures only when the page cannot.

First as a Workbench without FFmpeg, with the decoder removed from each grant: a small MP3 is decoded
whole by the page. A large or long one is sampled with byte ranges, and the check counts the bytes those
ranges read. A variable-bitrate MP3 must place each level at its time, not at its byte position. A large
FLAC file is not sampled, and the player says that it has no waveform.

While the first request for a waveform is held back, the waveform row says that it is being measured, at
the same height as the waveform and as the note that there is none, which replace it.

Then, when the server finds FFmpeg, with the grant as it is: the page still samples the large and long MP3
files and does not ask FFmpeg for them. FFmpeg measures the large FLAC file, which the page cannot, and an MP3
whose byte ranges the page fails to read: in order up to 10 minutes and at 60 windows above.
"""

from copy import deepcopy
from pathlib import Path
import os
import re
import shutil
import struct
import subprocess
import time

from ui_navigation import select_collection
import ffmpeg_decoder
from metadata_export import track

# Repeat the steps of AuditionWaveform.read, so a failure says which one stopped.
DIAGNOSE = """async ({path, size}) => {
  const result = {size, duration: document.querySelector('#audition-audio').duration,
                  offline: typeof OfflineAudioContext};
  try {
    const response = await fetch(path, {cache: 'no-store', credentials: 'same-origin'});
    result.status = response.status;
    result.contentLength = response.headers.get('Content-Length');
    const data = await response.arrayBuffer();
    result.bytes = data.byteLength;
    try {
      const audio = await new OfflineAudioContext(1, 1, 8000).decodeAudioData(data);
      result.decoded = {duration: audio.duration, channels: audio.numberOfChannels, rate: audio.sampleRate};
    } catch (error) {
      result.decodeError = String(error);
    }
  } catch (error) {
    result.fetchError = String(error);
  }
  return result;
}"""

# Painted pixels in each column of the waveform canvas: the height of the bar drawn there.
DRAWN = """() => {
  const canvas = document.querySelector('#audition-waveform');
  if (canvas.hidden || !canvas.width || !canvas.height) return [];
  const pixels = canvas.getContext('2d').getImageData(0, 0, canvas.width, canvas.height).data;
  const columns = new Array(canvas.width).fill(0);
  for (let index = 3; index < pixels.length; index += 4) columns[((index - 3) / 4) % canvas.width] += pixels[index] > 0;
  return columns;
}"""

# The line the cues sit on when there is no waveform. With force, it is shown for a moment, within one
# task, so nothing repaints.
BASELINE = """(force) => {
  const canvas = document.querySelector('#audition-waveform'), hidden = canvas.hidden;
  if (force) canvas.hidden = true;
  const line = getComputedStyle(document.querySelector('#audition-cues'), '::before');
  const result = {content: line.content, style: line.borderTopStyle, width: line.borderTopWidth,
                  colour: line.borderTopColor, canvasHidden: canvas.hidden,
                  muted: getComputedStyle(document.querySelector('#audition-dock')).getPropertyValue('--muted').trim()};
  canvas.hidden = hidden;
  return result;
}"""

NOTE_SHOWN = '() => document.querySelector("#audition-waveform-note")?.hidden === false'

# What the waveform row shows, its height, what was announced and where the focus is.
WAVEFORM_ROW = """() => {
  const shown = id => document.querySelector(id).hidden === false;
  const live = document.querySelector('#audition-waveform-live');
  return {waveform: shown('#audition-waveform'), measuring: shown('#audition-waveform-measuring'),
          note: shown('#audition-waveform-note'), height: document.querySelector('.audition-scrubber').offsetHeight,
          announced: live.textContent, live: live.getAttribute('aria-live'), focus: document.activeElement?.id || ''};
}"""

# Sampling reads at most 120 ranges of 24 KiB, up to two 4 KiB reads at the start of the file for the
# tag size and the first audio frame, and 160 bytes at the end for trailing tags, three at a time.
SAMPLED_BYTES_LIMIT = 120 * 24 * 1024 + 2 * 4096 + 160


def rise_at(columns):
    """Where the drawn level first passes halfway between its lowest and highest bar, as a fraction of the width."""
    heights = [height for height in columns if height]
    middle = (min(heights) + max(heights)) / 2
    return next(index for index, height in enumerate(columns) if height > middle) / len(columns)


def rgb(colour):
    """A CSS hex colour as the rgb() text that getComputedStyle reports."""
    value = colour.lstrip('#')
    if len(value) == 3:
        value = ''.join(digit * 2 for digit in value)
    return 'rgb({}, {}, {})'.format(*(int(value[at : at + 2], 16) for at in (0, 2, 4)))


def audio_command(path, kind, seconds):
    """FFmpeg arguments for a synthetic file. Rising MP3s rise in level from 0.1 to 0.9 over the track.

    The step MP3 is almost silent for its first half and loud noise for its second half, encoded at a
    variable bitrate, so its first half takes far fewer bytes than its second. The tagged step MP3 has
    a constant bitrate and no Xing or Info header, so only its trailing tags say where its audio ends.
    The FLAC file is noise in two channels, which compresses badly, so 80 seconds are larger than 12 MiB.
    """
    ffmpeg = shutil.which('ffmpeg')
    if not ffmpeg:
        raise RuntimeError('FFmpeg is needed to make the synthetic audio for the waveform check')
    command = [ffmpeg, '-nostdin', '-hide_banner', '-loglevel', 'error']
    if kind == 'flac':
        sources = [f'anoisesrc=d={seconds}:a=0.9:r=44100:seed={seed}' for seed in (1, 2)]
        return [
            *command,
            *('-f', 'lavfi', '-i', sources[0], '-f', 'lavfi', '-i', sources[1]),
            *('-filter_complex', 'amerge=inputs=2', '-c:a', 'flac', '-compression_level', '0'),
            *('-sample_fmt', 's16', str(path)),
        ]
    if kind in ('step', 'tagged-step'):
        half = seconds / 2
        step = f"aevalsrc='if(lt(t,{half}),0.01*sin(2*PI*330*t),0.7*(2*random(0)-1))':s=44100:d={seconds}"
        rate = ('-q:a', '0', '-ac', '2') if kind == 'step' else ('-b:a', '64k', '-ac', '1', '-write_xing', '0')
        return [*command, '-f', 'lavfi', '-i', step, '-c:a', 'libmp3lame', *rate, '-compression_level', '9', str(path)]
    tone = f"aevalsrc='(0.1+0.8*t/{seconds})*sin(2*PI*330*t)|(0.1+0.8*t/{seconds})*sin(2*PI*331*t)':s=44100:d={seconds}"
    return [*command, '-f', 'lavfi', '-i', tone, '-c:a', 'libmp3lame', '-b:a', kind, str(path)]


def append_tags(path):
    """Add an APEv2 tag with 2 MiB of invented cover art and an ID3v1 tag after the audio, as some taggers do."""
    art = bytes(2 * 1024 * 1024)
    item = struct.pack('<II', len(art), 2) + b'Cover Art (Front)\x00' + art
    size = len(item) + 32

    def block(flags):
        return b'APETAGEX' + struct.pack('<IIII', 2000, size, 1, flags) + bytes(8)

    with path.open('ab') as audio:
        audio.write(block(0xA0000000) + item + block(0x80000000) + b'TAG' + bytes(125))


def write_audio(jobs):
    """Make every synthetic file at once, since each FFmpeg run uses one processor."""
    runs = [subprocess.Popen(audio_command(*job)) for job in jobs]
    failed = [job[0].name for job, run in zip(jobs, runs) if run.wait() != 0]
    if failed:
        raise RuntimeError(f'FFmpeg could not make {failed}')


def check_audition_waveform_ui(browser, base, store, root, output, original_sid):
    from playwright.sync_api import expect

    # The checks find FFmpeg as the Workbench server does: both read WORKBENCH_FFMPEG and PATH.
    tools = ffmpeg_decoder.locate()
    if tools is None and os.environ.get('GITHUB_ACTIONS') == 'true':
        raise AssertionError('Install FFmpeg on the runner, so the waveform measured by FFmpeg is checked')
    folder = root / 'audition-waveform'
    folder.mkdir()
    # Typical DJ files: a 320 kbps track larger than 12 MB, and an 11-minute mix. The page's own decoder
    # used to skip both, so they showed no waveform, only the flat cue baseline.
    files = {
        'mp3': folder / 'Synthetic rising tone.mp3',
        'mp3-cues': folder / 'Synthetic rising tone with cues.mp3',
        'mp3-large': folder / 'Synthetic large mix.mp3',
        'mp3-long': folder / 'Synthetic long mix.mp3',
        'mp3-vbr-step': folder / 'Synthetic variable bitrate step.mp3',
        'mp3-tagged-step': folder / 'Synthetic tagged step.mp3',
        'flac-large': folder / 'Synthetic large lossless.flac',
    }
    durations = {'mp3': 20, 'mp3-cues': 20, 'mp3-large': 330, 'mp3-long': 660, 'flac-large': 80}
    durations.update({'mp3-vbr-step': 660, 'mp3-tagged-step': 660})
    kinds = {'mp3-large': '320k', 'mp3-long': '64k', 'mp3-vbr-step': 'step', 'mp3-tagged-step': 'tagged-step'}
    kinds['flac-large'] = 'flac'
    write_audio([(path, kinds.get(identity, '128k'), durations[identity]) for identity, path in files.items()])
    append_tags(files['mp3-tagged-step'])
    original_audio = {path: path.read_bytes() for path in files.values()}
    tracks = [
        track(
            {
                'id': identity,
                'title': 'Synthetic ' + identity,
                'artist': 'Invented waveform artist',
                'current_path': str(path),
                'genre': 'Synthetic',
                'duration': durations[identity],
                'bpm': 120,
                'play_count': 1,
            }
        )
        for identity, path in files.items()
    ]
    for index, identity in enumerate(files):
        if identity in ('mp3', 'mp3-vbr-step', 'mp3-tagged-step'):
            continue
        tracks[index]['playback_cues'] = [
            {'seconds': 4, 'kind': 'memory', 'name': 'Invented intro'},
            {'seconds': 12, 'kind': 'hot', 'letter': 'A', 'color': '#1d4ed8', 'name': 'Drop'},
        ]
    snapshot = {
        'schema': 1,
        'scope_key': 'synthetic:audition-waveform',
        'source_kind': 'Synthetic audition waveform',
        'tracks': tracks,
        'playlists': [],
        'capabilities': {},
    }
    sid = store.save_snapshot(snapshot, 'Audition waveform synthetic collection')['id']
    original_snapshot = deepcopy(store.snapshot(sid))

    context = browser.new_context(locale='en-US', viewport={'width': 1440, 'height': 1000})
    context.add_init_script("localStorage.setItem('library-workbench.language.v1','en');")
    page = context.new_page()
    dock = page.locator('#audition-dock')
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    grant_url = base + '/api/playback/preview'
    stream_url = re.compile(re.escape(grant_url) + r'/[a-f0-9]{48}')
    measured_url = re.compile(re.escape(grant_url) + r'/[a-f0-9]{48}/decoded/waveform')
    # The page's first request for a waveform, which the server answers for the files it measures itself.
    levels_url = re.compile(re.escape(grant_url) + r'/[a-f0-9]{48}/waveform')
    # Requests the page makes with fetch for the waveform. The media element's own requests have
    # the resource type "media" and are not counted.
    # "decoded" counts the page's requests for the waveform that FFmpeg measures.
    reads = {'requests': 0, 'bytes': 0, 'whole': 0, 'refused': 0, 'open': 0, 'most_open': 0, 'decoded': 0}

    def waveform_read(request):
        return request.resource_type == 'fetch' and stream_url.fullmatch(request.url) and request.method == 'GET'

    def read_started(request):
        if measured_url.fullmatch(request.url):
            reads['decoded'] += 1
        if waveform_read(request):
            reads['requests'] += 1
            reads['open'] += 1
            reads['most_open'] = max(reads['most_open'], reads['open'])

    def read_ended(request):
        if waveform_read(request):
            reads['open'] -= 1

    def read_answered(response):
        if not waveform_read(response.request):
            return
        if response.status == 206:
            reads['bytes'] += int(response.headers['content-length'])
        elif response.status == 200:
            reads['whole'] += 1
        else:
            reads['refused'] += 1

    page.on('request', read_started)
    page.on('requestfinished', read_ended)
    page.on('requestfailed', read_ended)
    page.on('response', read_answered)

    def without_decoder(route):
        """The grant as a Workbench without FFmpeg sends it."""
        response = route.fetch()
        details = response.json()
        details.pop('decoder', None)
        route.fulfill(response=response, json=details)

    def close_dock():
        dock.locator('#audition-close').click()
        expect(dock).to_be_hidden()

    phase = 'load collection'
    preview = None
    results = {}
    try:
        page.goto(base, wait_until='networkidle')
        page.evaluate('() => Journeys.load()')
        page.evaluate('(id) => Journeys.selectContext("snapshot:" + id, true)', sid)
        page.locator('.nav[data-view="insights"]').click()
        page.wait_for_selector('#dj-snapshot option[value="' + sid + '"]', state='attached')
        select_collection(page, '#dj-snapshot', sid)
        page.select_option('#dj-perspective', 'all')
        page.locator('#dj-filter-form button[type="submit"]').click()
        # Choosing the snapshot and submitting the filters each load the table. Rows from the first load can
        # appear before the second replaces them, so wait for the last load to finish before using a button.
        page.wait_for_selector('#dj-tracks:not(.insight-loading) [data-play-track="mp3"]')

        assert files['mp3-large'].stat().st_size > 12 * 1024 * 1024
        assert files['flac-large'].stat().st_size > 12 * 1024 * 1024
        heights = {'mp3': 23, 'mp3-cues': 48, 'mp3-large': 48, 'mp3-long': 48, 'mp3-vbr-step': 23}
        heights.update({'mp3-tagged-step': 23, 'flac-large': 48})
        plays_flac = page.evaluate('() => new Audio().canPlayType("audio/flac")')
        # Without FFmpeg, the server measures only WAV and AIFF: these waveforms come from the page.
        page.route(grant_url, without_decoder)
        for identity, height in heights.items():
            phase = 'draw the waveform of ' + identity + ' without FFmpeg'
            if identity == 'flac-large' and not plays_flac:
                results[identity] = 'skipped: this browser cannot play FLAC'
                continue
            button = page.locator('#dj-tracks [data-play-track="' + identity + '"]')
            button.scroll_into_view_if_needed()
            reads.update(requests=0, bytes=0, whole=0, refused=0, most_open=0, decoded=0)
            started = time.monotonic()
            with page.expect_response(lambda r: r.url == grant_url and r.request.method == 'POST') as grant:
                button.click()
            assert grant.value.ok, grant.value.status
            preview = grant.value.json()
            assert 'decoder' not in preview, preview
            expect(dock).to_be_visible()
            page.wait_for_function('() => !document.querySelector("#audition-audio").paused')
            if identity == 'flac-large':
                # A FLAC file larger than 12 MiB is neither decoded whole nor sampled. Once that is known, the
                # player says so in the waveform row, and the cues sit on the dashed time line.
                note = dock.locator('#audition-waveform-note')
                expect(note).to_be_visible(timeout=20000)
                expect(note).to_have_text('No waveform for this file')
                line = page.evaluate(BASELINE, False)
                assert line['canvasHidden'] and line['style'] == 'dashed', line
                assert line['width'] == '1px' and line['colour'] == rgb(line['muted']), line
                page.wait_for_timeout(500)
                assert page.evaluate('document.querySelector("#audition-waveform").hidden')
                assert reads['requests'] == 0 and reads['decoded'] == 0, reads
                row = dock.locator('.audition-scrubber').bounding_box()
                assert abs(row['height'] - height - 20) <= 1, row
                dock.screenshot(path=str(output / f'audition-waveform-{identity}.png'))
                results[identity] = {'seconds': round(time.monotonic() - started, 1), 'requests': reads['requests']}
                dock.locator('#audition-toggle').click()
                page.wait_for_function('document.querySelector("#audition-audio").paused')
                continue
            # This waveform comes from the page's own decoder. While it is measured, and once it is drawn,
            # the player does not say that it has none.
            assert not page.evaluate(NOTE_SHOWN), identity
            if identity == 'mp3-cues':
                # Without a waveform the cues sit on a dashed, muted line, not a flat waveform.
                line = page.evaluate(BASELINE, True)
                assert line['content'] not in ('none', 'normal') and line['style'] == 'dashed', line
                assert line['width'] == '1px' and line['colour'] == rgb(line['muted']), line
            page.wait_for_function('!document.querySelector("#audition-waveform").hidden', timeout=20000)
            seconds = time.monotonic() - started
            waveform = dock.locator('#audition-waveform')
            expect(waveform).to_be_visible()
            assert abs(waveform.bounding_box()['height'] - height) <= 1, waveform.bounding_box()
            columns = page.evaluate(DRAWN)
            assert sum(columns) > 0, 'The waveform canvas is visible but empty'
            # The synthetic level rises from 0.1 to 0.9, so the last quarter of the bars stands much
            # higher than the first quarter.
            quarter = len(columns) // 4
            early, late = sum(columns[:quarter]) / quarter, sum(columns[-quarter:]) / quarter
            assert late > 2 * early > 0, (identity, early, late)
            assert not page.evaluate(NOTE_SHOWN), identity
            assert reads['decoded'] == 0, reads
            dock.screenshot(path=str(output / f'audition-waveform-{identity}.png'))
            results[identity] = {'seconds': round(seconds, 1), 'rise': round(late / early, 1)}
            if identity in ('mp3-vbr-step', 'mp3-tagged-step'):
                # The level steps up at half the duration. In the variable-bitrate file the first half takes
                # far fewer bytes, so a level placed at its byte position would rise far too early. In the
                # tagged file, a level placed by the file size would rise early by the size of the tags.
                rise = rise_at(columns)
                assert abs(rise - 0.5) <= 0.03, (identity, rise)
                results[identity]['rise_at'] = round(rise, 3)
            if identity in ('mp3-large', 'mp3-long', 'mp3-vbr-step', 'mp3-tagged-step'):
                # Sampled with byte ranges: never the whole file, within the stated byte limit.
                assert reads['whole'] == 0 and reads['refused'] == 0, reads
                assert 0 < reads['bytes'] <= SAMPLED_BYTES_LIMIT, reads
                assert reads['most_open'] <= 3, reads
                results[identity].update(bytes=reads['bytes'], requests=reads['requests'], most_open=reads['most_open'])
            dock.locator('#audition-toggle').click()
            page.wait_for_function('document.querySelector("#audition-audio").paused')
        close_dock()

        # While the waveform is measured, the row says so; the waveform, or the note that there is none, then
        # takes its place at the same height, and the end of the wait is announced without moving the focus.
        # Without its own reads of the file, the page measures no levels for it. The media element's requests,
        # which do not use fetch, still play the file.
        refuse_reads = """(refuse) => {
          window.originalFetch = window.originalFetch || window.fetch;
          window.fetch = refuse ? (input, init) => {
            const url = typeof input === 'string' ? input : input.url;
            if (!/^\\/api\\/playback\\/preview\\/[a-f0-9]{48}$/.test(new URL(url, location.href).pathname)) {
              return window.originalFetch(input, init);
            }
            return Promise.reject(new TypeError('Synthetic read failure'));
          } : window.originalFetch;
        }"""
        held = []
        page.route(levels_url, lambda route: held.append(route))
        for identity, missing in (('mp3', False), ('mp3-cues', False), ('mp3', True)):
            phase = 'show the wait for the waveform of ' + identity + (' that is missing' if missing else '')
            height = heights[identity]
            page.evaluate(refuse_reads, missing)
            held.clear()
            button = page.locator('#dj-tracks [data-play-track="' + identity + '"]')
            button.scroll_into_view_if_needed()
            button.click()
            expect(dock).to_be_visible()
            measuring = dock.locator('#audition-waveform-measuring')
            expect(measuring).to_be_visible(timeout=20000)
            expect(measuring).to_have_text('Measuring waveform…')
            # The levels have not arrived while their request is held.
            page.wait_for_timeout(300)
            waiting = page.evaluate(WAVEFORM_ROW)
            assert len(held) == 1, held
            assert waiting['measuring'] and not waiting['waveform'] and not waiting['note'], waiting
            assert waiting['height'] == height + 20 and waiting['live'] == 'polite', waiting
            assert waiting['announced'] == '', waiting
            focus = waiting['focus']
            name = identity + ('-missing' if missing else '')
            dock.screenshot(path=str(output / f'audition-waveform-wait-{name}.png'))
            held.pop().fulfill(json={'peaks': []})
            if missing:
                expect(dock.locator('#audition-waveform-note')).to_be_visible(timeout=20000)
            else:
                page.wait_for_function('!document.querySelector("#audition-waveform").hidden', timeout=20000)
            done = page.evaluate(WAVEFORM_ROW)
            assert not done['measuring'] and done['waveform'] is not missing and done['note'] is missing, done
            assert done['height'] == waiting['height'] and done['focus'] == focus, done
            assert done['announced'] == ('No waveform for this file' if missing else 'Waveform ready'), done
            dock.screenshot(path=str(output / f'audition-waveform-waited-{name}.png'))
            results['wait ' + name] = {'height': done['height']}
            dock.locator('#audition-toggle').click()
            page.wait_for_function('document.querySelector("#audition-audio").paused')
        page.evaluate(refuse_reads, False)
        page.unroute(levels_url)
        close_dock()
        page.unroute(grant_url)

        # With FFmpeg offered, the page still measures what it can itself, since it is quicker and keeps the
        # FFmpeg processes free: it samples every MP3, and FFmpeg measures only the large FLAC file.
        sampled = ('mp3-large', 'mp3-long', 'mp3-vbr-step', 'mp3-tagged-step') if tools else ()
        if not tools:
            results['ffmpeg'] = 'not installed'

        def play(identity):
            button = page.locator('#dj-tracks [data-play-track="' + identity + '"]')
            button.scroll_into_view_if_needed()
            reads.update(requests=0, bytes=0, whole=0, refused=0, most_open=0, decoded=0)
            with page.expect_response(lambda r: r.url == grant_url and r.request.method == 'POST') as grant:
                button.click()
            assert grant.value.ok, grant.value.status
            details = grant.value.json()
            assert details.get('decoder') == 'ffmpeg', details
            return details

        def drawn_rise(identity, result):
            """Check the drawn waveform rises, and that a step file steps up at half the width."""
            columns = page.evaluate(DRAWN)
            assert sum(columns) > 0, 'The waveform canvas is visible but empty'
            assert not page.evaluate(NOTE_SHOWN), identity
            if identity == 'flac-large':
                return
            quarter = len(columns) // 4
            early, late = sum(columns[:quarter]) / quarter, sum(columns[-quarter:]) / quarter
            assert late > 2 * early > 0, (identity, early, late)
            result['rise'] = round(late / early, 1)
            if identity in ('mp3-vbr-step', 'mp3-tagged-step'):
                rise = rise_at(columns)
                assert abs(rise - 0.5) <= 0.03, (identity, rise)
                result['rise_at'] = round(rise, 3)

        for identity in sampled:
            phase = 'sample ' + identity + ' in the page with FFmpeg offered'
            started = time.monotonic()
            preview = play(identity)
            page.wait_for_function('!document.querySelector("#audition-waveform").hidden', timeout=20000)
            seconds = time.monotonic() - started
            # The page sampled the file with byte ranges and did not ask FFmpeg for its waveform.
            assert reads['decoded'] == 0, reads
            assert reads['whole'] == 0 and reads['refused'] == 0, reads
            assert 0 < reads['bytes'] <= SAMPLED_BYTES_LIMIT and reads['most_open'] <= 3, reads
            result = {'seconds': round(seconds, 1), 'requests': reads['requests'], 'bytes': reads['bytes']}
            drawn_rise(identity, result)
            results['ffmpeg offered ' + identity] = result
            dock.screenshot(path=str(output / f'audition-waveform-{identity}-ffmpeg-offered.png'))
            close_dock()

        # FFmpeg measures a file the page cannot: a FLAC file larger than 12 MiB. Then, when the page's byte
        # ranges fail, FFmpeg measures an MP3 too: up to 10 minutes in order, at 60 windows above.
        refuse_ranges = """(refuse) => {
          window.originalFetch = window.originalFetch || window.fetch;
          window.refusedRanges = 0;
          window.fetch = refuse ? (input, init) => {
            if (!init?.headers?.Range) return window.originalFetch(input, init);
            window.refusedRanges++;
            return Promise.resolve(new Response('', {status: 500}));
          } : window.originalFetch;
        }"""
        measured = [('flac-large', False), ('mp3-large', True), ('mp3-vbr-step', True)] if tools else []
        for identity, refused in measured:
            phase = 'draw the waveform of ' + identity + ' measured by FFmpeg'
            if refused:
                phase += ' after the page sampling failed'
            key = 'ffmpeg ' + identity + (' after page failure' if refused else '')
            if identity == 'flac-large' and not plays_flac:
                results[key] = 'skipped: this browser cannot play FLAC'
                continue
            page.evaluate(refuse_ranges, refused)
            started = time.monotonic()
            with page.expect_response(lambda r: bool(measured_url.fullmatch(r.url)), timeout=60000) as levels:
                preview = play(identity)
            assert levels.value.ok, levels.value.status
            peaks = levels.value.json()['peaks']
            # Up to 10 minutes, FFmpeg decodes the whole file in order (180 bars); a longer one is sampled
            # at 60 windows.
            if durations[identity] > ffmpeg_decoder.ORDERED_SECONDS:
                assert len(peaks) == ffmpeg_decoder.SAMPLES, (identity, len(peaks))
            else:
                assert len(peaks) == 180, (identity, len(peaks))
            page.wait_for_function('!document.querySelector("#audition-waveform").hidden', timeout=20000)
            seconds = time.monotonic() - started
            # The browser plays the original file; the page read no byte range of it for the waveform.
            assert page.evaluate('document.querySelector("#audition-audio").currentSrc').endswith(preview['id'])
            assert reads['requests'] == 0 and reads['decoded'] == 1, reads
            result = {'seconds': round(seconds, 1), 'peaks': len(peaks)}
            if refused:
                # The page tried its byte ranges first; FFmpeg was asked only once they failed.
                assert page.evaluate('window.refusedRanges') > 0
                result['refused_ranges'] = page.evaluate('window.refusedRanges')
            drawn_rise(identity, result)
            results[key] = result
            suffix = '-ffmpeg-fallback' if refused else '-ffmpeg'
            dock.screenshot(path=str(output / f'audition-waveform-{identity}{suffix}.png'))
            close_dock()
        page.evaluate(refuse_ranges, False)

        assert not errors, errors
        assert store.snapshot(sid) == original_snapshot
        assert all(Path(path).read_bytes() == before for path, before in original_audio.items())
        return results
    except Exception as error:
        page.screenshot(path=str(output / 'audition-waveform-failure.png'))
        diagnosis = None
        if preview:
            try:
                diagnosis = page.evaluate(
                    DIAGNOSE, {'path': '/api/playback/preview/' + preview['id'], 'size': preview.get('size')}
                )
            except Exception as problem:  # noqa: BLE001 - the diagnosis must not hide the failure
                diagnosis = 'diagnosis failed: ' + str(problem)
        raise AssertionError(
            f'Audition waveform phase {phase}; page decoding steps {diagnosis}; page errors {errors}'
        ) from error
    finally:
        try:
            if not page.is_closed():
                page.evaluate('(id) => Journeys.selectContext("snapshot:" + id, true)', original_sid)
        finally:
            context.close()

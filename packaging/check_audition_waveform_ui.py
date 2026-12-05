"""Draw the player waveform for an MP3, which the server does not measure and the page decodes itself.

A small MP3 is decoded whole. A large or long one is sampled with byte ranges, and the check counts
the bytes those ranges read.
"""

from copy import deepcopy
from pathlib import Path
import re
import shutil
import subprocess
import time

from ui_navigation import select_collection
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

# The line the cues sit on when there is no waveform. Shown for a moment, within one task, so nothing repaints.
BASELINE = """() => {
  const canvas = document.querySelector('#audition-waveform'), hidden = canvas.hidden;
  canvas.hidden = true;
  const line = getComputedStyle(document.querySelector('#audition-cues'), '::before');
  const result = {content: line.content, style: line.borderTopStyle, width: line.borderTopWidth,
                  colour: line.borderTopColor,
                  muted: getComputedStyle(document.querySelector('#audition-dock')).getPropertyValue('--muted').trim()};
  canvas.hidden = hidden;
  return result;
}"""

# Sampling reads at most 120 ranges of 24 KiB and a 10-byte tag header, three at a time.
SAMPLED_BYTES_LIMIT = 120 * 24 * 1024 + 10


def rgb(colour):
    """A CSS hex colour as the rgb() text that getComputedStyle reports."""
    value = colour.lstrip('#')
    if len(value) == 3:
        value = ''.join(digit * 2 for digit in value)
    return 'rgb({}, {}, {})'.format(*(int(value[at : at + 2], 16) for at in (0, 2, 4)))


def write_mp3(path, seconds, bitrate='128k'):
    """A stereo MP3 whose level rises over time, so the waveform has a shape."""
    ffmpeg = shutil.which('ffmpeg')
    if not ffmpeg:
        raise RuntimeError('FFmpeg is needed to make the synthetic MP3 for the waveform check')
    tone = f"aevalsrc='(0.1+0.8*t/{seconds})*sin(2*PI*330*t)|(0.1+0.8*t/{seconds})*sin(2*PI*331*t)':s=44100:d={seconds}"
    subprocess.run(
        [
            ffmpeg,
            '-nostdin',
            '-hide_banner',
            '-loglevel',
            'error',
            '-f',
            'lavfi',
            '-i',
            tone,
            '-c:a',
            'libmp3lame',
            '-b:a',
            bitrate,
            str(path),
        ],
        check=True,
    )


def check_audition_waveform_ui(browser, base, store, root, output, original_sid):
    from playwright.sync_api import expect

    folder = root / 'audition-waveform'
    folder.mkdir()
    # Typical DJ files: a 320 kbps track larger than 12 MB, and an 11-minute mix. The page's own decoder
    # used to skip both, so they showed no waveform, only the flat cue baseline.
    files = {
        'mp3': folder / 'Synthetic rising tone.mp3',
        'mp3-cues': folder / 'Synthetic rising tone with cues.mp3',
        'mp3-large': folder / 'Synthetic large mix.mp3',
        'mp3-long': folder / 'Synthetic long mix.mp3',
    }
    durations = {'mp3': 20, 'mp3-cues': 20, 'mp3-large': 330, 'mp3-long': 660}
    for identity, path in files.items():
        write_mp3(
            path,
            durations[identity],
            '320k' if identity == 'mp3-large' else '64k' if identity == 'mp3-long' else '128k',
        )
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
    for index in (1, 2, 3):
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
    # Requests the page makes with fetch for the waveform. The media element's own requests have
    # the resource type "media" and are not counted.
    reads = {'requests': 0, 'bytes': 0, 'whole': 0, 'refused': 0, 'open': 0, 'most_open': 0}

    def waveform_read(request):
        return request.resource_type == 'fetch' and stream_url.fullmatch(request.url) and request.method == 'GET'

    def read_started(request):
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
        page.wait_for_selector('#dj-tracks [data-insight-open="mp3"]')

        assert files['mp3-large'].stat().st_size > 12 * 1024 * 1024
        for identity, height in (('mp3', 23), ('mp3-cues', 40), ('mp3-large', 40), ('mp3-long', 40)):
            phase = 'draw the waveform of ' + identity
            button = page.locator('#dj-tracks [data-play-track="' + identity + '"]')
            button.scroll_into_view_if_needed()
            reads.update(requests=0, bytes=0, whole=0, refused=0, most_open=0)
            started = time.monotonic()
            with page.expect_response(lambda r: r.url == grant_url and r.request.method == 'POST') as grant:
                button.click()
            assert grant.value.ok, grant.value.status
            preview = grant.value.json()
            expect(dock).to_be_visible()
            page.wait_for_function('() => !document.querySelector("#audition-audio").paused')
            # The server measures only WAV and AIFF, so this waveform comes from the page's own decoder.
            if identity == 'mp3-cues':
                # Without a waveform the cues sit on a dashed, muted line, not a flat waveform.
                line = page.evaluate(BASELINE)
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
            dock.screenshot(path=str(output / f'audition-waveform-{identity}.png'))
            results[identity] = {'seconds': round(seconds, 1), 'rise': round(late / early, 1)}
            if identity in ('mp3-large', 'mp3-long'):
                # Sampled with byte ranges: never the whole file, within the stated byte limit.
                assert reads['whole'] == 0 and reads['refused'] == 0, reads
                assert 0 < reads['bytes'] <= SAMPLED_BYTES_LIMIT, reads
                assert reads['most_open'] <= 3, reads
                results[identity].update(bytes=reads['bytes'], requests=reads['requests'], most_open=reads['most_open'])
            dock.locator('#audition-toggle').click()
            page.wait_for_function('document.querySelector("#audition-audio").paused')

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

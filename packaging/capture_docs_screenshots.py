"""Take the user documentation screenshots from a synthetic library.

This is a manual documentation tool, not a CI check. It asserts nothing about the application and
no workflow runs it. Run it by hand when a documented view changes, then look at every image before
copying it into docs/screenshots/.

It writes a rekordbox XML of 401 invented tracks ("Synthetic Title N" by "Synthetic Artist N"),
with genres in several scripts, keys, tempos, play counts, cues and one likely duplicate pair, the
401st track being a second copy of Synthetic Title 7. The
recorded paths sit under D:/Music/Synthetic, as on a Windows computer, so collection cleanup is
read-only here. FFmpeg makes short audio files and an 11-minute variable-bitrate MP3 for a few of
those tracks: tones, a silent file and a WMA file. A local audio folder mapping lets Workbench play
them.

The application runs from this checkout with a new temporary data folder and home folder, on a
port the system chooses, and without FFmpeg, so the hint for files the browser cannot play is shown.
Chromium opens it at 1440 by 900 pixels, and the Japanese workflow map as an iPhone 13. The play
buttons are taken at 1600 pixels wide, where the whole results table fits in its card. The light
theme and each language are chosen with the page's own Theme and Language controls. Each view is
saved as a PNG file in --output; the temporary folder, with the XML, the audio and the data, is
removed at the end. If a step fails, the page at that moment is saved as capture-failure.png.

    python packaging/capture_docs_screenshots.py --output ci-output/docs-screenshots
    python packaging/capture_docs_screenshots.py --output ci-output/docs-screenshots --only tonality-tempo.png

Not taken until their open issues are fixed: the empty Duplicate review list and the raw import
error (#193), and Duplicate review at phone width (#195).
"""

import argparse
import json
import os
import random
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import quote
from xml.sax.saxutils import quoteattr

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from check_audition_ui import CLOSE_CUES, write_tone  # noqa: E402
from check_audition_waveform_ui import write_audio  # noqa: E402
from check_display_workflows_ui import fake_player_environment  # noqa: E402
from check_playback_hints_ui import ASF_HEADER  # noqa: E402
from ui_navigation import select_collection  # noqa: E402
from ui_policy import PolicyWatch  # noqa: E402

DESKTOP = {'width': 1440, 'height': 900}
# Wide enough for the DJ insights results table to fit in its card without its own scroll bar.
WIDE = {'width': 1600, 'height': 900}
RECORDED_ROOT = 'D:/Music/Synthetic'
TRACKS = 400

GENRES = [
    'House',
    'Techno',
    'Trance',
    'Drum & Bass',
    'Disco',
    'Ambient',
    'Hip-hop',
    'Breakbeat',
    'シティポップ',
    'طرب',
    'Λαϊκά',
    '',
]
TEMPO = {
    'House': 124,
    'Techno': 132,
    'Trance': 138,
    'Drum & Bass': 174,
    'Disco': 118,
    'Ambient': 90,
    'Hip-hop': 94,
    'Breakbeat': 130,
    'シティポップ': 108,
    'طرب': 100,
    'Λαϊκά': 112,
    '': 120,
}
KEYS = ['Am', 'Em', 'Bm', 'F#m', 'Dm', 'Gm', 'Cm', 'C', 'G', 'D', 'A', 'F', 'Bb', 'Eb', 'Fm', 'C#m']
COLOURS = ['0xFF007F', '0xFFA500', '0x00FF00', '0x0000FF', '0x660099', '']

# Tracks with audio files. The others are recorded only and are not found on this computer.
CUED = 2  # a 40-second WAV with a memory cue, a loop and hot cues A and B
CLOSE = 399  # a 10-minute WAV with close cue pairs A/B and C/D
VBR = 398  # an 11-minute variable-bitrate MP3, quiet for its first half
HINTS = (395, 396, 397)  # MP3, WMA and WAV: browser playback beside "open in the default player"
SHORT = (1, 3, 4, 5, 6, 8)  # 8-second tones; track 6 is silent
DUPLICATE = 7  # its second copy is track 401


def artist_for(number):
    # The tracks for the play button hints share an artist, so one search shows them together.
    return 'Synthetic Artist ' + str(49 if number in HINTS else (number - 1) % 48 + 1)


def file_name(number):
    if number == CUED or number == CLOSE or number in SHORT[::2] or number == HINTS[2]:
        return 'wav'
    if number == HINTS[1]:
        return 'wma'
    return 'mp3'


def mark(seconds, kind, letter=None, name='', colour=None, end=None):
    number = '-1' if kind == 'memory' else str(ord(letter) - ord('A'))
    attributes = {'Name': name, 'Type': '4' if end else '0', 'Start': f'{seconds:.3f}', 'Num': number}
    if end:
        attributes['End'] = f'{end:.3f}'
    if colour:
        attributes.update(zip(('Red', 'Green', 'Blue'), (str(int(colour[i : i + 2], 16)) for i in (1, 3, 5))))
    return '<POSITION_MARK ' + ' '.join(f'{key}={quoteattr(value)}' for key, value in attributes.items()) + '/>'


def library(rng):
    """The invented collection: one dictionary per track, in XML attribute terms."""
    tracks = []
    for number in range(1, TRACKS + 1):
        genre = GENRES[(number * 7) % len(GENRES)]
        bpm = max(70, min(180, rng.gauss(TEMPO[genre], 4)))
        duration = rng.randint(190, 460)
        title = f'Synthetic Title {number}'
        tracks.append(
            {
                'number': number,
                'Name': title,
                'Artist': artist_for(number),
                'Album': f'Synthetic Album {(number - 1) // 10 + 1}',
                'Genre': genre,
                'Tonality': '' if number % 23 == 0 else rng.choice(KEYS),
                'AverageBpm': f'{bpm:.2f}',
                'TotalTime': str(duration),
                'PlayCount': str(0 if number % 9 == 0 else int(rng.expovariate(1 / 9))),
                'Rating': str(51 * rng.choice((0, 0, 1, 2, 3, 3, 4, 4, 5))),
                'Year': str(rng.randint(1976, 2026)),
                'DateAdded': f'20{rng.randint(15, 26)}-{rng.randint(1, 12):02d}-{rng.randint(1, 28):02d}',
                'Colour': rng.choice(COLOURS),
                'path': f'{artist_for(number)}/{title}.{file_name(number)}',
                'marks': [],
            }
        )
    cued = tracks[CUED - 1]
    cued.update(TotalTime='40', Genre='House', AverageBpm='124.00', Tonality='Am')
    cued['marks'] = [
        mark(3, 'memory', name='Synthetic intro'),
        mark(8, 'memory', end=12, name='Synthetic loop'),
        mark(16, 'hot', 'A', 'Synthetic drop', '#28e214'),
        mark(28, 'hot', 'B', 'Synthetic break', '#e62828'),
    ]
    close = tracks[CLOSE - 1]
    close.update(TotalTime='600', Genre='Techno')
    close['marks'] = [
        mark(cue['seconds'], cue['kind'], cue.get('letter'), cue.get('name', ''), cue.get('color'))
        for cue in CLOSE_CUES
    ]
    tracks[VBR - 1].update(TotalTime='660', Genre='Ambient')
    for number in HINTS + SHORT:
        tracks[number - 1]['TotalTime'] = '8'
    for track in tracks:
        if not track['marks'] and track['number'] % 4 == 1:
            length = int(track['TotalTime'])
            track['marks'] = [mark(round(length * 0.1, 1), 'memory'), mark(round(length * 0.4, 1), 'hot', 'A')]
    copy = dict(tracks[DUPLICATE - 1], number=TRACKS + 1, marks=[])
    copy['path'] = f'Old downloads/{copy["Name"]}.mp3'
    copy['DateAdded'] = '2016-03-02'
    tracks.append(copy)
    return tracks


def write_xml(tracks, path):
    rows = []
    for track in tracks:
        attributes = {key: value for key, value in track.items() if key[0].isupper() and value != ''}
        extension = track['path'].rsplit('.', 1)[1]
        attributes.update(
            TrackID=str(track['number']),
            Kind={'wav': 'WAV File', 'wma': 'WMA File'}.get(extension, 'MP3 File'),
            Size=str(int(track['TotalTime']) * 40000),
            BitRate='320',
            SampleRate='44100',
            Location='file://localhost/' + quote(RECORDED_ROOT + '/' + track['path'], safe='/:'),
        )
        head = '<TRACK ' + ' '.join(f'{key}={quoteattr(value)}' for key, value in attributes.items())
        rows.append(head + ('>' + ''.join(track['marks']) + '</TRACK>' if track['marks'] else '/>'))
    lists = {
        'Warm-up': [t['number'] for t in tracks if float(t['AverageBpm']) < 118][:40],
        'Peak time': [t['number'] for t in tracks if 128 <= float(t['AverageBpm']) <= 140][:60],
        'Favourites': [t['number'] for t in tracks if t['Rating'] in ('204', '255')][:50],
    }
    playlists = ''.join(
        f'<NODE Name={quoteattr(name)} Type="1" KeyType="0" Entries="{len(keys)}">'
        + ''.join(f'<TRACK Key="{key}"/>' for key in keys)
        + '</NODE>'
        for name, keys in lists.items()
    )
    path.write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n<DJ_PLAYLISTS Version="1.0.0">'
        '<PRODUCT Name="rekordbox" Version="6.8.5" Company="AlphaTheta"/>'
        f'<COLLECTION Entries="{len(tracks)}">' + ''.join(rows) + '</COLLECTION>'
        f'<PLAYLISTS><NODE Type="0" Name="ROOT" Count="{len(lists)}">{playlists}</NODE></PLAYLISTS>'
        '</DJ_PLAYLISTS>\n',
        encoding='utf-8',
    )


def write_library_audio(tracks, folder):
    """Audio for the few tracks the screenshots play, at the place the mapping gives their recorded path."""
    by_number = {track['number']: track for track in tracks}

    def place(number):
        path = folder / by_number[number]['path']
        path.parent.mkdir(parents=True, exist_ok=True)
        return path

    write_tone(place(CUED), 40, 220)
    write_tone(place(CLOSE), 600, 440, sample_rate=8000)
    for index, number in enumerate(SHORT + (HINTS[2],)):
        if file_name(number) == 'wav':
            write_tone(place(number), 8, 0 if number == 6 else 220 + 55 * index, sample_rate=8000)
    place(HINTS[1]).write_bytes(ASF_HEADER + bytes(64))
    jobs = [(place(VBR), 'step', 660)]
    jobs += [(place(number), '128k', 8) for number in (HINTS[0], *SHORT[1::2])]
    write_audio(jobs)


def start_app(root, audio):
    data = root / 'data'
    data.mkdir()
    home = root / 'home'
    home.mkdir()
    player, _ = fake_player_environment(root)
    environment = {
        **os.environ,
        **player,
        'HOME': str(home),
        'APPDATA': str(home),
        'LIBRARY_WORKBENCH_DATA_DIR': str(data),
        'LIBRARY_WORKBENCH_NO_BROWSER': '1',
        'LIBRARY_WORKBENCH_DISABLE_MUSICBRAINZ': '1',
        'LIBRARY_WORKBENCH_AUDIO_ROOTS': json.dumps([str(audio)]),
        # No FFmpeg, so a WMA file shows the hint to open it in the default media player.
        'WORKBENCH_FFMPEG': str(root / 'no-ffmpeg'),
    }
    log = (root / 'application.log').open('w', encoding='utf-8')
    process = subprocess.Popen(
        [sys.executable, str(ROOT / 'desktop_launcher.py'), '--port', '0', '--no-browser'],
        cwd=ROOT,
        env=environment,
        stdout=log,
        stderr=subprocess.STDOUT,
    )
    deadline = time.monotonic() + 60
    while not (data / 'instance.json').exists():
        if process.poll() is not None or time.monotonic() > deadline:
            process.terminate()
            log.close()
            raise RuntimeError('Workbench did not start:\n' + (root / 'application.log').read_text(encoding='utf-8'))
        time.sleep(0.2)
    return process, log, json.loads((data / 'instance.json').read_text())['url']


def stop_app(process, log):
    process.terminate()
    try:
        process.wait(timeout=15)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)
    log.close()


def settle(page):
    """Wait for language changes, loading tables and messages to finish."""
    page.wait_for_function('document.documentElement.dataset.languageBusy!=="true"')
    page.wait_for_function('!document.querySelector(".insight-loading")')
    page.locator('#toast').wait_for(state='hidden', timeout=15000)
    page.wait_for_timeout(300)


def choose(page, selector, value):
    page.select_option(selector, value)
    settle(page)


def navigate(page, view):
    page.locator(f'.nav[data-view="{view}"]').click()
    page.wait_for_selector(f'#view-{view}:not([hidden])')
    page.evaluate('window.scrollTo(0,0)')


# The comparison panel scrolls on its own, and two records are taller than it. This is the rule the
# application uses for printing: the panel grows to its content, so both records can be taken at once.
UNCAP_REVIEW = (
    '.review-workspace,.review-workspace>.review-candidates,.review-inspector-body'
    '{height:auto!important;overflow:visible!important}'
)


class Camera:
    def __init__(self, output):
        self.output = output
        self.taken = []

    def page(self, page, name, **options):
        page.screenshot(path=str(self.output / name), animations='disabled', caret='hide', **options)
        self.taken.append(name)

    def element(self, locator, name):
        locator.screenshot(path=str(self.output / name), animations='disabled', caret='hide')
        self.taken.append(name)

    def region(self, page, name, top, bottom):
        """A clip from the top of one element to the bottom of another, across the main column.

        The clip is in page coordinates, so it may be taller than the window.
        """
        across = page.locator('main').bounding_box()
        first, last = top.bounding_box(), bottom.bounding_box()
        scroll = page.evaluate('scrollY')
        y = first['y'] + scroll - 12
        clip = {
            'x': across['x'],
            'y': y,
            'width': across['width'],
            'height': last['y'] + scroll + last['height'] + 12 - y,
        }
        self.page(page, name, clip=clip, full_page=True)

    def around(self, page, locator, name, margin=12):
        """A clip of one element with a margin of the surrounding background on every side.

        The top margin stops short of the element just above, so no edge of it shows.
        """
        box = locator.bounding_box()
        scroll = page.evaluate('[scrollX, scrollY]')
        gap = locator.evaluate(
            'node => node.previousElementSibling ? node.getBoundingClientRect().top - '
            'node.previousElementSibling.getBoundingClientRect().bottom - 2 : Infinity'
        )
        above = max(0, min(margin, gap))
        clip = {
            'x': box['x'] + scroll[0] - margin,
            'y': box['y'] + scroll[1] - above,
            'width': box['width'] + 2 * margin,
            'height': box['height'] + above + margin,
        }
        self.page(page, name, clip=clip, full_page=True)


def open_insights(page, sid, search='', perspective='all'):
    navigate(page, 'insights')
    page.wait_for_selector(f'#dj-snapshot option[value="{sid}"]', state='attached')
    select_collection(page, '#dj-snapshot', sid)
    page.select_option('#dj-perspective', perspective)
    page.fill('#dj-search', search)
    page.locator('#dj-filter-form button[type="submit"]').click()
    page.wait_for_selector('#dj-tracks [data-insight-open]')
    settle(page)


def capture(browser, phone_device, base, xml, audio, camera, only):
    def wanted(name):
        return not only or name in only

    context = browser.new_context(locale='en-US', viewport=DESKTOP, device_scale_factor=1)
    page = context.new_page()
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    try:
        desktop(page, base, xml, audio, camera, wanted)
        if wanted('workflow-map-japanese-phone.png'):
            phone(browser, phone_device, base, camera)
    except Exception:
        page.screenshot(path=str(camera.output / 'capture-failure.png'))
        raise
    finally:
        if errors:
            print('Page errors:', *errors, sep='\n', file=sys.stderr)
        context.close()


def desktop(page, base, xml, audio, camera, wanted):
    page.goto(base, wait_until='networkidle')
    page.wait_for_selector('#view-start:not([hidden])')
    choose(page, '#language', 'en')
    choose(page, '#theme', 'light')
    if wanted('first-run-workflow-map.png'):
        camera.page(page, 'first-run-workflow-map.png')

    # Load the XML as a person does: Share & offline summary, "Start with XML only".
    navigate(page, 'quick')
    page.locator('#quick-xml-input').set_input_files(
        {'name': 'synthetic.xml', 'mimeType': 'application/xml', 'buffer': xml.read_bytes()}
    )
    page.locator('#quick-xml-form button[type="submit"]').click()
    page.wait_for_selector('#preparation-dialog[open]', timeout=120000)
    page.locator('#preparation-form button[type="submit"]').click()
    page.wait_for_function('Journeys.context()?.snapshot', timeout=120000)
    sid = page.evaluate('Journeys.context().snapshot')
    # Map the recorded folder to the generated audio, as the File health "Audio folders" panel does.
    mapped = page.evaluate(
        """async ({source, local, recorded}) => {
          const now = await api('/api/audio-paths?' + new URLSearchParams({source}), {feedback: false});
          return api('/api/audio-paths', {method: 'POST', feedback: false, body: JSON.stringify({
            source, revision: now.revision, mappings: [{recorded_root: recorded, local_root: local}]})});
        }""",
        {'source': 'snapshot:' + sid, 'local': str(audio), 'recorded': RECORDED_ROOT},
    )
    assert mapped['mappings'], mapped
    page.reload(wait_until='networkidle')
    settle(page)

    if wanted('start-view-loaded.png'):
        navigate(page, 'start')
        settle(page)
        # Open the collection context, which names the loaded XML.
        page.locator('#collection-context-toggle > summary').click()
        settle(page)
        camera.page(page, 'start-view-loaded.png')
        page.locator('#collection-context-toggle > summary').click()

    if wanted('offline-summary-steps.png'):
        navigate(page, 'quick')
        settle(page)
        camera.region(
            page,
            'offline-summary-steps.png',
            page.locator('#page-title'),
            page.locator('#view-quick .xml-summary-entry'),
        )

    if wanted('dj-insights-overview.png'):
        open_insights(page, sid, perspective='most')
        rows = page.locator('#dj-tracks tbody tr')
        camera.region(page, 'dj-insights-overview.png', page.locator('#page-title'), rows.nth(min(1, rows.count() - 1)))

    if wanted('collection-statistics-counters.png'):
        navigate(page, 'statistics')
        page.wait_for_selector('#genre-histogram .hist-row')
        settle(page)
        camera.region(
            page, 'collection-statistics-counters.png', page.locator('#page-title'), page.locator('#stats-cards')
        )

    if wanted('tonality-tempo.png'):
        navigate(page, 'tonality')
        page.wait_for_function('(id)=>insightState.tonal.result?.snapshot.id===id', arg=sid)
        settle(page)
        camera.region(page, 'tonality-tempo.png', page.locator('#tonal-summary'), page.locator('#tonal-histogram'))

    if wanted('library-bubbles-genres.png'):
        navigate(page, 'bubbles')
        page.select_option('#bubble-dimension', 'genre')
        page.wait_for_selector('#library-bubbles[data-state="ready"] circle')
        settle(page)
        controls = page.locator('#bubble-dimension').locator('xpath=ancestor::label[1]')
        camera.region(page, 'library-bubbles-genres.png', controls, page.locator('#library-bubbles'))

    if wanted('duplicate-pair-comparison.png'):
        navigate(page, 'review')
        form = page.locator('#view-review .native-review-workspace form').first
        form.locator('select[name="mode"]').select_option('metadata')
        form.locator('[type="submit"]').first.click()
        page.wait_for_selector('#view-review [data-native-group]')
        settle(page)
        page.locator('#view-review [data-native-group]').first.click()
        page.wait_for_function(
            "document.querySelector('#native-review-detail')?.textContent.includes('Synthetic Title')"
        )
        settle(page)
        style = page.add_style_tag(content=UNCAP_REVIEW)
        settle(page)
        records = page.locator('#native-review-detail .native-compare-records')
        records.wait_for()
        assert records.locator('.native-compare-record').count() == 2
        assert records.locator('.native-keeper-badge').count() == 1
        # Both records in full, the second with the "Suggested keeper" badge.
        camera.around(page, records, 'duplicate-pair-comparison.png')
        style.evaluate('node => node.remove()')
        page.evaluate('window.scrollTo(0,0)')

    if wanted('collection-cleanup-read-only.png'):
        navigate(page, 'collection-cleanup')
        select_collection(page, '#cc-source', 'snapshot:' + sid)
        page.locator('#cc-scan').click()
        page.wait_for_selector('#cc-rows tbody tr')
        settle(page)
        page.evaluate('window.scrollTo(0,0)')
        camera.region(page, 'collection-cleanup-read-only.png', page.locator('#page-title'), page.locator('#cc-drives'))

    if wanted('file-health-before-scan.png'):
        navigate(page, 'file-health')
        select_collection(page, '#file-health-source', 'snapshot:' + sid)
        settle(page)
        camera.page(page, 'file-health-before-scan.png')

    if wanted('track-details-panel.png'):
        open_insights(page, sid, 'Synthetic Title 2')
        page.locator(f'#dj-tracks [data-insight-open="{CUED}"]').first.click()
        page.wait_for_selector('#track-detail-dialog[open]')
        settle(page)
        camera.element(page.locator('#track-detail-dialog'), 'track-details-panel.png')
        page.locator('#track-detail-dialog .close-dialog').click()

    audition(page, sid, camera, wanted)

    if wanted('dj-insights-arabic-rtl.png'):
        choose(page, '#language', 'ar')
        open_insights(page, sid)
        page.locator('#dj-result-title').evaluate("node => node.closest('article, section').scrollIntoView()")
        settle(page)
        camera.page(page, 'dj-insights-arabic-rtl.png')
        choose(page, '#language', 'en')


def play(page, number):
    """Start a track from the DJ insights table and wait until it plays."""
    button = page.locator(f'#dj-tracks [data-play-track="{number}"]')
    page.wait_for_function(
        """id => {
          const node=document.querySelector('#dj-tracks:not(.insight-loading) [data-play-track="'+id+'"]');
          return node && node.dataset.playState==='playable' && !node.disabled;
        }""",
        arg=str(number),
        timeout=20000,
    )
    button.click()
    page.wait_for_function(
        """() => {const audio=document.querySelector('#audition-audio');
          return audio.readyState>=2 && !audio.paused && audio.currentTime>0;}"""
    )


def pause_at(page, seconds):
    page.evaluate(
        """async value => {
          const audio=document.querySelector('#audition-audio');
          audio.pause();
          const seeked=new Promise(resolve=>audio.addEventListener('seeked',resolve,{once:true}));
          audio.currentTime=value;
          await seeked;
          await new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)));
        }""",
        seconds,
    )


def waveform_drawn(page, timeout=60000):
    page.wait_for_function(
        """() => {const canvas=document.querySelector('#audition-waveform');
          return canvas && !canvas.hidden && canvas.width>0;}""",
        timeout=timeout,
    )


def audition(page, sid, camera, wanted):
    dock = page.locator('#audition-dock')
    if wanted('audition-player-bar.png'):
        open_insights(page, sid, 'Synthetic Title 2')
        play(page, CUED)
        waveform_drawn(page)
        pause_at(page, 21)
        # Show the playing track's row just above the player.
        row = page.locator(f'#dj-tracks [data-play-track="{CUED}"]').locator('xpath=ancestor::tr[1]')
        page.evaluate(
            'shift => window.scrollBy(0, shift)',
            row.bounding_box()['y'] + row.bounding_box()['height'] - dock.bounding_box()['y'] + 8,
        )
        settle(page)
        main = page.locator('main').bounding_box()
        height = DESKTOP['height'] - 320
        camera.page(
            page, 'audition-player-bar.png', clip={'x': main['x'], 'y': height, 'width': main['width'], 'height': 320}
        )
        page.locator('#audition-close').click()

    if wanted('close-cue-flags.png') or wanted('close-cue-flags-dark.png'):
        open_insights(page, sid, f'Synthetic Title {CLOSE}')
        play(page, CLOSE)
        waveform_drawn(page)
        pause_at(page, 300)
        settle(page)
        camera.element(dock, 'close-cue-flags.png')
        choose(page, '#theme', 'dark')
        camera.element(dock, 'close-cue-flags-dark.png')
        choose(page, '#theme', 'light')
        page.locator('#audition-close').click()

    if wanted('play-button-hints.png'):
        page.set_viewport_size(WIDE)
        open_insights(page, sid, 'Synthetic Artist 49')
        for number in HINTS:
            page.wait_for_function(
                """id => document.querySelector('#dj-tracks [data-play-track="'+id+'"]')?.dataset.playState==='playable'""",
                arg=str(number),
                timeout=20000,
            )
        settle(page)
        table = page.locator('#dj-tracks')
        assert table.evaluate('node => node.scrollWidth <= node.clientWidth'), 'the results table scrolls sideways'
        # The whole card width, from the card's top edge to the last of the three rows.
        card = page.locator('#dj-result-title').locator('xpath=ancestor::article[1]')
        box = card.bounding_box()
        last = page.locator('#dj-tracks tbody tr').last.bounding_box()
        scroll = page.evaluate('scrollY')
        camera.page(
            page,
            'play-button-hints.png',
            clip={
                'x': box['x'] - 12,
                'y': box['y'] + scroll - 12,
                'width': box['width'] + 24,
                'height': last['y'] + last['height'] - box['y'] + 24,
            },
            full_page=True,
        )
        page.set_viewport_size(DESKTOP)

    if wanted('vbr-mp3-waveform.png'):
        open_insights(page, sid, f'Synthetic Title {VBR}')
        play(page, VBR)
        waveform_drawn(page)
        pause_at(page, 5)
        camera.element(dock, 'vbr-mp3-waveform.png')
        page.locator('#audition-close').click()


def phone(browser, device, base, camera):
    """The workflow map in Japanese on a phone, chosen with the page's own controls."""
    context = browser.new_context(**device, locale='ja-JP')
    page = context.new_page()
    try:
        page.goto(base, wait_until='networkidle')
        page.wait_for_selector('#view-start:not([hidden])')
        choose(page, '#language', 'ja')
        choose(page, '#theme', 'light')
        page.locator('#page-title').evaluate("node => node.scrollIntoView({block: 'start'})")
        settle(page)
        # The title, the introduction and the first step: a whole phone screen at three device pixels
        # per CSS pixel makes a file of more than 400 KB.
        first = page.locator('.workflow-column').first.locator('button').first.bounding_box()
        camera.page(
            page,
            'workflow-map-japanese-phone.png',
            clip={'x': 0, 'y': 0, 'width': page.viewport_size['width'], 'height': first['y'] - 8},
        )
    finally:
        context.close()


def main():
    from playwright.sync_api import sync_playwright

    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--output', type=Path, required=True, help='folder for the PNG files')
    parser.add_argument('--only', nargs='*', default=[], help='take only these file names')
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    camera = Camera(args.output)
    with tempfile.TemporaryDirectory(prefix='workbench-docs-') as temporary:
        root = Path(temporary)
        tracks = library(random.Random(203))
        xml = root / 'synthetic.xml'
        write_xml(tracks, xml)
        audio = root / 'audio'
        write_library_audio(tracks, audio)
        process, log, base = start_app(root, audio)
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch()
                # The app's pages refuse eval, which Playwright's own wait_for_function needs.
                policy = PolicyWatch(browser)
                try:
                    capture(browser, playwright.devices['iPhone 13'], base, xml, audio, camera, set(args.only))
                    policy.check()
                finally:
                    browser.close()
        except Exception:
            print((root / 'application.log').read_text(encoding='utf-8')[-4000:], file=sys.stderr)
            raise
        finally:
            stop_app(process, log)
    for name in camera.taken:
        print(name, (args.output / name).stat().st_size)


if __name__ == '__main__':
    main()

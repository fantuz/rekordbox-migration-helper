"""Exercise the persistent audition dock with synthetic PCM through the real media routes."""

from array import array
from copy import deepcopy
from math import pi, sin
import re
from sys import byteorder
import wave

from ui_navigation import select_collection
from metadata_export import track


def write_tone(path, duration, frequency):
    sample_rate = 16000
    period = [sin(2 * pi * frequency * index / sample_rate) for index in range(sample_rate)]
    quiet = array('h', (int(1500 * sample) for sample in period))
    loud = array('h', (int(12500 * sample) for sample in period))
    if byteorder != 'little':
        quiet.byteswap()
        loud.byteswap()
    with wave.open(str(path), 'wb') as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(sample_rate)
        audio.writeframes(quiet.tobytes() * (duration // 2) + loud.tobytes() * (duration - duration // 2))


def check_audition_ui(browser, base, store, root, output, original_sid):
    from playwright.sync_api import expect

    folder = root / 'audition-synthetic'
    folder.mkdir()
    first = folder / 'Synthetic quiet & loud 日本語.wav'
    second = folder / 'Synthetic second note.wav'
    write_tone(first, 12, 220)
    write_tone(second, 9, 330)
    original_audio = {path: path.read_bytes() for path in (first, second)}
    titles = {'first': 'Synthetic quiet & loud 日本語', 'second': 'Synthetic second note'}
    artist = 'Invented audition artist'
    tracks = [
        track({'id': identity, 'title': titles[identity], 'artist': artist, 'current_path': str(path),
               'genre': 'Synthetic', 'duration': duration, 'bpm': 120, 'play_count': 1})
        for identity, path, duration in (('first', first, 12), ('second', second, 9))
    ]
    tracks[0]['cues'] = [{'kind': 0, 'in_ms': 3000, 'label': 'Private marker label'},
                          {'kind': 1, 'in_ms': 9000, 'label': 'Private hot-cue label'}]
    snapshot = {'schema': 1, 'scope_key': 'synthetic:audition', 'source_kind': 'Synthetic audition',
                'tracks': tracks, 'playlists': [], 'capabilities': {}}
    sid = store.save_snapshot(snapshot, 'Audition synthetic collection')['id']
    original_snapshot = deepcopy(store.snapshot(sid))

    context = browser.new_context(locale='en-US', viewport={'width': 1440, 'height': 1050})
    context.add_init_script("""localStorage.setItem('library-workbench.language.v1','en');
        window.auditionMediaErrors=[];
        document.addEventListener('error', event=>{
          const player=event.target;
          if(player.id==='audition-audio')window.auditionMediaErrors.push({
            time:player.currentTime, error:player.error ? [player.error.code,player.error.message] : null
          });
        },true);
    """)
    page = context.new_page()
    dock = page.locator('#audition-dock')
    audio = page.locator('#audition-audio')
    toggle = dock.locator('#audition-toggle')
    errors, requests, launches, media_responses = [], [], [], []
    phase = 'load collection'
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.on('request', lambda request: requests.append(request.url))
    grant_url = base + '/api/playback/preview'
    stream_pattern = re.compile(re.escape(grant_url) + r'/[a-f0-9]{48}$')
    status = dock.locator('#audition-status')

    def record_media(response):
        if response.url.startswith(grant_url):
            media_responses.append((response.request.method, response.status,
                                    response.request.headers.get('range'), response.headers.get('content-range')))

    page.on('response', record_media)

    def play_button(identity):
        button = page.locator('#dj-tracks [data-play-track="' + identity + '"]')
        # Navigation can replace the first row while playback availability
        # is still being checked. Bring whichever row is current into view
        # until its visible-track probe has finished.
        page.wait_for_function("""id => {
            const table=document.querySelector('#dj-tracks:not(.insight-loading)');
            const node=table && Array.from(table.querySelectorAll('[data-play-track]'))
                .find(row => row.dataset.playTrack===id);
            if(!node || !node.getClientRects().length)return false;
            const bounds=node.getBoundingClientRect();
            if(node.disabled || bounds.top<0 || bounds.bottom>innerHeight-100)
                node.scrollIntoView({block:'center'});
            return !node.disabled;
        }""",arg=identity,timeout=12000)
        expect(button).to_be_enabled()
        expect(button).to_have_attribute('aria-label', 'Audition track')
        return button

    def open_audition(identity):
        button = play_button(identity)
        button.focus()
        with page.expect_response(lambda response: response.url == grant_url and response.request.method == 'POST') as grant:
            button.click()
        response = grant.value
        assert response.ok, response.status
        assert response.request.post_data_json == {'snapshot': sid, 'track_id': identity}
        preview = response.json()
        assert preview['title'] == titles[identity] and preview['artist'] == artist
        assert preview['cues'] == ([{'seconds': 3, 'kind': 'memory'}, {'seconds': 9, 'kind': 'hot'}]
                                   if identity == 'first' else [])
        expect(dock).to_be_visible()
        expect(dock.locator('#audition-title')).to_have_text(titles[identity])
        expect(dock.locator('#audition-artist')).to_have_text(artist)
        expect(page.locator('#track-detail-dialog')).to_be_hidden()
        expect(button).to_be_focused()
        return grant_url + '/' + preview['id']

    def wait_audition(stream):
        page.wait_for_function("""src => {
            const player=document.querySelector('#audition-audio');
            return player.currentSrc===src && player.readyState>=2 && !player.paused && player.currentTime>0;
        }""", arg=stream)

    def start_audition(identity):
        stream = open_audition(identity)
        wait_audition(stream)
        return stream

    def set_fraction(locator, fraction):
        locator.evaluate("""(slider, fraction) => {
          const lowest=Number(slider.min),highest=Number(slider.max);
          slider.value=String(lowest+(highest-lowest)*fraction);
          slider.dispatchEvent(new Event('input',{bubbles:true}));
          slider.dispatchEvent(new Event('change',{bubbles:true}));
        }""", fraction)

    def external(route):
        launches.append(route.request.post_data_json)
        route.fulfill(json={'opened': True})

    page.route('**/api/playback/open', external)
    try:
        page.goto(base, wait_until='networkidle')
        page.evaluate('() => Journeys.load()')
        page.evaluate('(id) => Journeys.selectContext("snapshot:" + id, true)', sid)
        page.locator('.nav[data-view="insights"]').click()
        page.wait_for_selector('#dj-snapshot option[value="' + sid + '"]', state='attached')
        select_collection(page, '#dj-snapshot', sid)
        page.select_option('#dj-perspective', 'all')
        page.locator('#dj-filter-form button[type="submit"]').click()
        page.wait_for_selector('#dj-tracks [data-insight-open="first"]')
        expect(dock).to_be_hidden()

        phase = 'start and pause first track'
        first_reads = []

        def hold_first_audio(route):
            if route.request.method == 'GET' and not first_reads:
                first_reads.append(route)
            else:
                route.continue_()

        page.route(stream_pattern, hold_first_audio)
        with page.expect_response(lambda response: response.url.startswith(grant_url + '/') and
                                  response.url.endswith('/waveform')) as waveform:
            with page.expect_request(lambda request: stream_pattern.fullmatch(request.url) and
                                     request.method == 'GET'):
                first_stream = open_audition('first')
            expect(status).to_have_text('Loading audio…')
            expect(dock.locator('#audition-seek')).to_be_disabled()
            dock_height = dock.bounding_box()['height']
            assert first_reads and first_stream + '/waveform' not in requests
            first_reads[0].continue_()
            page.unroute(stream_pattern)
            wait_audition(first_stream)
        expect(status).to_have_text('')
        expect(toggle).to_have_accessible_name('Pause')
        expect(toggle).to_be_enabled()
        expect(toggle).to_have_attribute('data-transport', 'pause')
        expect(toggle.locator('[data-icon="pause"]')).to_be_visible()
        markers = dock.locator('#audition-cues span')
        expect(markers).to_have_count(2)
        positions = markers.evaluate_all("(nodes) => nodes.map(node => parseFloat(node.style.getPropertyValue('--cue-position')))")
        assert all(abs(observed - intended) < 0.5 for observed, intended in zip(positions, (25, 75)))
        expect(dock.locator('#audition-cue-summary')).to_have_text('Cue points at 0:03, 0:09')
        toggle.click()
        page.wait_for_function('document.querySelector("#audition-audio").paused')
        expect(toggle).to_have_accessible_name('Play')
        expect(toggle).to_have_attribute('data-transport', 'play')
        expect(toggle.locator('[data-icon="play"]')).to_be_visible()

        phase = 'read range and waveform'
        wav = original_audio[first]
        part = context.request.get(first_stream, headers={'Range': 'bytes=44-95'})
        assert part.status == 206
        assert part.headers['content-range'] == f'bytes 44-95/{len(wav)}'
        assert part.body() == wav[44:96]
        peaks_response = waveform.value
        assert peaks_response.url == first_stream + '/waveform' and peaks_response.ok
        peaks = peaks_response.json()['peaks']
        assert len(peaks) >= 8 and all(0 <= level <= 1 for level in peaks)
        assert max(peaks[-len(peaks) // 4:]) > 2 * max(peaks[:len(peaks) // 4]) > 0
        expect(dock.locator('#audition-waveform')).to_be_visible()
        assert abs(dock.bounding_box()['height'] - dock_height) <= 1

        phase = 'verify bottom alignment and narrow layout'
        for width in (1440, 390):
            page.set_viewport_size({'width': width, 'height': 900})
            page.wait_for_function("""() => {
              const dock=document.querySelector('#audition-dock');
              const bounds=dock.getBoundingClientRect();
              return Math.abs(bounds.bottom-innerHeight)<1 && bounds.left>=0 &&
                bounds.right<=innerWidth+.5 && dock.scrollWidth<=dock.clientWidth+1;
            }""")
            if width==390:
                page.screenshot(path=str(output / 'audition-dock-narrow.png'))
        page.set_viewport_size({'width': 1440, 'height': 1050})

        phase = 'seek while paused and resume'
        set_fraction(dock.locator('#audition-seek'), .50)
        page.wait_for_function("""() => {const player=document.querySelector('#audition-audio');
            return player.paused && !player.seeking && Math.abs(player.currentTime-player.duration/2)<.4;}""")
        set_fraction(dock.locator('#audition-volume'), .35)
        page.wait_for_function('Math.abs(document.querySelector("#audition-audio").volume-0.35)<0.05')
        toggle.click()
        page.wait_for_function('!document.querySelector("#audition-audio").paused')
        expect(toggle).to_have_accessible_name('Pause')

        phase = 'navigate while playing and pause'
        start_view = page.locator('.nav[data-view="start"]')
        start_view.click()
        expect(page.locator('#view-start')).to_be_visible()
        expect(dock).to_be_visible()
        assert audio.evaluate('(player,source) => player.currentSrc===source && !player.paused', first_stream)
        start_view.focus()
        expect(start_view).to_be_focused()
        # Pause while outside the track view and verify the next view change
        # does not displace focus or replace the playback source.
        toggle.click()
        page.wait_for_function('document.querySelector("#audition-audio").paused')
        insights = page.locator('.nav[data-view="insights"]')
        with page.expect_response(lambda response: response.url.startswith(base + '/api/insights/tracks?')):
            insights.click()
        expect(page.locator('#view-insights')).to_be_visible()
        page.locator('#dj-tracks:not(.insight-loading)').wait_for(state='visible')
        expect(dock).to_be_visible()
        assert audio.evaluate('(player,source) => player.currentSrc===source && player.paused', first_stream)

        phase = 'replace the track and wait for natural end'
        with page.expect_response(lambda response: response.url == first_stream + '/close') as first_close:
            second_stream = start_audition('second')
        assert first_close.value.status == 204
        assert context.request.get(first_stream, headers={'Range': 'bytes=0-1'}).status == 404
        assert second_stream != first_stream and dock.locator('audio').count() == 1
        expect(markers).to_have_count(0)
        # Keep focus on the page while waiting for a real media ended event.
        play_button('second').focus()
        audio.evaluate("""player => {
          window.fixtureAuditionEnded=false;
          player.addEventListener('ended', () => {window.fixtureAuditionEnded=true;}, {once:true});
        }""")
        with page.expect_response(lambda response: response.url == second_stream + '/close') as ended_close:
            audio.evaluate('player => {player.currentTime=player.duration-.25;}')
            page.wait_for_function('window.fixtureAuditionEnded===true')
        expect(dock).to_be_hidden()
        assert ended_close.value.status == 204
        expect(play_button('second')).to_be_focused()
        assert audio.get_attribute('src') in (None, '') and audio.evaluate('player => player.paused')

        phase = 'close the dock'
        reopened = start_audition('first')
        close = dock.locator('#audition-close')
        close.focus()
        with page.expect_response(lambda response: response.url == reopened + '/close') as closed:
            close.click()
        expect(dock).to_be_hidden()
        assert closed.value.status == 204
        expect(play_button('first')).to_be_focused()
        assert not launches

        phase = 'diagnose a refused media stream and retry explicitly'
        refused_reads = []

        def refuse_media(route):
            refused_reads.append(route.request.method)
            route.fulfill(status=404, body='')

        page.route(stream_pattern, refuse_media)
        refused = open_audition('first')
        expect(status).to_have_text('This preview expired or the audio file changed. Retry the preview.')
        expect(toggle).to_have_accessible_name('Retry audio preview')
        expect(toggle).to_be_enabled()
        assert refused_reads.count('HEAD') == 1 and 'GET' in refused_reads
        assert not launches
        page.unroute(stream_pattern)
        with page.expect_response(lambda response: response.url == grant_url and
                                  response.request.method == 'POST') as retry:
            toggle.click()
        assert retry.value.ok
        retried = grant_url + '/' + retry.value.json()['id']
        assert retried != refused
        wait_audition(retried)
        expect(status).to_have_text('')
        close.click()
        expect(dock).to_be_hidden()

        # A refused preview remains usable through the explicit external
        # action, with no automatic operating-system launch.
        phase = 'verify external fallback'
        held = []
        page.route('**/api/playback/preview', lambda route: held.append(route))
        with page.expect_request(lambda request: request.url == grant_url and request.method == 'POST'):
            play_button('first').click()
        expect(status).to_have_text('Loading audio…')
        assert not launches and len(held) == 1
        held[0].fulfill(status=400, json={'error': 'This track is no longer available for local preview'})
        page.unroute('**/api/playback/preview')
        expect(status).to_have_text('This track is no longer available for local preview')
        fallback = dock.locator('#audition-external')
        expect(fallback).to_have_accessible_name('Open in default media player')
        expect(fallback).to_be_enabled()
        assert not launches
        fallback.click()
        page.wait_for_function('document.querySelector("#toast").textContent.includes("default media player")')
        assert launches == [{'snapshot': sid, 'track_id': 'first'}]

        assert all(url.startswith(base) or url.startswith('blob:') for url in requests)
        assert not errors, errors
        assert store.snapshot(sid) == original_snapshot and store.overrides(snapshot['scope_key']) == {}
        assert all(path.read_bytes() == before for path, before in original_audio.items())
        return {'real_wav': True, 'byte_range': True, 'measured_waveform': True, 'navigation_and_focus': True,
                'pause_seek_volume': True, 'single_preview': True, 'ended_and_close': True,
                'explicit_external_fallback': True, 'responsive_bottom_dock': True,
                'loading_before_waveform': True, 'stable_dock_height': True, 'cue_markers': True,
                'transport_icons': True, 'explicit_stream_retry': True, 'targeted_grant_error': True}
    except Exception as error:
        page.screenshot(path=str(output / 'audition-dock-failure.png'))
        state = audio.evaluate("""player => ({
            paused: player.paused, time: player.currentTime, duration: player.duration,
            ready: player.readyState, mediaError: player.error ? [player.error.code, player.error.message] : null,
            status: document.querySelector('#audition-status').textContent,
            observedMediaErrors: window.auditionMediaErrors
        })""")
        raise AssertionError(f'Audition phase {phase}; media state {state}; responses {media_responses[-12:]}') from error
    finally:
        try:
            if not page.is_closed():
                page.evaluate('(id) => Journeys.selectContext("snapshot:" + id, true)', original_sid)
        finally:
            context.close()

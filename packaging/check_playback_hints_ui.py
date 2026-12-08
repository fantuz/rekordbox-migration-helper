"""Mark tracks this browser cannot play before Play is pressed, unless FFmpeg can decode them."""

from copy import deepcopy
from pathlib import Path

from ui_navigation import select_collection
from localization import catalogues
from metadata_export import track

HINT = 'This browser cannot play this file type. Open it in your default media player.'
# The ASF header of a WMA file: enough for a file type the browser is asked about, never decoded here.
ASF_HEADER = bytes.fromhex('3026b2758e66cf11a6d900aa0062ce6c')


def check_playback_hints_ui(browser, base, store, root, output, original_sid):
    from playwright.sync_api import expect

    messages = catalogues(Path(__file__).resolve().parents[1] / 'static')
    folder = root / 'playback-hints'
    folder.mkdir()
    # .m4a may hold AAC or Apple Lossless, so its file type alone never marks it.
    files = {'wma': folder / 'Synthetic windows.wma', 'mp3': folder / 'Synthetic tone.mp3',
             'm4a': folder / 'Synthetic either.m4a'}
    for path in files.values():
        path.write_bytes(ASF_HEADER + b'\0' * 64)
    original_audio = {path: path.read_bytes() for path in files.values()}
    tracks = [track({'id': identity, 'title': 'Synthetic hint ' + identity, 'artist': 'Invented hint artist',
                     'current_path': str(path), 'genre': 'Synthetic', 'duration': 8, 'bpm': 120, 'play_count': 1})
              for identity, path in files.items()]
    snapshot = {'schema': 1, 'scope_key': 'synthetic:playback-hints', 'source_kind': 'Synthetic playback hints',
                'tracks': tracks, 'playlists': [], 'capabilities': {}}
    sid = store.save_snapshot(snapshot, 'Playback hints synthetic collection')['id']
    original_snapshot = deepcopy(store.snapshot(sid))
    availability_url = base + '/api/playback/availability'
    report, errors, requests = {}, [], []

    def open_page(ffmpeg, *, width=1440, language='en', theme=None, forced=False):
        context = browser.new_context(locale='en-US', viewport={'width': width, 'height': 900},
                                      forced_colors='active' if forced else 'none')
        context.add_init_script(f"localStorage.setItem('library-workbench.language.v1','{language}');")
        page = context.new_page()
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.on('request', lambda request: requests.append(request.url))
        # Track the WMA hint separately from the audition filter's other capability probes.
        page.add_init_script('''(() => {
            const ask=HTMLMediaElement.prototype.canPlayType;
            window.canPlayTypeCalls=0;
            window.wmaHintProbes=0;
            HTMLMediaElement.prototype.canPlayType=function(type){
                window.canPlayTypeCalls++;
                if(type==='audio/x-ms-wma')window.wmaHintProbes++;
                return ask.call(this,type);
            };
        })()''')
        answers, reported = [], {'ffmpeg': ffmpeg}

        def set_ffmpeg(route):
            # The answer of a computer with or without FFmpeg, whatever this one has.
            response = route.fetch()
            body = response.json()
            if 'formats' in body:
                body['ffmpeg'] = reported['ffmpeg']
            answers.append(body)
            route.fulfill(response=response, json=body)

        page.route(availability_url, set_ffmpeg)
        page.goto(base, wait_until='networkidle')
        if theme:
            page.evaluate('theme => document.documentElement.dataset.theme=theme', theme)
        page.evaluate('() => Journeys.load()')
        page.evaluate('(id) => Journeys.selectContext("snapshot:" + id, true)', sid)
        page.locator('.nav[data-view="insights"]').click()
        page.wait_for_selector('#dj-snapshot option[value="' + sid + '"]', state='attached')
        select_collection(page, '#dj-snapshot', sid)
        page.select_option('#dj-perspective', 'all')
        page.locator('#dj-filter-form button[type="submit"]').click()
        # The list is drawn again once loaded; every Play button checks its file when scrolled into view.
        page.wait_for_function("""ids => ids.every(id => {
            const node=[...document.querySelectorAll('#dj-tracks:not(.insight-loading) [data-play-track]')]
              .find(button => button.dataset.playTrack===id);
            if(!node || !node.getClientRects().length)return false;
            node.scrollIntoView({block:'center'});
            return node.dataset.playState==='playable';
        })""", arg=list(files), timeout=12000)
        return context, page, answers, reported

    def button(page, identity):
        return page.locator('#dj-tracks [data-play-track="' + identity + '"]')

    def check_marks(page, language='en'):
        """The WMA track is marked and described; the MP3 and M4A tracks are not."""
        text, label = messages[language][HINT], messages[language]['Audition track']
        wma = button(page, 'wma')
        expect(wma).to_have_attribute('data-play-hint', 'media-player')
        expect(wma).to_have_accessible_name(label)
        expect(wma).to_have_accessible_description(text)
        expect(wma).to_have_attribute('title', label + '\n' + text)
        expect(wma).to_be_enabled()
        icons = wma.evaluate("""node => [...node.querySelectorAll('[data-play-icon]')]
            .filter(icon => getComputedStyle(icon).display!=='none').map(icon => icon.dataset.playIcon)""")
        assert icons == ['external'], icons
        assert page.locator('#track-play-hint').get_attribute('hidden') is not None
        for identity in ('mp3', 'm4a'):
            other = button(page, identity)
            expect(other).not_to_have_attribute('data-play-hint', 'media-player')
            assert other.get_attribute('aria-describedby') is None, identity
            expect(other).to_have_attribute('title', label)
        return wma

    def layout(page):
        """Marking changes neither the button's size nor the row; colours stay distinct."""
        return button(page, 'wma').evaluate("""button => {
            const row=button.closest('tr'),root=document.documentElement,box=button.getBoundingClientRect();
            const marked={row: row.getBoundingClientRect().height, width: box.width, height: box.height};
            delete button.dataset.playHint;
            const plain=button.getBoundingClientRect();
            const unmarked={row: row.getBoundingClientRect().height, width: plain.width, height: plain.height};
            button.dataset.playHint='media-player';
            const style=getComputedStyle(button);
            return {marked, unmarked, overflow: root.scrollWidth-root.clientWidth,
                    colour: style.color, background: style.backgroundColor, border: style.borderTopStyle};
        }""")

    def check_layout(page, name):
        measured = layout(page)
        assert measured['marked'] == measured['unmarked'], measured
        assert measured['overflow'] <= 0, measured
        assert measured['colour'] != measured['background'] and measured['border'] == 'solid', measured
        report[name] = {'row': measured['marked']['row'], 'overflow': measured['overflow']}

    def calls(page):
        return page.evaluate('() => window.canPlayTypeCalls')

    def refresh(page):
        """Ask for every track's availability again on the open page, as a return to it does."""
        with page.expect_response(lambda response: response.url == availability_url, timeout=12000):
            page.evaluate('() => TrackPlayback.recheck({force: true})')

    def screenshot(page, name):
        rows = button(page, 'wma').locator('xpath=ancestor::tbody[1]')
        rows.scroll_into_view_if_needed()
        rows.screenshot(path=str(output / f'playback-hint-{name}.png'))

    phase = 'start'
    contexts = []
    try:
        phase = 'mark WMA without FFmpeg'
        context, page, answers, reported = open_page(False)
        contexts.append(context)
        check_marks(page)
        asked = calls(page)
        assert page.evaluate('() => window.wmaHintProbes') == 1, asked
        assert any(answer.get('formats', {}).get('wma') == '.wma' for answer in answers), answers
        assert all('ffmpeg' not in answer or isinstance(answer['ffmpeg'], bool) for answer in answers), answers
        check_layout(page, 'english_dark')
        screenshot(page, 'en')
        page.evaluate("document.documentElement.dataset.theme='light'")
        check_layout(page, 'english_light')
        screenshot(page, 'en-light')

        phase = 'follow a language change into Arabic'
        page.select_option('#language', 'ar')
        page.wait_for_function('() => document.documentElement.lang==="ar" && '
                               'document.documentElement.dataset.languageBusy!=="true"')
        check_marks(page, 'ar')
        assert calls(page) == asked, (asked, calls(page))
        # The open-elsewhere arrow points to the reading direction's end.
        mirrored = button(page, 'wma').locator('[data-play-icon="external"]').evaluate(
            "icon => getComputedStyle(icon).transform")
        assert mirrored.startswith('matrix(-1, 0, 0, 1'), mirrored
        check_layout(page, 'arabic')
        screenshot(page, 'ar')

        phase = 'clear every mark when FFmpeg is found while the page is open'
        # Every button in the page counts, also those of views out of sight, which are not asked about again.
        reported['ffmpeg'] = True
        refresh(page)
        page.wait_for_function('() => !document.querySelector("[data-play-hint], [aria-describedby=\\"track-play-hint\\"]")')
        label = messages['ar']['Audition track']
        for identity in files:
            assert button(page, identity).get_attribute('aria-describedby') is None, identity
            expect(button(page, identity)).to_have_attribute('title', label)

        phase = 'mark WMA again when FFmpeg is gone while the page is open'
        reported['ffmpeg'] = False
        refresh(page)
        check_marks(page, 'ar')
        assert calls(page) == asked, (asked, calls(page))
        report['ffmpeg_change'] = 'marks cleared and restored; browser asked once per file type'
        context.close()
        contexts.remove(context)

        phase = 'mark WMA at 390 px'
        context, page, *_ = open_page(False, width=390)
        contexts.append(context)
        check_marks(page)
        check_layout(page, 'narrow')
        screenshot(page, 'en-390')
        context.close()
        contexts.remove(context)

        phase = 'mark WMA in forced colours'
        context, page, *_ = open_page(False, forced=True)
        contexts.append(context)
        check_marks(page)
        check_layout(page, 'forced_colours')
        screenshot(page, 'en-forced-colours')
        context.close()
        contexts.remove(context)

        phase = 'no mark with FFmpeg'
        context, page, answers, _ = open_page(True)
        contexts.append(context)
        assert any(answer.get('ffmpeg') is True for answer in answers), answers
        for identity in files:
            assert button(page, identity).get_attribute('data-play-hint') is None, identity
            assert button(page, identity).get_attribute('aria-describedby') is None, identity
        report['with_ffmpeg'] = 'no hint'
        context.close()
        contexts.remove(context)

        assert all(url.startswith(base) for url in requests), [url for url in requests if not url.startswith(base)]
        assert not errors, errors
        assert store.snapshot(sid) == original_snapshot
        assert all(path.read_bytes() == before for path, before in original_audio.items())
        report['without_ffmpeg'] = {'wma': 'hint', 'mp3': 'no hint', 'm4a': 'no hint'}
        return report
    except Exception as error:
        for context in contexts:
            for page in context.pages:
                page.screenshot(path=str(output / 'playback-hints-failure.png'))
        raise AssertionError(f'Playback hints phase {phase}') from error
    finally:
        # Later checks start from the collection the run selected first.
        restore = browser.new_context()
        try:
            page = restore.new_page()
            page.goto(base, wait_until='networkidle')
            page.evaluate('() => Journeys.load()')
            page.evaluate('(id) => Journeys.selectContext("snapshot:" + id, true)', original_sid)
        finally:
            restore.close()
            for context in contexts:
                context.close()

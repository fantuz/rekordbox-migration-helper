"""Exercise catalog ID review and MP3 write-back using a local synthetic file."""
from audio_paths import validate
from onetagger_catalog_tags import read_catalog_ids
from test_onetagger_results import mp3_tags


def check_catalog_track_ui(browser, base, store, root, output):
    from playwright.sync_api import expect

    folder = root / 'catalog-audio'
    folder.mkdir()
    audio = folder / '12345678_Synthetic_Original_Mix.mp3'
    mp3_tags(audio, {'title': 'Unchanged file title', 'artist': 'Synthetic DJ'})
    with audio.open('r+b') as stream:
        stream.seek(-64, 2)
        stream.write(bytes.fromhex('ff fb 90 64'))
    original = audio.read_bytes()
    scope, track_id = 'synthetic:catalog-track-ids', 'local-id-735'
    saved = store.save_snapshot({'scope_key': scope, 'tracks': [
        {'id': track_id, 'title': 'Synthetic', 'artist': '', 'current_path': 'D:/Catalog/' + audio.name}
    ]}, 'Synthetic Beatport IDs')
    snapshot = saved['id']
    store.set_setting('audio_paths:' + scope, validate([{'recorded_root': 'D:/Catalog', 'local_root': str(folder)}], [root]))
    requests = []
    context = browser.new_context(locale='en-US', viewport={'width': 1440, 'height': 1000})
    context.add_init_script("localStorage.setItem('library-workbench.language.v1','en')")
    page = context.new_page()
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))

    def lookup(route):
        requests.append(route.request.post_data_json)
        route.fulfill(json={'candidate': {'track_id': '12345678', 'release_id': '1234567',
                                         'artist': 'Synthetic DJ', 'title': 'Synthetic (Original Mix)'}})

    try:
        page.route('**/api/onetagger/catalog-lookup', lookup)
        page.goto(base, wait_until='networkidle')
        page.evaluate('([snapshot,id])=>openTrackDetails(snapshot,id)', [snapshot, track_id])
        page.locator('#track-catalog-panel summary').click()
        expect(page.locator('#track-catalog-hint')).to_contain_text('12345678')
        expect(page.locator('#track-catalog-stage')).to_be_disabled()
        page.locator('#track-catalog-lookup').click()
        expect(page.locator('#track-catalog-candidate')).to_have_text('Synthetic DJ · Synthetic (Original Mix)')
        assert requests == [{'snapshot': snapshot, 'track_id': track_id, 'catalog_track_id': '12345678'}]
        expect(page.locator('#track-catalog-id')).to_have_value('12345678')
        expect(page.locator('#track-catalog-release')).to_have_value('1234567')
        expect(page.locator('#track-catalog-preview')).to_be_disabled()
        page.locator('#track-catalog-stage').click()
        expect(page.locator('#track-catalog-status')).to_have_text('Catalog IDs saved in Workbench')
        assert audio.read_bytes() == original
        page.locator('#track-catalog-preview').click()
        expect(page.locator('#track-catalog-after')).to_have_text('12345678 / 1234567')
        write = page.locator('#track-catalog-write')
        expect(write).to_be_disabled()
        page.locator('#track-catalog-confirm').check()
        write.click()
        expect(page.locator('#track-catalog-status')).to_have_text('Catalog IDs saved to MP3 tags', timeout=15000)
        assert read_catalog_ids(audio) == {'track_id': '12345678', 'release_id': '1234567'}
        page.locator('#track-detail-dialog .close-dialog').click()
        page.evaluate('([snapshot,id])=>openTrackDetails(snapshot,id)', [snapshot, track_id])
        page.locator('#track-catalog-panel summary').click()
        expect(page.locator('#track-catalog-id')).to_have_value('12345678')
        assert len(requests) == 1 and not errors, errors
        return {'explicit_confirmation': True, 'durable_staging': True, 'mp3_id3_round_trip': True}
    except Exception:
        page.screenshot(path=str(output / 'catalog-track-ids-failure.png'))
        raise
    finally:
        context.close()

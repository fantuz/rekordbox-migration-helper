"""Cloud connections after the first real-world attach (#273) and the rest of #220."""

from pathlib import Path
import shutil
import subprocess
import threading
import time
import unittest
from tempfile import TemporaryDirectory

import cloud_setup
import test_cloud_root_paths
from cloud_candidates import suggestions

NODE = shutil.which('node')


class ExampleOrderTests(unittest.TestCase):
    def rows(self, status, count):
        return [{'track_id': status + str(n), 'status': status} for n in range(count)]

    def test_problem_rows_fit_in_the_six_rows_the_review_shows(self):
        picked = cloud_setup.pick_examples(
            self.rows('matched', 8), self.rows('unverified', 8), self.rows('unmapped', 8)
        )
        self.assertEqual([row['status'] for row in picked[:6]], ['matched'] * 2 + ['unverified'] * 4)
        self.assertEqual(len(picked), 8)

    def test_without_problems_matched_rows_come_first_as_before(self):
        picked = cloud_setup.pick_examples(self.rows('matched', 8), [], self.rows('unmapped', 8))
        self.assertEqual([row['status'] for row in picked], ['matched'] * 6 + ['unmapped'] * 2)
        self.assertEqual(len(cloud_setup.pick_examples(self.rows('matched', 1), [], [])), 1)


class SizeWarningTests(unittest.TestCase):
    def test_large_differences_come_first_and_are_named_with_a_total(self):
        candidates = [
            {
                'track_id': 'tag-' + str(n),
                'recorded_size': 10_000_000,
                'remote_size': 10_001_026,
                'recorded_path': 'C:/Music/' + str(n) + '.mp3',
            }
            for n in range(30)
        ]
        candidates.append(
            {
                'track_id': 'wrong-file',
                'recorded_size': 12_265_088,
                'remote_size': 20_668_606,
                'recorded_path': 'C:/Users/old/Team Dropbox/Member/rekordbox/contents_4099261264/a/b/the feeling(2).mp3',
            }
        )
        warnings, total = cloud_setup.rank_size_warnings(candidates)
        self.assertEqual(total, 31)
        self.assertEqual(len(warnings), 20)
        self.assertEqual(warnings[0]['track_id'], 'wrong-file')
        self.assertIn('possibly a different recording', warnings[0]['reason'])
        self.assertIn("inside rekordbox's cloud contents folder", warnings[0]['reason'])
        self.assertEqual(warnings[1]['reason'], 'Recorded size differs from current cloud metadata.')
        self.assertNotIn('recorded_path', warnings[0])


class SuggestionKindTests(unittest.TestCase):
    def test_contents_references_of_dropbox_entries_are_labelled_dropbox(self):
        tracks = [
            {
                'id': str(n),
                'current_path': '/contents_4099261264/artist/album/' + str(n) + '.mp3',
                'source_evidence': {'service_id': 2, 'service': 'dropbox'},
            }
            for n in range(3)
        ]
        tracks.append(
            {
                'id': 'old',
                'current_path': '/contents_4099261264/artist/album/old.mp3',
                'source_evidence': {'service_id': 2},
            }
        )
        tracks.append({'id': 'unknown', 'current_path': '/contents_4099261264/artist/album/unknown.mp3'})
        rows = [row for row in suggestions({'tracks': tracks}, []) if row['evidence'] == 'cloud_relative_reference']
        self.assertEqual({row['kind']: row['tracks'] for row in rows}, {'dropbox': 4, 'unknown': 1})


class AudioFolderRootTests(unittest.TestCase):
    def test_cloud_library_prefixes_are_offered_beside_drives(self):
        from audio_paths import recorded_roots

        tracks = [{'current_path': 'C:/Music/a.mp3'}] * 1200
        tracks += [{'current_path': '/contents_4099261264/artist/album/b.mp3', 'original_path': 'E:/Old/b.mp3'}]
        self.assertEqual(recorded_roots(tracks), ['C:/', '/contents_4099261264', 'E:/'])


class CloudLibrarySetupTests(unittest.TestCase):
    """The review explains unmapped tracks and offers the setup that maps the cloud library."""

    def setUp(self):
        self.base = test_cloud_root_paths.CloudRootPathTests(
            'test_old_windows_and_mac_prefixes_survive_real_http_attach_to_current_native_folder'
        )
        self.base.setUp()
        self.addCleanup(self.base.doCleanups)
        self.f = self.base.fixture
        provider = self.f.providers['dropbox']
        provider.entries.append(
            {
                '.tag': 'folder',
                'id': 'id:rekordbox-folder',
                'name': 'rekordbox',
                'path_display': '/rekordbox',
                'path_lower': '/rekordbox',
            }
        )
        provider.entries.append(
            {
                '.tag': 'folder',
                'id': 'id:contents-folder',
                'name': self.base.contents_id,
                'path_display': '/rekordbox/' + self.base.contents_id,
                'path_lower': '/rekordbox/' + self.base.contents_id.lower(),
            }
        )

    def preview(self, **changes):
        f = self.f
        value = f.values('dropbox', local_root=str(self.base.member), recorded_root=self.base.old, remote_root='')
        return f.poll(f.post('cloud-setup/preview', {**value, **changes}))

    def test_unmapped_tracks_are_split_by_kind_and_the_cloud_library_setup_is_offered(self):
        preview = self.preview()
        self.assertEqual(preview['matched'], 1)
        self.assertEqual(preview['unmapped_kinds'], {'cloud_library': 1, 'other': 1})
        offer = preview['cloud_library_setup']
        self.assertEqual(offer['remote_root'], '/rekordbox')
        self.assertEqual(offer['local_root'], str(self.base.member / 'rekordbox'))
        self.assertEqual(
            (offer['recorded_root'], offer['tracks'], offer['prefix']), ('/', 1, '/' + self.base.contents_id)
        )

    def test_following_the_offer_maps_the_cloud_library_track(self):
        offer = self.preview()['cloud_library_setup']
        preview = self.preview(
            remote_root=offer['remote_root'],
            local_root=offer['local_root'],
            recorded_root=offer['recorded_root'],
            recorded_root_cloud_only=True,
        )
        self.assertEqual(preview['matched'], 1)
        self.assertEqual(preview['examples'][0]['track_id'], 'contents')
        self.assertNotIn('cloud_library_setup', preview)

    def test_no_offer_when_the_cloud_library_folder_is_absent(self):
        self.f.providers['dropbox'].entries = [
            row for row in self.f.providers['dropbox'].entries if row['id'] != 'id:contents-folder'
        ]
        preview = self.preview()
        self.assertEqual(preview['unmapped_kinds'], {'cloud_library': 1, 'other': 1})
        self.assertNotIn('cloud_library_setup', preview)


@unittest.skipUnless(NODE, 'Node.js is not installed on this computer')
class CheckToastTests(unittest.TestCase):
    HARNESS = r"""
const fs = require('node:fs'); const vm = require('node:vm'); const assert = require('node:assert/strict');
const context = {window: {}, I18n: {t: s => s}, num: n => String(n), $: () => null, console};
vm.createContext(context);
vm.runInContext(fs.readFileSync(process.argv[2], 'utf8'), context);
const ops = context.window.CloudOperations;
const full = ops.checked('dropbox', {checked: 5, complete: true, coverage: {entries_listed: 9, pages_read: 1}});
assert.equal(full, 'Dropbox · Cloud check complete · Tracks 5 · Entries 9 · Metadata pages 1');
const part = ops.checked('google_drive', {checked: 5, complete: false, coverage: {incomplete_reasons: ['page_limit']}});
assert.ok(part.startsWith('Google Drive · Cloud check partial · '), part);
assert.ok(part.includes('Metadata page limit reached'), part);
const unread = ops.checked('dropbox', {checked: 1, complete: false, coverage: {incomplete_reasons: ['unsupported_paths']}});
assert.ok(unread.includes("Names Workbench can't read"), unread);
console.log('passed');
"""

    def test_a_partial_check_is_not_announced_as_complete(self):
        with TemporaryDirectory() as temp:
            harness = Path(temp) / 'toast.cjs'
            harness.write_text(self.HARNESS, encoding='utf-8')
            script = Path(__file__).resolve().parent / 'static' / 'cloud-progress.js'
            result = subprocess.run([NODE, str(harness), str(script)], capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), 'passed')


class SlowRequestStatusTests(unittest.TestCase):
    """Provider status answers while a metadata request is still waiting for the network (#220)."""

    def blocked_rpc(self, connection, transport, call, route='files/list_folder'):
        release = threading.Event()
        started = threading.Event()
        original = transport.rpc

        def slow(*args, **kwargs):
            if args and args[0] == route:
                started.set()
                release.wait(5)
            return original(*args, **kwargs)

        transport.rpc = slow
        worker = threading.Thread(target=call)
        worker.start()
        self.assertTrue(started.wait(5))
        try:
            began = time.monotonic()
            state = connection.status()
            waited = time.monotonic() - began
        finally:
            release.set()
            worker.join(5)
        return state, waited

    def test_dropbox_status_does_not_wait_for_a_listing(self):
        import test_dropbox_auth as auth

        case = auth.DropboxOAuthTests('test_pkce_state_and_minimal_public_setup_are_bound_and_single_use')
        case.setUp()
        self.addCleanup(case.doCleanups)
        case.connect()
        state, waited = self.blocked_rpc(
            case.connection, case.transport, lambda: case.connection.rpc('files/list_folder', {'path': ''})
        )
        self.assertTrue(state['connected'])
        self.assertLess(waited, 0.1)

    def test_google_drive_status_does_not_wait_for_a_listing(self):
        import test_google_drive_auth as auth

        case = auth.GoogleDriveAuthTests('test_status_reads_no_network_or_vault_and_contains_no_tokens')
        case.setUp()
        self.addCleanup(case.doCleanups)
        case.login()
        state, waited = self.blocked_rpc(
            case.connection, case.transport, lambda: case.connection.rpc('files/list', {}), route='files/list'
        )
        self.assertTrue(state['connected'])
        self.assertLess(waited, 0.1)


if __name__ == '__main__':
    unittest.main()

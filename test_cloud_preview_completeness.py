"""A preview that found every mapped path can be attached, and a refusal says why (#271, #273)."""

from copy import deepcopy
import unittest
from unittest.mock import patch

import dropbox_files
import test_cloud_root_paths


class PreviewCompletenessTests(unittest.TestCase):
    def setUp(self):
        self.base = test_cloud_root_paths.CloudRootPathTests(
            'test_old_windows_and_mac_prefixes_survive_real_http_attach_to_current_native_folder'
        )
        self.base.setUp()
        self.addCleanup(self.base.doCleanups)
        self.f = self.base.fixture
        self.provider = self.f.providers['dropbox']
        self.seed = deepcopy(self.provider.entries[0])

    def add_file(self, identity, path):
        self.provider.entries.append(
            {
                **self.seed,
                'id': 'id:' + identity,
                'name': path.rsplit('/', 1)[-1],
                'path_display': path,
                'path_lower': path.lower(),
            }
        )

    def preview(self):
        f = self.f
        value = f.values('dropbox', local_root=str(self.base.member), recorded_root=self.base.old, remote_root='')
        return f.poll(f.post('cloud-setup/preview', value))

    def paged(self, first_page_paths):
        """Serve the listing in two pages; only ``first_page_paths`` arrive before the cursor."""
        original = self.provider.rpc

        def rpc(route, payload, **kwargs):
            if route == 'files/list_folder':
                result = original(route, payload, **kwargs)
                first = [row for row in result['entries'] if row['path_display'] in first_page_paths]
                self.rest = [row for row in result['entries'] if row['path_display'] not in first_page_paths]
                return {'entries': first, 'has_more': True, 'cursor': 'invented-page-2'}
            if route == 'files/list_folder/continue':
                return {'entries': self.rest, 'has_more': False, 'cursor': 'invented-end'}
            return original(route, payload, **kwargs)

        return patch.object(self.f.connections['dropbox'], 'rpc', side_effect=rpc)

    def test_a_macos_icon_file_beside_the_music_does_not_block_the_attachment(self):
        # Folders copied from a Mac often hold "Icon\r"; rekordbox can't reference such a name.
        self.add_file('icon', '/electrobuzz_2026/Icon\r')
        preview = self.preview()
        self.assertEqual((preview['matched'], preview['unverified'], preview['not_found']), (1, 0, 0))
        self.assertTrue(preview['attachable'], preview)
        self.assertTrue(preview['preview_token'])
        self.assertIsNone(preview['reason'])
        # The name can't be one of the collection's paths, so the listing stays conclusive (#273).
        self.assertTrue(preview['complete'])
        self.assertEqual(preview['coverage']['incomplete_reasons'], [])
        self.assertEqual(preview['coverage']['unsupported_examples'], ['/electrobuzz_2026/Icon\\r'])
        self.assertEqual(preview['coverage']['unsupported_names_skipped'], 1)

    def test_a_listing_that_stopped_after_every_mapped_path_was_found_can_be_attached(self):
        self.add_file('extra', '/electrobuzz_2026/Invented album/04 - Not in the collection.mp3')
        with patch.object(dropbox_files, 'MAX_PAGES', 1), self.paged({'/' + self.base.tail}):
            preview = self.preview()
        self.assertEqual((preview['matched'], preview['unverified']), (1, 0))
        self.assertEqual(preview['coverage']['incomplete_reasons'], ['page_limit'])
        self.assertFalse(preview['complete'])
        self.assertTrue(preview['attachable'], preview)
        attached = self.f.post('cloud-setup/attach', {'preview_token': preview['preview_token'], 'confirm': True})
        self.assertEqual(attached.status_code, 200, attached.json)

    def test_a_mapped_path_the_listing_never_reached_still_blocks_and_the_reason_says_why(self):
        self.add_file('extra', '/electrobuzz_2026/Invented album/04 - Not in the collection.mp3')
        with (
            patch.object(dropbox_files, 'MAX_PAGES', 1),
            self.paged({'/electrobuzz_2026/Invented album/04 - Not in the collection.mp3'}),
        ):
            preview = self.preview()
        self.assertEqual((preview['matched'], preview['unverified']), (0, 1))
        self.assertFalse(preview['attachable'])
        self.assertIsNone(preview['preview_token'])
        self.assertIn('stopped at its page limit', preview['reason'])
        self.assertIn('1 mapped path', preview['reason'])

    def test_with_an_unreadable_name_listed_a_missing_track_is_not_found(self):
        # The collection's file is gone. A name Workbench can't read is listed beside it, but it
        # can't be the collection's file, so the track is Not found rather than Unverified (#273).
        self.provider.entries = [row for row in self.provider.entries if row['id'] != 'id:normal']
        self.add_file('icon', '/electrobuzz_2026/Invented album/Icon\r')
        preview = self.preview()
        self.assertEqual((preview['matched'], preview['not_found'], preview['unverified']), (0, 1, 0))
        self.assertTrue(preview['complete'])
        self.assertFalse(preview['attachable'])
        self.assertNotIn("names Workbench can't read", preview['reason'])

    def test_a_mapped_path_can_never_be_an_unreadable_name(self):
        # Mapped paths are validated the same way, so an unreadable name never matches one.
        with self.assertRaises(ValueError):
            dropbox_files.remote_path('/electrobuzz_2026/Invented album/Icon\r')


class ProblemExampleTests(unittest.TestCase):
    def test_missing_rows_are_shown_before_unmapped_ones(self):
        base = test_cloud_root_paths.CloudRootPathTests(
            'test_old_windows_and_mac_prefixes_survive_real_http_attach_to_current_native_folder'
        )
        base.setUp()
        self.addCleanup(base.doCleanups)
        f = base.fixture
        source = deepcopy(f.before)
        source['scope_key'] = 'synthetic:problem-examples'
        unmapped = [
            {
                'id': 'elsewhere-' + str(n),
                'title': 'Elsewhere ' + str(n),
                'current_path': 'Z:/Elsewhere/' + str(n) + '.mp3',
            }
            for n in range(10)
        ]
        source['tracks'] = unmapped + source['tracks']
        saved = f.store.save_snapshot(source, 'Invented problem examples')
        f.sid = saved['id']
        f.source = 'snapshot:' + f.sid
        provider = f.providers['dropbox']
        seed = deepcopy(provider.entries[0])
        provider.entries = [row for row in provider.entries if row['id'] != 'id:normal']
        provider.entries.append(
            {
                **seed,
                'id': 'id:icon',
                'name': 'Icon\r',
                'path_display': '/electrobuzz_2026/Icon\r',
                'path_lower': '/electrobuzz_2026/icon\r',
            }
        )
        value = f.values('dropbox', local_root=str(base.member), recorded_root=base.old, remote_root='')
        preview = f.poll(f.post('cloud-setup/preview', value))
        self.assertEqual((preview['unverified'], preview['not_found']), (0, 1))
        statuses = [(row['track_id'], row['status']) for row in preview['examples']]
        self.assertEqual(statuses[0], ('normal', 'not_found'))
        self.assertEqual(preview['examples'][0]['remote_path'], '/' + base.tail)

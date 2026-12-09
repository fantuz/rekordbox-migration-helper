"""Drive parent identities, duplicate names and explicit selected-file folders."""
from copy import deepcopy
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock,patch

import google_drive_files as files
from google_drive_http import GoogleDriveError


def folder(identity,name,parent=None):
    return {'id':identity,'name':name,'mimeType':files.FOLDER_MIME,
            'parents':[parent] if parent else [],'trashed':False}


def audio(identity='file-one',name='Track.mp3',parent='album-folder'):
    return {'id':identity,'name':name,'mimeType':'audio/mpeg','parents':[parent],
            'size':'12','version':'1','sha256Checksum':'a'*64,'trashed':False,
            'capabilities':{'canDownload':True}}


class GoogleDriveFileTests(unittest.TestCase):
    def setUp(self):
        temp=TemporaryDirectory();self.addCleanup(temp.cleanup)
        self.root=Path(temp.name).resolve();self.local=self.root/'Selected files';self.local.mkdir()
        self.owner=SimpleNamespace(DATA=self.root/'work')
        self.state={'connected':True,'connection_id':'invented-connection','account':{'account_id':'invented-user'}}
        self.connection=SimpleNamespace(status=Mock(side_effect=lambda:deepcopy(self.state)),rpc=Mock(side_effect=self.rpc))
        self.entries=[folder('music-root','Music'),folder('album-folder','Album','music-root'),audio()]
        for name,value in [('cloud_attachments.allowed_roots',[self.root]),('cloud_attachments.provider_roots',[])]:
            stub=patch(name,return_value=value);stub.start();self.addCleanup(stub.stop)
        self.mapping=files.mapping_record(self.connection,str(self.local),'music-root',owner=self.owner,
                                         recorded_root='D:/Old music')
        self.connection.rpc.reset_mock()

    def rpc(self,route,payload):
        if route=='files/get':
            identity=payload['fileId']
            if identity=='root':return folder('drive-root','My Drive')
            return deepcopy(next(row for row in self.entries if row['id']==identity))
        if route!='files/list':raise AssertionError(route)
        parents=re.findall(r"'([A-Za-z0-9_-]+)' in parents",payload['q'])
        rows=[row for row in self.entries if any(parent in row['parents'] for parent in parents)]
        match=re.search(r"and name = '((?:\\.|[^'\\])*)'",payload['q'])
        if match:
            name=match.group(1).replace("\\'", "'").replace('\\\\','\\')
            rows=[row for row in rows if row['name']==name]
        if "and mimeType = '" in payload['q']:rows=[row for row in rows if row['mimeType']==files.FOLDER_MIME]
        return {'files':deepcopy(rows),'incompleteSearch':False}

    def inventory(self):return files.inventory(self.connection,self.mapping,lambda *_:None)

    def test_selected_download_folder_needs_no_provider_desktop_root(self):
        self.assertEqual(Path(self.mapping['local_root']),self.local)
        self.assertEqual(self.mapping['location_role'],'selected_download_folder')
        result=files.target({'current_path':r'D:\Old music\Album\Track.mp3'},self.mapping)
        self.assertEqual(result['relative_path'],'Album/Track.mp3')
        self.assertEqual(Path(result['local_path']),self.local/'Album'/'Track.mp3')
        self.assertIsNone(files.target({'current_path':'D:/Other/Track.mp3'},self.mapping))

    def test_inventory_uses_exact_parent_hierarchy_and_case(self):
        entries,complete=self.inventory()
        self.assertTrue(complete);self.assertEqual(files.lookup(entries,'Album/Track.mp3')[1],'present')
        # Windows references can lose case. A differently cased candidate is
        # uncertainty, never a guessed ID or a confirmed absence.
        self.assertEqual(files.lookup(entries,'album/track.mp3')[1],'unverified')
        self.assertEqual(len(self.connection.rpc.call_args_list),2)
        self.assertTrue(all(' in parents' in call.args[1]['q'] for call in self.connection.rpc.call_args_list))

    def test_targeted_inventory_skips_unrelated_folders_and_recognizes_case_only_evidence(self):
        self.entries.extend([
            folder('mixed-folder', 'Mixed', 'music-root'),
            folder('unrelated-folder', 'Unrelated', 'music-root'),
            audio('mixed-song', 'Song.mp3', 'mixed-folder'),
            audio('unrelated-song', 'Track.mp3', 'unrelated-folder'),
        ])
        targets = ['Album/Track.mp3', 'Album/Absent.mp3', 'mixed/song.mp3']
        entries, complete = files.inventory(self.connection, self.mapping, lambda *_: None, targets=targets)
        self.assertTrue(complete)
        self.assertEqual(files.lookup(entries, targets[0])[0]['id'], 'file-one')
        self.assertEqual(files.lookup(entries, targets[1]), (None, 'not_found'))
        self.assertEqual(files.lookup(entries, targets[2]), (None, 'unverified'))
        queries = [call.args[1]['q'] for call in self.connection.rpc.call_args_list]
        self.assertEqual(len(queries), 2)
        self.assertIn("'music-root' in parents", queries[0])
        self.assertIn("'album-folder' in parents", queries[1])
        self.assertIn("'mixed-folder' in parents", queries[1])
        self.assertTrue(all("'unrelated-folder' in parents" not in query for query in queries))

    def test_targeted_inventory_still_groups_duplicate_normalized_folders_across_pages(self):
        def paginated(route, payload):
            self.assertEqual(route, 'files/list')
            self.assertIn("'music-root' in parents", payload['q'])
            self.assertNotIn("'first-folder' in parents", payload['q'])
            if 'pageToken' not in payload:
                return {'files': [folder('first-folder', 'Café', 'music-root')], 'nextPageToken': 'page-two'}
            self.assertEqual(payload['pageToken'], 'page-two')
            return {'files': [folder('duplicate-folder', 'Cafe\u0301', 'music-root')]}

        self.connection.rpc.side_effect = paginated
        wanted = 'Café/Track.mp3'
        entries, complete = files.inventory(self.connection, self.mapping, lambda *_: None, targets=[wanted])
        self.assertTrue(complete)
        self.assertEqual(files.lookup(entries, wanted), (None, 'ambiguous'))
        self.assertEqual(self.connection.rpc.call_count, 2)

    def test_targeted_incomplete_parent_keeps_both_seen_and_unseen_paths_unverified(self):
        def incomplete_page(route, payload):
            response = self.rpc(route, payload)
            if "'album-folder' in parents" in payload['q']:
                response['incompleteSearch'] = True
            return response

        self.connection.rpc.side_effect = incomplete_page
        targets = ['Album/Track.mp3', 'Album/Absent.mp3']
        entries, complete = files.inventory(self.connection, self.mapping, lambda *_: None, targets=targets)
        self.assertFalse(complete)
        for path in targets:
            self.assertEqual(files.lookup(entries, path), (None, 'unverified'))

    def test_empty_target_set_skips_drive_listing(self):
        entries, complete = files.inventory(self.connection, self.mapping, lambda *_: None, targets=[])
        self.assertEqual(entries, {})
        self.assertFalse(complete)
        self.connection.rpc.assert_not_called()

    def test_duplicate_file_names_are_ambiguous_not_first_match(self):
        self.entries.append(audio('file-two'))
        entries,complete=self.inventory()
        self.assertTrue(complete);self.assertEqual(files.lookup(entries,'Album/Track.mp3'),(None,'ambiguous'))
        with self.assertRaisesRegex(ValueError,'duplicate names'):
            files.resolve_file(self.connection,self.mapping,'Album/Track.mp3')

    def test_duplicate_folder_names_hold_every_descendant(self):
        self.entries.append(folder('another-album','Album','music-root'))
        entries,complete=self.inventory()
        self.assertTrue(complete);self.assertEqual(files.lookup(entries,'Album/Track.mp3'),(None,'ambiguous'))
        self.assertEqual(self.connection.rpc.call_count,1)
        choices=files.browse_folders(self.connection,'music-root')
        self.assertEqual({row['id'] for row in choices['rows']},{'album-folder','another-album'})

    def test_shortcuts_and_cloud_documents_do_not_become_missing_or_audio(self):
        self.entries=[folder('music-root','Music'),
                      {**folder('shortcut','Album','music-root'),'mimeType':files.SHORTCUT_MIME},
                      {**audio('doc','Track.mp3','music-root'),'mimeType':'application/vnd.google-apps.document'}]
        entries,complete=self.inventory()
        self.assertTrue(complete)
        for path in ('Album/Track.mp3','Track.mp3'):
            self.assertEqual(files.lookup(entries,path),(None,'unverified'))

    def test_incomplete_search_keeps_observed_names_unverified(self):
        self.entries=[folder('music-root','Music'),audio(parent='music-root')]
        self.connection.rpc.side_effect=lambda route,payload:{'files':deepcopy(self.entries[1:]),'incompleteSearch':True}
        entries,complete=self.inventory()
        self.assertFalse(complete);self.assertEqual(files.lookup(entries,'Track.mp3'),(None,'unverified'))
        self.assertEqual(files.lookup(entries,'Anything.mp3'),(None,'unverified'))

    def test_explicit_request_limit_never_claims_complete_inventory(self):
        with patch.object(files,'MAX_PAGES',1):entries,complete=self.inventory()
        self.assertFalse(complete);self.assertNotIn('Album/Track.mp3',entries)
        self.assertEqual(entries.incomplete_reasons,['page_limit'])

    def test_folder_and_entry_caps_report_specific_incomplete_reasons(self):
        with patch.object(files,'MAX_FOLDERS',1):entries,complete=self.inventory()
        self.assertFalse(complete);self.assertEqual(entries.incomplete_reasons,['folder_limit'])
        self.entries.extend([audio('extra','Other.mp3'),audio('extra-2','More.mp3')])
        with patch.object(files,'MAX_ENTRIES',2):entries,complete=self.inventory()
        self.assertFalse(complete);self.assertEqual(entries.incomplete_reasons,['entry_limit'])
        # A partially read parent cannot prove that an observed name is unique.
        self.assertNotIn('Album/Track.mp3',entries)

    def test_rate_limited_and_transient_drive_metadata_retry_the_same_read(self):
        first={'files':[folder('album-folder','Album','music-root')]}
        last={'files':[audio()]}
        self.connection.rpc.side_effect=[
            GoogleDriveError(status=403,tag='userRateLimitExceeded'),first,
            GoogleDriveError(status=503),last,
        ]
        with patch('cloud_progress.time.sleep') as wait,patch('cloud_progress.random.uniform',return_value=0):
            entries,complete=self.inventory()
        self.assertTrue(complete);self.assertEqual(entries.pages_read,2)
        self.assertEqual(files.lookup(entries,'Album/Track.mp3')[1],'present')
        self.assertEqual(self.connection.rpc.call_args_list[0],self.connection.rpc.call_args_list[1])
        self.assertEqual(self.connection.rpc.call_args_list[2],self.connection.rpc.call_args_list[3])
        self.assertEqual(sum(call.args[0] for call in wait.call_args_list),2)

    def test_permissions_and_long_provider_backoff_do_not_retry(self):
        for failure in (GoogleDriveError(status=403,tag='insufficientPermissions'),
                        GoogleDriveError(status=429,retry_after=31)):
            with self.subTest(status=failure.status):
                self.connection.rpc.reset_mock();self.connection.rpc.side_effect=failure
                with patch('cloud_progress.time.sleep') as wait,self.assertRaises(GoogleDriveError):
                    self.inventory()
                self.connection.rpc.assert_called_once();wait.assert_not_called()

    def test_unicode_normalization_collisions_are_ambiguous(self):
        self.entries.extend([audio('unicode-one','cafe\u0301.mp3'),audio('unicode-two','café.mp3')])
        entries,_=self.inventory()
        self.assertEqual(files.lookup(entries,'Album/café.mp3'),(None,'ambiguous'))

    def test_malformed_outside_parent_or_cursor_loop_fails_the_scan(self):
        for response in ({'files':[audio(parent='outside')]},
                         {'files':[],'nextPageToken':'same'}):
            with self.subTest(response=response):
                self.connection.rpc.side_effect=lambda *_args,**_kwargs:deepcopy(response)
                with self.assertRaises(ValueError):self.inventory()

    def test_unsupported_names_are_counted_without_failing_the_listing(self):
        # Drive allows '/' and '\\' in names. They cannot be one component of
        # a recorded path, so they are counted instead of failing the check.
        self.entries.extend([
            audio('slash-file','AC/DC - Thunderstruck.mp3'),
            folder('slash-folder','Rock/Metal','music-root'),
            audio('below-slash','Inside.mp3','slash-folder'),
            audio('backslash-file','Back\\slash.mp3'),
            audio('control-file','Line\nbreak.mp3'),
            folder('clean-folder','Clean','music-root'),
            audio('clean-song','Song.mp3','clean-folder')])
        for targets in (None,['Album/Track.mp3','Album/AC:DC - Thunderstruck.mp3','Clean/Song.mp3','Clean/Absent.mp3','Absent.mp3',
                              'Missing/Below.mp3','Clean/Missing/Below.mp3']):
            with self.subTest(targets=targets):
                entries,complete=files.inventory(self.connection,self.mapping,lambda *_:None,targets=targets)
                self.assertTrue(complete);self.assertEqual(entries.unsupported_paths,4)
                self.assertEqual(files.lookup(entries,'Album/Track.mp3')[0]['id'],'file-one')
                self.assertEqual(files.lookup(entries,'Clean/Song.mp3')[0]['id'],'clean-song')
                # An absence beside an unsupported name may be that recording.
                self.assertEqual(files.lookup(entries,'Album/AC:DC - Thunderstruck.mp3'),(None,'unverified'))
                self.assertEqual(files.lookup(entries,'album/AC:DC - Thunderstruck.mp3'),(None,'unverified'))
                self.assertEqual(files.lookup(entries,'Absent.mp3'),(None,'unverified'))
                # So may one below a subfolder missing there: its path may be part of such a name.
                self.assertEqual(files.lookup(entries,'Missing/Below.mp3'),(None,'unverified'))
                # Other listed folders keep confirmed absences.
                self.assertEqual(files.lookup(entries,'Clean/Absent.mp3'),(None,'not_found'))
                self.assertEqual(files.lookup(entries,'Clean/Missing/Below.mp3'),(None,'not_found'))
                for path in ('Album/AC/DC - Thunderstruck.mp3','Rock/Metal/Inside.mp3','Rock'):
                    self.assertNotIn(path,entries)
        queries=[call.args[1]['q'] for call in self.connection.rpc.call_args_list]
        self.assertFalse(any("'slash-folder' in parents" in query for query in queries))

    def test_repeated_unsupported_entry_still_fails_the_listing(self):
        def paginated(route,payload):
            page={'files':[audio('slash-file','AC/DC.mp3','music-root')],'incompleteSearch':False}
            if 'pageToken' not in payload:page['nextPageToken']='second'
            return page
        self.connection.rpc.side_effect=paginated
        with self.assertRaisesRegex(ValueError,'repeated'):self.inventory()

    def test_malformed_hierarchy_is_still_rejected_beside_unsupported_names(self):
        broken=({**audio('slash-file','AC/DC.mp3'),'id':'bad id'},
                {**audio('slash-file','AC/DC.mp3'),'parents':[]},
                {**audio('slash-file','AC/DC.mp3'),'parents':['elsewhere']},
                {**audio('slash-file','AC/DC.mp3'),'name':''},
                {**audio('slash-file','AC/DC.mp3'),'name':None},
                {**audio('slash-file','AC/DC.mp3'),'driveId':'shared-drive'})
        for value in broken:
            with self.subTest(value=value):
                self.connection.rpc.side_effect=lambda *_args,value=value:{'files':[deepcopy(value)]}
                with self.assertRaises(ValueError):self.inventory()
                folder_value={**deepcopy(value),'mimeType':files.FOLDER_MIME}
                if value.get('parents')==['album-folder']:folder_value['parents']=['music-root']
                def listing(route,payload,folder_value=folder_value):
                    if route=='files/get':return folder('music-root','Music')
                    return {'files':[deepcopy(folder_value)]}
                self.connection.rpc.side_effect=listing
                with self.assertRaises(ValueError):files.browse_folders(self.connection,'music-root')

    def test_browsing_lists_unsupported_folder_names_as_not_selectable(self):
        self.entries.extend([folder('slash-folder','Rock/Metal','music-root'),
                             folder('backslash-folder','Back\\slash','music-root')])
        choices=files.browse_folders(self.connection,'music-root')
        self.assertEqual(choices['rows'],[
            {'id':'album-folder','name':'Album'},
            {'id':'backslash-folder','name':'Back\\slash','supported':False},
            {'id':'slash-folder','name':'Rock/Metal','supported':False}])

    def test_single_file_resolution_ignores_unsupported_sibling_names(self):
        self.entries.extend([folder('slash-folder','Rock/Metal','music-root'),
                             audio('slash-file','AC/DC - Thunderstruck.mp3')])
        def unfiltered(route,payload):
            # Some listings return every child; resolution filters by name.
            if route=='files/list':payload={**payload,'q':payload['q'].split(' and name = ')[0]}
            return self.rpc(route,payload)
        self.connection.rpc.side_effect=unfiltered
        self.assertEqual(files.resolve_file(self.connection,self.mapping,'Album/Track.mp3')['id'],'file-one')

    def test_cyclic_folder_identity_is_rejected(self):
        self.entries.append(folder('music-root','Cycle','music-root'))
        with self.assertRaisesRegex(ValueError,'cyclic|ambiguous'):self.inventory()

    def test_folder_links_are_parsed_without_fetching_arbitrary_urls(self):
        self.assertEqual(files.folder_id('https://drive.google.com/drive/u/0/folders/music-root?usp=sharing'),'music-root')
        for value in ('https://example.invalid/drive/folders/music-root','https://drive.google.com@evil.invalid/drive/folders/music-root',
                      'https://drive.google.com/drive/folders/../private','../music-root'):
            with self.subTest(value=value),self.assertRaises(ValueError):files.folder_id(value)
        self.connection.rpc.assert_not_called()

    def test_shared_drive_and_all_files_mode_are_not_silently_supported(self):
        self.entries[0]['driveId']='shared-drive'
        with self.assertRaisesRegex(ValueError,'Shared Drive'):
            files.mapping_record(self.connection,str(self.local),'music-root',owner=self.owner)
        with self.assertRaisesRegex(ValueError,'selected-file'):
            files.mapping_record(self.connection,str(self.local),'music-root',owner=self.owner,sync_mode='all')

    def test_binding_holds_changed_account_and_replaced_local_folder(self):
        before=files.binding(self.connection,self.mapping)
        self.state['connection_id']='different-authorization'
        self.assertNotEqual(files.binding(self.connection,self.mapping),before)
        self.state['account']['account_id']='other-account'
        with self.assertRaises(ValueError):files.binding(self.connection,self.mapping)
        self.state['account']['account_id']='invented-user'
        self.local.rename(self.root/'Previous selected files');self.local.mkdir()
        with self.assertRaises(ValueError):files.binding(self.connection,self.mapping)


if __name__=='__main__':unittest.main()

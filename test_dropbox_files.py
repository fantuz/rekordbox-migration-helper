"""Adversarial Dropbox inventory and local-provider mapping evidence."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import dropbox_files as files
from dropbox_http import DropboxError


def entry(path='/Music/Album/Track.mp3', identity='id:file'):
    return {'.tag':'file','path_lower':path.lower(),'path_display':path,
            'id':identity,'rev':'123abc','size':12}


class DropboxFileEvidenceTests(unittest.TestCase):
    def setUp(self):
        temporary=TemporaryDirectory();self.addCleanup(temporary.cleanup)
        self.root=Path(temporary.name).resolve()
        self.dropbox=self.root/'Dropbox';self.dropbox.mkdir()
        self.music=self.dropbox/'Music';self.music.mkdir()
        self.account={'account_id':'dbid:synthetic','root_namespace_id':'101'}
        self.connection=Mock()
        self.connection.status.return_value={'connected':True,'connection_id':'grant-one','account':self.account}
        self.connection.rpc.return_value={'.tag':'folder','id':'id:music','path_lower':'/music'}
        with patch.object(files,'detected_roots',return_value=[{'root':str(self.dropbox)}]):
            self.mapping=files.mapping_record(self.connection,str(self.music),'/Music')
        self.connection.rpc.reset_mock()

    def inventory(self,pages):
        self.connection.rpc.side_effect=pages
        return files.inventory(self.connection,self.mapping,lambda *_:None)

    def test_managed_boundary_preserves_full_provider_root_and_checks_identity(self):
        self.assertEqual(self.mapping['managed_root'],str(self.dropbox))
        files.validate_mapping(self.connection,self.mapping)
        self.dropbox.rename(self.root/'Old Dropbox')
        self.dropbox.mkdir();self.music.mkdir()
        with self.assertRaisesRegex(ValueError,'folder changed'):
            files.validate_mapping(self.connection,self.mapping)
        self.connection.rpc.assert_not_called()

    def test_saved_mapping_cannot_escape_managed_provider_boundary(self):
        mapping=deepcopy(self.mapping);outside=self.root/'Other';outside.mkdir()
        mapping.update(local_root=str(outside),device=outside.stat().st_dev,inode=outside.stat().st_ino)
        with self.assertRaisesRegex(ValueError,'folder changed'):
            files.validate_mapping(self.connection,mapping)

    def test_requested_mapping_cannot_use_outside_sibling_or_link_alias(self):
        outside=self.root/'Private';outside.mkdir()
        sibling=self.root/'Dropbox extra';sibling.mkdir()
        invalid=[str(outside),str(sibling),str(self.music/'..'/'Music')]
        alias=self.dropbox/'Outside alias'
        try:alias.symlink_to(outside,target_is_directory=True)
        except OSError:pass
        else:invalid.append(str(alias))
        with patch.object(files,'detected_roots',return_value=[{'root':str(self.dropbox)}]):
            for value in invalid:
                with self.subTest(path=value),self.assertRaises(ValueError):
                    files.mapping_record(self.connection,value,'/Music')
        self.connection.rpc.assert_not_called()

    def test_valid_pagination_returns_one_metadata_inventory_without_content(self):
        first=entry();second=entry('/Music/Album/Other.flac','id:other')
        values,complete=self.inventory([
            {'entries':[first],'has_more':True,'cursor':'next-page'},
            {'entries':[second],'has_more':False}])
        self.assertTrue(complete);self.assertEqual(len(values),2)
        self.assertEqual(self.connection.rpc.call_args_list[1].args,
                         ('files/list_folder/continue',{'cursor':'next-page'}))
        self.connection.download.assert_not_called()

    def test_transient_listing_errors_retry_only_the_same_cursor(self):
        pause=DropboxError(status=429,tag='rate_limit',retry_after=1.25)
        with patch('cloud_progress.time.sleep') as wait:
            values,complete=self.inventory([
                {'entries':[entry()],'has_more':True,'cursor':'next-page'},
                pause, {'entries':[entry('/Music/Other.mp3','id:other')],'has_more':False},
            ])
        self.assertTrue(complete)
        self.assertEqual((len(values), values.pages_read),(2,2))
        self.assertEqual(sum(call.args[0] for call in wait.call_args_list),1.25)
        self.assertEqual(self.connection.rpc.call_args_list[1],self.connection.rpc.call_args_list[2])
        self.connection.download.assert_not_called()

    def test_retry_wait_rechecks_cancellation_before_another_rpc(self):
        self.connection.rpc.side_effect=DropboxError(status=503,retry_after=2)
        progress=Mock(side_effect=[None,None,InterruptedError('Cancelled')])
        with patch('cloud_progress.time.sleep') as wait,self.assertRaises(InterruptedError):
            files.inventory(self.connection,self.mapping,progress)
        self.connection.rpc.assert_called_once()
        wait.assert_called_once_with(0.5)

    def test_inventory_bounds_never_turn_unseen_entries_into_missing_evidence(self):
        with patch.object(files,'MAX_PAGES',1):
            values,complete=self.inventory([{'entries':[entry()],'has_more':True,'cursor':'next'}])
        self.assertFalse(complete);self.assertEqual(len(values),1)
        with patch.object(files,'MAX_ENTRIES',1):
            values,complete=self.inventory([{'entries':[entry(),entry('/Music/Two.mp3','id:two')],'has_more':False}])
        self.assertFalse(complete);self.assertEqual(len(values),1)

    def test_malformed_metadata_does_not_produce_a_complete_missing_result(self):
        invalid=[None,{}, {'entries':[],'has_more':1},
                 {'entries':[None],'has_more':False},
                 {'entries':[entry('/Other/Track.mp3')],'has_more':False}]
        for changes in ({'size':True},{'size':-1},{'id':''},{'rev':None},
                        {'is_downloadable':'false'},{'path_lower':'/music/../track.mp3'},
                        {'path_lower':'/music//track.mp3'},{'path_lower':'/music/track.mp3/'},
                        {'path_lower':'/music/track.mp3','path_display':'/Music/Other.mp3'}):
            invalid.append({'entries':[{**entry(),**changes}],'has_more':False})
        for result in invalid:
            with self.subTest(result=result),self.assertRaises(ValueError):
                self.inventory([result])

    def test_duplicate_case_unicode_identity_and_cursor_are_rejected(self):
        pairs=[(entry(),entry('/Music/Album/TRACK.MP3','id:other')),
               (entry('/Music/Caf\u00e9.mp3'),entry('/Music/Cafe\u0301.mp3','id:other')),
               (entry(),entry('/Music/Moved.mp3'))]
        for first,second in pairs:
            with self.subTest(first=first),self.assertRaises(ValueError):
                self.inventory([{'entries':[first],'has_more':True,'cursor':'cursor'},
                                {'entries':[second],'has_more':False}])
        with self.assertRaisesRegex(ValueError,'cursor'):
            self.inventory([{'entries':[],'has_more':True,'cursor':'same'},
                            {'entries':[],'has_more':True,'cursor':'same'}])

    def test_inventory_coverage_distinguishes_completed_listing_and_indexable_paths(self):
        folder={'.tag':'folder','id':'id:album','path_lower':'/music/album','path_display':'/Music/Album'}
        values,complete=self.inventory([{'entries':[folder,entry()], 'has_more':True,'cursor':'next'},
                                       {'entries':[entry('/Music/literal\\name.mp3','id:unsupported')],'has_more':False}])
        self.assertFalse(complete)
        self.assertEqual(values.coverage(),{'entries_listed':3,'files_listed':2,'files_indexed':1,
            'folders_listed':1,'pages_read':2,'listing_complete':True,'incomplete_reasons':['unsupported_paths'],
            'entry_limit':files.MAX_ENTRIES,'page_limit':files.MAX_PAGES,'unsupported_examples':['/Music/literal\\name.mp3'],'unsupported_names_skipped':0})
        self.connection.download.assert_not_called()

    def test_inventory_limits_report_actual_bounded_coverage_and_reason(self):
        page={'entries':[entry(),entry('/Music/Other.mp3','id:other')],'has_more':False}
        with patch.object(files,'MAX_ENTRIES',1):values,complete=self.inventory([page])
        self.assertFalse(complete);coverage=values.coverage()
        self.assertEqual(coverage['incomplete_reasons'],['entry_limit'])
        self.assertFalse(coverage['listing_complete']);self.assertEqual(coverage['entries_listed'],1)
        self.assertEqual(coverage['files_indexed'],1);self.assertEqual(coverage['entry_limit'],1)
        with patch.object(files,'MAX_PAGES',1):
            values,complete=self.inventory([{'entries':[entry()],'has_more':True,'cursor':'more'}])
        self.assertFalse(complete);coverage=values.coverage()
        self.assertEqual(coverage['incomplete_reasons'],['page_limit'])
        self.assertFalse(coverage['listing_complete']);self.assertEqual(coverage['pages_read'],1)
        self.assertEqual(coverage['page_limit'],1)
        self.connection.download.assert_not_called()

    def test_targeted_inventory_shares_the_page_budget_and_indexes_only_requested_paths(self):
        target = '/Music/contents_001/Album/Track.wav'
        another = '/Music/contents_002/Album/Absent.wav'
        others = '/Music/contents_001/Album/Other.wav'
        page = {'entries': [entry(target), entry(others, 'id:unrelated')], 'has_more': False}
        provider = self.connection.rpc
        provider.side_effect = [page, DropboxError('Synthetic folder absent', status=409, tag='not_found')]

        with patch.object(files, 'MAX_PAGES', 1):
            values, complete = files.inventory(self.connection, self.mapping, lambda *_: None, targets=[target, another])
        self.assertFalse(complete)
        self.assertEqual(list(values), [target.lower()])
        self.assertEqual(values.coverage()['incomplete_reasons'], ['page_limit'])
        self.assertEqual(values.coverage()['entries_listed'], 2)
        self.assertEqual(values.coverage()['files_indexed'], 1)
        self.assertEqual([call.args[1]['path'] for call in provider.call_args_list], ['/Music/contents_001'])

        provider.reset_mock()
        provider.side_effect = [page, DropboxError('Synthetic folder absent', status=409, tag='not_found')]
        values, complete = files.inventory(self.connection, self.mapping, lambda *_: None, targets=[target, another])
        self.assertTrue(complete)
        self.assertEqual(list(values), [target.lower()])
        self.assertEqual([call.args[1]['path'] for call in provider.call_args_list],
                         ['/Music/contents_001', '/Music/contents_002'])
        self.connection.download.assert_not_called()

    def test_native_prefix_evidence_requires_one_consistent_complete_hypothesis(self):
        track={'current_path':'/contents_001/Album/Track.mp3'}
        kept=entry('/Music/contents_001/Album/Track.mp3')
        stripped=entry('/Music/Album/Track.mp3','id:stripped')
        missing=DropboxError(status=409,tag='not_found')
        cases=[([kept,stripped],None,'unverified',2),
               ([kept,{**stripped,'path_display':'/Other/Track.mp3'}],None,'unverified',1),
               ([kept,DropboxError(status=429,tag='rate_limit')],None,'unverified',1),
               ([missing,missing],None,'not_found',0),
               ([missing,stripped],'/contents_001','matched',1)]
        for responses,prefix,status,matched in cases:
            with self.subTest(status=status,responses=responses):
                self.connection.rpc.reset_mock(side_effect=True)
                self.connection.rpc.side_effect=responses
                result=files.recorded_root_evidence(self.connection,[track],self.mapping,lambda *_:None)
                self.assertEqual(result,(prefix,{'status':status,'checked':2,'matched':matched}))
        self.connection.download.assert_not_called()

    def test_native_prefix_evidence_stops_after_the_first_provider_failure(self):
        tracks=[{'current_path':f'/contents_001/Album/Track {i}.mp3'} for i in range(5)]
        self.connection.rpc.side_effect=DropboxError(status=429,tag='rate_limit')
        progress=Mock()
        result=files.recorded_root_evidence(self.connection,tracks,self.mapping,progress)
        self.assertEqual(result,(None,{'status':'unverified','checked':1,'matched':0}))
        self.connection.rpc.assert_called_once()
        progress.assert_called_once()

    def test_scoped_recursive_listing_accepts_its_own_verified_folder_echo(self):
        scope = '/Music/contents_001'
        wanted = scope + '/Unknown artist/Unknown album/Noise (2).wav'
        folder = {'.tag': 'folder', 'id': 'id:contents', 'path_lower': scope.lower(), 'path_display': scope}
        child = entry(wanted, 'id:wanted')
        provider = self.connection.rpc
        provider.side_effect = [{'entries': [folder, child], 'has_more': False}, folder]

        values, complete = files.inventory(self.connection, self.mapping, lambda *_: None, targets=[wanted])
        self.assertTrue(complete)
        self.assertEqual(values, {wanted.lower(): child})
        self.assertEqual([call.args[0] for call in provider.call_args_list], ['files/list_folder', 'files/get_metadata'])
        self.assertTrue(provider.call_args_list[0].args[1]['recursive'])
        for call in provider.call_args_list:
            self.assertEqual(files.path_key(call.args[1]['path']), scope.lower())
            self.assertEqual(call.kwargs['path_root'], {'.tag': 'namespace_id', 'namespace_id': '101'})
        self.connection.download.assert_not_called()

    def test_scoped_recursive_listing_rejects_unverified_echoes_and_unrelated_paths(self):
        scope = '/Music/contents_001'
        wanted = scope + '/Album/Noise (2).wav'
        folder = {'.tag': 'folder', 'id': 'id:contents', 'path_lower': scope.lower(), 'path_display': scope}
        provider = self.connection.rpc
        provider.side_effect = [
            {'entries': [folder, entry(wanted, 'id:wanted')], 'has_more': False},
            {**folder, 'id': 'id:another-folder'},
        ]
        with self.assertRaises(ValueError):
            files.inventory(self.connection, self.mapping, lambda *_: None, targets=[wanted])
        self.assertEqual([call.args[0] for call in provider.call_args_list], ['files/list_folder', 'files/get_metadata'])

        provider.reset_mock()
        sibling = entry('/Music/contents_002/Album/Noise (2).wav', 'id:sibling')
        provider.side_effect = [{'entries': [sibling], 'has_more': False}]
        with self.assertRaisesRegex(ValueError, 'outside the selected folder'):
            files.inventory(self.connection, self.mapping, lambda *_: None, targets=[wanted])
        self.assertEqual([call.args[0] for call in provider.call_args_list], ['files/list_folder'])
        self.connection.download.assert_not_called()

    def test_downloadable_metadata_matches_positive_verified_audio_constraints(self):
        valid={**entry(),'content_hash':'a'*64}
        self.assertTrue(files.downloadable_metadata(valid,'/Music/Album/Track.mp3'))
        for update in ({'size':0},{'size':None},{'size':True},{'size':-1},{'size':8*1024**3+1},
                       {'content_hash':None},{'content_hash':'not-a-hash'},{'id':''},{'rev':''},
                       {'.tag':'folder'},{'is_downloadable':False},{'is_downloadable':None},
                       {'path_lower':'/music/other.mp3'}):
            with self.subTest(update=update):
                self.assertFalse(files.downloadable_metadata({**valid,**update},'/Music/Album/Track.mp3'))
        without_hash={key:value for key,value in valid.items() if key!='content_hash'}
        self.assertFalse(files.downloadable_metadata(without_hash))
        self.assertTrue(files.downloadable_metadata(without_hash,require_hash=False))
        self.assertFalse(files.downloadable_metadata({**valid,'content_hash':'not-a-hash'},require_hash=False))
        self.assertFalse(files.downloadable_metadata(None))
        self.connection.download.assert_not_called()

    def test_current_path_precedes_original_and_remote_paths_remain_canonical(self):
        current=self.music/'New.mp3';old=self.music/'Old.mp3'
        target=files.target({'current_path':str(current),'original_path':str(old)},self.mapping)
        self.assertEqual(target['remote_path'],'/Music/New.mp3')
        self.assertEqual(files.remote_path(''), '')
        self.assertEqual(files.remote_path('/'), '')
        for value in ('/Music//','//','/Music/../Other','/Music\\Other'):
            with self.subTest(value=value),self.assertRaises(ValueError):files.remote_path(value)

    def test_blank_and_slash_remote_folder_select_the_namespace_root(self):
        for root in ('','/'):
            with self.subTest(root=root),patch.object(files,'detected_roots',return_value=[{'root':str(self.dropbox)}]):
                mapped=files.mapping_record(self.connection,str(self.music),root)
                self.assertEqual(mapped['remote_root'],'')
                self.assertEqual(self.connection.rpc.call_args.args,('files/list_folder',{'path':'','limit':1,'recursive':False}))
                target=files.target({'current_path':str(self.music/'Track.mp3')},mapped)
                self.assertEqual(target['remote_path'],'/Track.mp3')
        with self.assertRaisesRegex(ValueError,'leave it blank'):
            files.remote_path('relative-folder')

    def test_unsupported_captured_reference_is_unmapped_without_hiding_bad_mapping(self):
        reference=str(self.music/'Album'/('x'*4096+'.mp3'))
        self.assertIsNone(files.target({'current_path':reference},self.mapping))
        mapped={**self.mapping,'provider':'dropbox','recorded_root':'/captured'}
        self.assertIsNone(files.target({'current_path':'/captured/literal\\name.mp3'},mapped))
        with self.assertRaisesRegex(ValueError,'Dropbox folder path'):
            files.target({'current_path':str(self.music/'Track.mp3')},{**self.mapping,'remote_root':'bad-root'})

    def test_unsupported_provider_paths_make_valid_inventory_partial(self):
        for path in ('/Music/literal\\name.mp3','/Music/control\x01name.mp3','/Music/'+'x'*4096+'.mp3'):
            with self.subTest(path=path):
                values,complete=self.inventory([{'entries':[entry(),entry(path,'id:unsupported')],'has_more':False}])
                self.assertFalse(complete);self.assertEqual(len(values),1)
                self.assertEqual(values.unsupported_paths,1)
                self.assertIn('/music/album/track.mp3',values)

    def test_unsupported_provider_names_do_not_relax_confinement_or_identity_checks(self):
        invalid=[entry('/Other/literal\\name.mp3'),entry('/Music/../literal\\name.mp3'),
                 entry('/Music//literal\\name.mp3'),
                 {**entry('/Music/literal\\name.mp3'),'path_display':'/Music/other\\name.mp3'}]
        for value in invalid:
            with self.subTest(value=value),self.assertRaises(ValueError) as caught:
                self.inventory([{'entries':[value],'has_more':False}])
            self.assertNotIn('Enter a Dropbox',str(caught.exception))
        duplicate=entry('/Music/literal\\name.mp3')
        for other in (entry('/Music/other\\name.mp3'),entry('/Music/LITERAL\\NAME.MP3','id:other')):
            with self.subTest(other=other),self.assertRaisesRegex(ValueError,'ambiguous'):
                self.inventory([{'entries':[duplicate,other],'has_more':False}])

    def test_unmapped_path_diagnostics_are_bounded_local_evidence_without_resolution_or_secrets(self):
        track={'current_path':r'C:\Old\Track.mp3','original_path':r'\\server\share\Track.mp3',
               'xml_location':'file://localhost/c:/Dropbox/Track.mp3'}
        mapping={**self.mapping,'recorded_root':'D:/Captured','account_id':'PRIVATE-ACCOUNT','access_token':'PRIVATE-TOKEN'}
        with patch.object(Path,'lstat',side_effect=AssertionError('Diagnostics probed a path')):
            result=files.path_diagnostics(track,mapping)
        self.assertEqual(result['recorded_paths'],track)
        self.assertEqual(result['mapping_recorded_root'],'D:/Captured')
        self.assertEqual(result['mapping_local_root'],self.mapping['local_root'])
        self.assertEqual(result['mapping_remote_root'],'/Music');self.assertEqual(result['namespace'],'101')
        self.assertEqual(result['truncated_fields'],[]);self.assertEqual(result['redacted_fields'],[])
        self.assertNotIn('PRIVATE-ACCOUNT',str(result));self.assertNotIn('PRIVATE-TOKEN',str(result))
        urls={'current_path':'https://account:PRIVATE-PASSWORD@example.invalid/song?token=PRIVATE-TOKEN',
              'original_path':'file://account:PRIVATE-PASSWORD@localhost/Music/Track.mp3',
              'xml_location':'file://localhost/Music/Track.mp3?token=PRIVATE-TOKEN'}
        result=files.path_diagnostics(urls,mapping)
        self.assertTrue(all(value is None for value in result['recorded_paths'].values()))
        self.assertEqual(len(result['redacted_fields']),3)
        self.assertNotIn('PRIVATE-PASSWORD',str(result));self.assertNotIn('PRIVATE-TOKEN',str(result))
        for prefix in (' ', '\t\n', '\x00 '):
            with self.subTest(prefix=repr(prefix)):
                result=files.path_diagnostics({'current_path':prefix+urls['current_path']},mapping)
                self.assertIsNone(result['recorded_paths']['current_path'])
                self.assertNotIn('PRIVATE-PASSWORD',str(result));self.assertNotIn('PRIVATE-TOKEN',str(result))
        for value in ('//account:PRIVATE-PASSWORD@example.invalid/song?token=PRIVATE-TOKEN',
                      '//example.invalid/song?token=PRIVATE-TOKEN'):
            with self.subTest(protocol_relative=value):
                result=files.path_diagnostics({'current_path':value},mapping)
                self.assertIsNone(result['recorded_paths']['current_path'])
                self.assertNotIn('PRIVATE-PASSWORD',str(result));self.assertNotIn('PRIVATE-TOKEN',str(result))
        unc='//server/share/Track.mp3'
        self.assertEqual(files.path_diagnostics({'current_path':unc},mapping)['recorded_paths']['current_path'],unc)
        ordinary='  C:/Captured/Track.mp3  '
        self.assertEqual(files.path_diagnostics({'current_path':ordinary},mapping)['recorded_paths']['current_path'],ordinary)
        result=files.path_diagnostics({'current_path':'/Music/'+'a'*5000},mapping)
        self.assertLessEqual(len(result['recorded_paths']['current_path']),4096)
        self.assertEqual(result['truncated_fields'],['recorded_paths.current_path'])
        root=files.path_diagnostics({},dict(mapping,remote_root=''))
        self.assertEqual(root['mapping_remote_root'],'')

    def test_failed_active_audio_mapping_never_falls_back_to_recorded_path(self):
        from audio_paths import validate
        track={'current_path':str(self.music/'Track.mp3')}
        # Persist the same normalized separators as the real mapping API on
        # Windows as well as POSIX, then simulate replacement of that volume.
        failed=validate([{'recorded_root':str(self.music),'local_root':str(self.music)}],[self.root])
        failed[0]['inode']+=1
        self.assertIsNone(files.target(track,self.mapping,failed))


if __name__=='__main__':unittest.main()

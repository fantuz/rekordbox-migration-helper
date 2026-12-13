"""Guided attachment integrity with real routes/store and invented providers."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import time
import unittest
from unittest.mock import Mock,patch

from flask import Flask,jsonify
import audio_paths
import cloud_attachments
import cloud_setup
import dropbox_files
import google_drive_files
from dropbox_http import DropboxError
from workbench_store import Store


class CloudSetupTests(unittest.TestCase):
    def setUp(self):
        temporary=TemporaryDirectory();self.addCleanup(temporary.cleanup)
        self.root=Path(temporary.name).resolve();self.data=self.root/'work'
        self.cache=self.root/'Selected downloads';(self.cache/'Album').mkdir(parents=True)
        self.google_cache=self.root/'Google downloads';(self.google_cache/'Album').mkdir(parents=True)
        self.saved=Store(self.data/'workbench-sidecar.sqlite3')
        self.snapshot=self.saved.save_snapshot({'scope_key':'invented:cloud-gate','tracks':[
            {'id':'d','title':'Invented Dropbox track','current_path':'D:/OldDropbox/Music/Album/Track.mp3','size':12},
            {'id':'g','title':'Invented Google track','current_path':'E:/OldDrive/Music/Album/Google.mp3','size':20}],
            'playlists':[]},'Invented cloud collection')
        self.source='snapshot:'+self.snapshot['id'];self.before=deepcopy(self.saved.snapshot(self.snapshot['id']))
        self.app=Flask(__name__);self.app.testing=False
        self.app.register_error_handler(ValueError,lambda error:(jsonify(error=str(error)),400))
        self.owner=SimpleNamespace(DATA=self.data,app=self.app)
        self.results={};self.job=0
        def launch(work,_message,**kwargs):
            self.job+=1;job='invented-'+str(self.job)
            self.results[job]=work(lambda *_:None)
            return job
        self.owner.launch=launch
        self.states={p:{'configured':True,'connected':True,'connection_id':p+'-connection',
            'account':{'account_id':p+'-account','display_name':'Invented account','root_namespace_id':'101'}}
            for p in cloud_setup.PROVIDERS}
        self.clients={p:SimpleNamespace(status=Mock(side_effect=lambda name=p:deepcopy(self.states[name])),rpc=Mock())
                      for p in cloud_setup.PROVIDERS}
        self.remote_folder='id:folder';self.dropbox_entries=[{'.tag':'file','id':'id:d','rev':'123abc','size':12,
            'path_display':'/Music/Album/Track.mp3','path_lower':'/music/album/track.mp3'}]
        def rpc(route,payload,**kwargs):
            if route=='files/get_metadata':return {'.tag':'folder','id':self.remote_folder}
            if route=='files/list_folder':return {'entries':deepcopy(self.dropbox_entries),'has_more':False}
            raise AssertionError(route)
        self.clients['dropbox'].rpc.side_effect=rpc
        self.google_entries={'Album/Google.mp3':{'id':'g1','size':'20'}}
        def google_mapping(client,local_root,folder,*,owner,sync_mode,recorded_root):
            return {**cloud_attachments.local_mapping(owner,local_root,'google_drive',sync_mode,recorded_root),
                    'remote_root':folder,'remote_folder_id':folder,'account_id':client.status()['account']['account_id']}
        def google_validate(client,mapping):
            if mapping['account_id']!=client.status()['account']['account_id']:raise ValueError('Account changed')
            cloud_attachments.validate_local(mapping);return client.status()
        def lookup(entries,path):
            return (entries.get(path),'present' if entries.get(path) else 'ambiguous' if path in entries else 'not_found')
        def google_inventory(*_,targets=None):
            if targets is None:return deepcopy(self.google_entries),True
            expected=set(targets)
            return {key:deepcopy(entry) for key,entry in self.google_entries.items() if key in expected},bool(expected)
        self.google=SimpleNamespace(mapping_record=google_mapping,validate_mapping=google_validate,
            target=google_drive_files.target,map_targets=google_drive_files.map_targets,
            recommend_recorded_root=google_drive_files.recommend_recorded_root,
            inventory=Mock(side_effect=google_inventory),lookup=lookup,
            _folder=lambda *_:{'id':'remote-google'})
        for target,value in [('cloud_attachments.allowed_roots',lambda _: [self.root]),
                             ('audio_paths.allowed_roots',lambda _: [self.root]),
                             ('cloud_attachments.provider_roots',lambda **_:[]),
                             ('cloud_setup.provider_roots',lambda **_:[]),
                             ('cloud_setup._provider',lambda _,p:(self.clients[p],dropbox_files if p=='dropbox' else self.google))]:
            stub=patch(target,value);stub.start();self.addCleanup(stub.stop)
        original=cloud_setup._remote_identity
        stub=patch('cloud_setup._remote_identity',side_effect=lambda c,p,m: original(c,p,m) if p=='dropbox' else 'remote-google')
        stub.start();self.addCleanup(stub.stop)
        cloud_setup.register(self.owner);self.client=self.app.test_client()

    def post(self,path,**body):return self.client.post('/api/cloud-setup/'+path,json=body)

    def preview(self,provider='dropbox',**overrides):
        value={'provider':provider,'source':self.source,'arrangement':'personal' if provider=='dropbox' else 'own_google',
               'sync_mode':'selected','local_root':str(self.cache if provider=='dropbox' else self.google_cache),
               'recorded_root':'D:/OldDropbox/Music' if provider=='dropbox' else 'E:/OldDrive/Music',
               'remote_root':'/Music','remote_folder_id':'remote-google',**overrides}
        response=self.post('preview',**value)
        self.assertEqual(response.status_code,200,response.json)
        return self.results[response.json['job']]

    def attach(self,preview,**fields):
        return self.post('attach',preview_token=preview['preview_token'],confirm=True,**fields)

    def mock_dropbox_audio_metadata(self):
        provider=self.clients['dropbox'].rpc
        original=provider.side_effect
        def rpc(route,payload,**kwargs):
            if route=='files/get_metadata' and payload['path']!='/Music':
                expected=payload['path'].lower()
                for entry in self.dropbox_entries:
                    if entry['path_lower']==expected:return deepcopy(entry)
                raise DropboxError(status=409,tag='not_found')
            return original(route,payload,**kwargs)
        provider.side_effect=rpc
        return provider

    def test_preview_stays_attachable_while_the_person_reviews_it(self):
        # A large review takes minutes to read; 1.6.1 refused an attach 24 minutes after its preview.
        import time as clock
        result=self.preview()
        self.assertTrue(result['attachable'])
        self.assertEqual(result['expires_in'],1800)
        started=clock.monotonic()
        with patch.object(cloud_setup.time,'monotonic',lambda:started+25*60):
            response=self.attach(result)
        self.assertEqual(response.status_code,200,response.json)

    def test_preview_older_than_thirty_minutes_is_refused(self):
        import time as clock
        result=self.preview()
        started=clock.monotonic()
        with patch.object(cloud_setup.time,'monotonic',lambda:started+31*60):
            response=self.attach(result)
        self.assertEqual(response.status_code,400)
        self.assertEqual(response.json['error'],'The attachment preview expired. Preview the folders again.')

    def test_selected_cache_outside_desktop_root_preview_does_not_attach_or_read_audio(self):
        with patch.object(Path,'open',side_effect=AssertionError('Audio opened')):
            result=self.preview()
        self.assertTrue(result['attachable']);self.assertEqual(result['matched'],1)
        self.assertEqual(result['unmapped'],1);self.assertFalse(result['content_verified'])
        self.assertIsNone(self.saved.setting('dropbox_mapping'))
        self.assertEqual(audio_paths.mappings_for(self.saved,self.before),[])
        response=self.attach(result)
        self.assertEqual(response.status_code,200,response.json)
        mapping=self.saved.setting('dropbox_mapping')
        self.assertEqual(Path(mapping['local_root']),self.cache);self.assertEqual(mapping['source'],self.source)
        self.assertEqual(len(audio_paths.mappings_for(self.saved,self.before)),1)
        self.assertEqual(self.saved.snapshot(self.snapshot['id']),self.before)
        self.assertEqual(self.attach(result).status_code,400)

    def test_zero_match_and_google_ambiguity_hold_attachment(self):
        self.dropbox_entries=[];result=self.preview()
        self.assertFalse(result['attachable']);self.assertIsNone(result['preview_token'])
        self.google_entries={'Album/Google.mp3':None};result=self.preview('google_drive')
        self.assertFalse(result['attachable']);self.assertEqual(result['ambiguous'],1)
        self.assertIsNone(self.saved.setting('google_drive_mapping'))

    def test_google_preview_without_mapped_paths_skips_remote_listing(self):
        tracks = [{'id': 'track', 'current_path': '/contents_123456/Album/Track.wav'}]
        saved = self.saved.save_snapshot({'scope_key': 'invented:drive-contents', 'tracks': tracks,
                                          'playlists': []}, 'Drive native-style references')
        connection = self.clients['google_drive']
        connection.rpc.return_value = {'id': 'remote-google', 'name': 'Music',
                                       'mimeType': google_drive_files.FOLDER_MIME, 'trashed': False}
        with patch('cloud_setup._provider', return_value=(connection, google_drive_files)):
            preview = self.preview('google_drive', source='snapshot:' + saved['id'], recorded_root='')
        self.assertEqual(preview['counts'], dict(matched=0, unmapped=1, ambiguous=0, not_found=0, unverified=0))
        self.assertFalse(preview['complete'])
        self.assertFalse(preview['attachable'])
        self.assertIsNone(preview['preview_token'])
        self.assertEqual(preview['recommended_recorded_root'], '/')
        self.assertIsNone(self.saved.setting('google_drive_mapping'))
        self.assertTrue(all(call.args[0] == 'files/get' for call in connection.rpc.call_args_list))

    def test_google_preview_requires_an_explicit_folder_before_any_provider_requests(self):
        connection = self.clients['google_drive']
        connection.rpc.return_value = {'id': 'drive-root', 'name': 'My Drive',
                                       'mimeType': google_drive_files.FOLDER_MIME, 'trashed': False}
        with patch('cloud_setup._provider', return_value=(connection, google_drive_files)):
            response = self.post('preview', provider='google_drive', source=self.source,
                                 local_root=str(self.google_cache), recorded_root='E:/OldDrive/Music',
                                 remote_folder_id='')
        self.assertEqual(response.status_code, 400, response.json)
        connection.rpc.assert_not_called()
        self.assertTrue(self.preview('google_drive', remote_folder_id='root')['attachable'])

    def test_windows_share_recorded_library_folder_is_refused_before_provider_requests(self):
        for value in ('//NAS/Music','\\\\NAS\\Music','file://NAS/Music'):
            with self.subTest(value=value):
                self.clients['dropbox'].rpc.reset_mock()
                response=self.post('preview',provider='dropbox',source=self.source,arrangement='personal',
                                   sync_mode='selected',local_root=str(self.cache),recorded_root=value,remote_root='/Music')
                self.assertEqual(response.status_code,400,response.json)
                self.assertIn('Audio folders',response.json['error'])
                self.clients['dropbox'].rpc.assert_not_called()
        self.assertIsNone(self.saved.setting('dropbox_mapping'))
        self.assertEqual(audio_paths.mappings_for(self.saved,self.before),[])

    def test_account_and_folder_identity_changes_invalidate_preview(self):
        result=self.preview();self.states['dropbox']['connection_id']='new-account-session'
        self.assertEqual(self.attach(result).status_code,400)
        self.states['dropbox']['connection_id']='dropbox-connection'
        result=self.preview();self.remote_folder='id:replacement'
        self.assertEqual(self.attach(result).status_code,400)
        self.assertIsNone(self.saved.setting('dropbox_mapping'))

    def test_local_folder_replacement_invalidates_preview(self):
        result=self.preview();self.cache.rename(self.root/'Old downloads');self.cache.mkdir()
        self.assertEqual(self.attach(result).status_code,400)
        self.assertIsNone(self.saved.setting('dropbox_mapping'))

    def test_changed_audio_mapping_or_source_invalidates_preview(self):
        result=self.preview()
        self.saved.set_setting('audio_paths:'+self.before['scope_key'],[{'recorded_root':'X:/Other','local_root':str(self.cache),'device':0,'inode':0}])
        self.assertEqual(self.attach(result).status_code,400)
        self.saved.set_setting('audio_paths:'+self.before['scope_key'],[])
        result=self.preview()
        with self.saved.connection() as db:db.execute('DELETE FROM snapshots WHERE id=?',(self.snapshot['id'],))
        self.assertEqual(self.attach(result).status_code,400)

    def test_preview_expiry_and_literal_consent(self):
        result=self.preview()
        denied=self.post('attach',preview_token=result['preview_token'],confirm='true')
        self.assertEqual(denied.status_code,400)
        with patch('cloud_setup.time.monotonic',return_value=time.monotonic()+cloud_setup.PREVIEW_SECONDS+1):
            self.assertEqual(self.attach(result).status_code,400)

    def test_both_providers_coexist_and_detach_preserves_other_account_and_files(self):
        self.assertEqual(self.attach(self.preview()).status_code,200)
        self.assertEqual(self.attach(self.preview('google_drive')).status_code,200)
        local=self.cache/'ordinary.txt';local.write_text('Invented local bytes')
        response=self.post('detach',provider='dropbox')
        self.assertEqual(response.status_code,200,response.json)
        self.assertIsNone(self.saved.setting('dropbox_mapping'))
        self.assertIsNotNone(self.saved.setting('google_drive_mapping'))
        self.assertTrue(self.states['dropbox']['connected']);self.assertTrue(self.states['google_drive']['connected'])
        self.assertEqual(local.read_text(),'Invented local bytes')
        self.assertEqual(len(audio_paths.mappings_for(self.saved,self.before)),2)

    def test_status_does_not_claim_a_folder_is_attached_to_another_collection(self):
        self.assertEqual(self.attach(self.preview()).status_code,200)
        first=self.client.get('/api/cloud-setup/status',query_string={'source':self.source}).json
        self.assertTrue(first['providers']['dropbox']['attachment_active'])
        other=self.saved.save_snapshot({'scope_key':'invented:other-collection','tracks':[],
                                        'playlists':[]},'Another collection')
        self.clients['dropbox'].rpc.reset_mock()
        result=self.client.get('/api/cloud-setup/status',query_string={'source':'snapshot:'+other['id']}).json
        self.assertFalse(result['providers']['dropbox']['attachment_active'])
        self.assertIsNone(result['providers']['dropbox']['mapping'])
        self.assertEqual(result['attachments']['dropbox']['source'],self.source)
        self.clients['dropbox'].rpc.assert_not_called()

        legacy=self.saved.setting('dropbox_mapping');legacy.pop('source')
        self.saved.set_setting('dropbox_mapping',legacy)
        result=self.client.get('/api/cloud-setup/status',query_string={'source':self.source}).json
        self.assertFalse(result['providers']['dropbox']['attachment_active'])

    def test_host_platform_is_coarse_context_and_never_changes_folder_authorization(self):
        for name,expected in (('Windows','windows'),('Darwin','mac'),('Linux','linux'),('Plan9 private-host-marker','unknown')):
            with self.subTest(platform=name),patch('cloud_setup.platform.system',return_value=name):
                response=self.client.get('/api/cloud-setup/status',query_string={'source':self.source})
                self.assertEqual(response.status_code,200,response.json)
                self.assertEqual(response.json['host_platform'],expected)
                self.assertNotIn('private-host-marker',str(response.json))
        for client in self.clients.values():client.rpc.assert_not_called()
        # A browser/host hint cannot grant access to a different physical folder.
        with patch('cloud_setup.platform.system',return_value='Windows'):
            refused=self.post('preview',provider='dropbox',source=self.source,arrangement='personal',
                sync_mode='selected',local_root='C:/UNAPPROVED-CLOUD-FOLDER',remote_root='/Music')
        self.assertEqual(refused.status_code,400,refused.json)
        for client in self.clients.values():client.rpc.assert_not_called()

    def test_status_is_local_only_and_does_not_call_remote_provider(self):
        response=self.client.get('/api/cloud-setup/status',query_string={'source':self.source})
        self.assertEqual(response.status_code,200,response.json)
        for client in self.clients.values():client.rpc.assert_not_called()
        foreign=self.client.get('/api/cloud-setup/status',environ_overrides={'REMOTE_ADDR':'192.0.2.10'})
        self.assertEqual(foreign.status_code,400)

    def test_refresh_reuses_path_summary_and_reads_current_account_and_settings(self):
        query={'source':self.source}
        with patch('cloud_setup.resolve',wraps=cloud_setup.resolve) as read_source:
            first=self.client.get('/api/cloud-setup/status',query_string=query).get_json()
            self.states['dropbox']['connected']=False
            cloud_setup.callback_errors(self.app,'dropbox')[str(self.data)]='Authorization cancelled'
            self.saved.set_setting('cloud_default_upload:'+self.before['scope_key'],'google_drive')
            second=self.client.get('/api/cloud-setup/status',query_string=query).get_json()
            read_source.assert_called_once_with(self.owner,self.source)
            self.assertEqual(second['source']['suggestions'],first['source']['suggestions'])
            self.assertEqual(second['source']['default_upload'],'google_drive')
            self.assertFalse(second['providers']['dropbox']['connected'])
            self.assertEqual(second['providers']['dropbox']['authorization_error'],'Authorization cancelled')
            self.assertIsNone(second['providers']['google_drive']['authorization_error'])
            # Discovering a configured root changes the evidence for the same snapshot.
            roots=[{'kind':'dropbox','root':'D:/OldDropbox/Music','provider_verified':True,'availability':'available'}]
            with patch('cloud_setup.provider_roots',return_value=roots):
                updated=self.client.get('/api/cloud-setup/status',query_string=query).get_json()
            self.assertTrue(any(row['evidence']=='provider_configuration' for row in updated['source']['suggestions']))
            self.assertEqual(read_source.call_count,2)
            with self.saved.connection() as db:
                db.execute('DELETE FROM snapshots WHERE id=?',(self.snapshot['id'],))
            self.assertEqual(self.client.get('/api/cloud-setup/status',query_string=query).status_code,400)
            self.assertEqual(read_source.call_count,2)
        for client in self.clients.values():client.rpc.assert_not_called()

    def test_google_all_mode_and_unconfined_local_folder_rejected(self):
        response=self.post('preview',provider='google_drive',source=self.source,sync_mode='all')
        self.assertEqual(response.status_code,400)
        response=self.post('preview',provider='dropbox',source=self.source,sync_mode='selected',
                           local_root=str(self.root.parent/'Unrelated'),remote_root='/Music')
        self.assertEqual(response.status_code,400)
        self.clients['dropbox'].rpc.assert_not_called()

    def test_metadata_size_warning_does_not_claim_content_identity(self):
        self.dropbox_entries[0]['size']=99
        result=self.preview()
        self.assertTrue(result['attachable']);self.assertEqual(len(result['metadata_warnings']),1)
        self.assertFalse(result['content_verified'])

    def test_other_provider_root_is_rejected_before_remote_calls_but_weak_hint_is_not(self):
        strong=[{'root':str(self.root),'kind':'dropbox','provider_verified':True},
                {'root':str(self.cache),'kind':'google_drive','provider_verified':True}]
        value={'provider':'dropbox','source':self.source,'sync_mode':'selected','local_root':str(self.cache),
               'recorded_root':'D:/OldDropbox/Music','remote_root':'/Music'}
        with patch('cloud_attachments.provider_roots',return_value=strong):
            response=self.post('preview',**value)
        self.assertEqual(response.status_code,400)
        self.clients['dropbox'].rpc.assert_not_called()
        self.assertIsNone(self.saved.setting('dropbox_mapping'))
        with patch('cloud_attachments.provider_roots',return_value=[{**strong[1],'provider_verified':False}]):
            result=self.preview()
        self.assertTrue(result['attachable'])

    def test_nested_other_provider_destination_is_held(self):
        roots=[{'root':str(self.cache/'Album'),'kind':'google_drive','provider_verified':True}]
        with patch('cloud_attachments.provider_roots',return_value=roots):
            result=self.preview()
        self.assertFalse(result['attachable']);self.assertEqual(result['matched'],0)

    def test_preview_examples_prioritize_matches_late_in_source(self):
        tracks=[{'id':str(i),'current_path':'Z:/Elsewhere/Absent'+str(i)+'.mp3'} for i in range(12)]
        tracks.append(self.before['tracks'][0])
        saved=self.saved.save_snapshot({'scope_key':'invented:late-match','tracks':tracks,'playlists':[]},'Late match')
        result=self.preview(source='snapshot:'+saved['id'])
        self.assertTrue(result['attachable']);self.assertEqual(result['examples'][0]['status'],'matched')
        self.assertEqual(result['examples'][0]['track_id'],'d')

    def test_dropbox_contents_preview_checks_recorded_prefix_before_listing(self):
        leaf = 'contents_123456'
        relative = leaf + '/Unknown artist/Unknown album/Noise (2).wav'
        captured = [
            {'id': 'present', 'current_path': '/' + relative, 'size': 12},
            {'id': 'absent', 'current_path': f'/{leaf}/Unknown artist/Unknown album/Absent.wav'},
        ]
        saved = self.saved.save_snapshot({'scope_key': 'invented:dropbox-contents', 'tracks': captured,
                                          'playlists': []}, 'Native-style cloud references')
        source = 'snapshot:' + saved['id']
        account = self.states['dropbox']['account']
        account.update(root_namespace_id='201', home_namespace_id='101', home_path='/Member')
        self.dropbox_entries = [{'.tag': 'file', 'id': 'id:contents-audio', 'rev': 'abc123', 'size': 12,
                                 'path_display': '/rekordbox/' + relative,
                                 'path_lower': '/rekordbox/' + relative.lower()}]
        provider = self.clients['dropbox'].rpc

        def recursive_paths():
            return [call.args[1]['path'] for call in provider.call_args_list
                    if call.args[0] == 'files/list_folder' and call.args[1]['recursive']]

        with patch('cloud_attachments.provider_roots', return_value=[
            {'root': str(self.root), 'kind': 'dropbox', 'provider_verified': True},
        ]):
            unmapped = self.preview(source=source, namespace='101', remote_root='/', recorded_root='')
            self.assertEqual(recursive_paths(), [])
            self.assertEqual(unmapped['counts'], dict(matched=0, unmapped=2, ambiguous=0, not_found=0, unverified=0))
            self.assertFalse(unmapped['complete'])
            self.assertFalse(unmapped['attachable'])
            self.assertIsNone(unmapped['preview_token'])
            self.assertEqual(unmapped['recommended_recorded_root'], '/')
            self.assertIn('recorded', unmapped['reason'].lower())
            self.assertNotIn('recorded_root', unmapped['mapping'])

            provider.reset_mock()
            matched = self.preview(source=source, namespace='101', remote_root='/rekordbox', recorded_root='/')
            self.assertEqual(recursive_paths(), [f'/rekordbox/{leaf}'])
            self.assertTrue(all(call.kwargs['path_root'] == {'.tag': 'namespace_id', 'namespace_id': '101'}
                                for call in provider.call_args_list))
            self.assertTrue(matched['complete'])
            self.assertTrue(matched['attachable'])
            self.assertEqual(matched['counts'], dict(matched=1, unmapped=0, ambiguous=0, not_found=1, unverified=0))
            self.assertEqual(matched['examples'][0]['remote_path'], '/rekordbox/' + relative)
            self.assertEqual(Path(matched['examples'][0]['local_path']), self.cache.joinpath(*relative.split('/')))
            self.assertEqual(matched['mapping']['remote_root'], '/rekordbox')
            self.assertIsNone(self.saved.setting('dropbox_mapping'))

    def test_dropbox_contents_folder_suggests_its_exact_recorded_prefix(self):
        leaf = 'contents_123456'
        track = {'id': 'track', 'current_path': f'/{leaf}/Album/Track.wav'}
        saved = self.saved.save_snapshot({'scope_key': 'invented:chosen-contents', 'tracks': [track], 'playlists': []},
                                         'Native-style contents folder')
        self.dropbox_entries = [{'.tag': 'file', 'id': 'id:contents-track', 'rev': 'abc123', 'size': 12,
                                 'path_lower': f'/rekordbox/{leaf}/album/track.wav'}]
        result = self.preview(source='snapshot:' + saved['id'], remote_root=f'/rekordbox/{leaf}', recorded_root='')
        self.assertFalse(any(call.args[0] == 'files/list_folder' and call.args[1]['recursive']
                             for call in self.clients['dropbox'].rpc.call_args_list))
        self.assertEqual(result['recommended_recorded_root'], '/' + leaf)
        self.assertEqual(result['unmapped'], 1)
        self.assertFalse(result['complete'])
        self.assertIsNone(result['preview_token'])

    def test_dropbox_verifies_a_prefix_using_tracks_after_the_sampler_rows(self):
        prefix='/contents_123456'
        tracks=[{'id':f'demo-{i}','current_path':f'{prefix}/unknownartist/unknownalbum/demo-{i}.wav'} for i in range(6)]
        self.dropbox_entries=[]
        for i in range(18):
            track=f'/Album/Cloud track {i}.mp3'
            tracks.append({'id':f'music-{i}','title':f'Cloud track {i}','current_path':prefix+track})
            self.dropbox_entries.append({'.tag':'file','id':f'id:music-{i}','rev':'abc123','size':12,
                                         'path_lower':('/Music'+track).lower()})
        saved=self.saved.save_snapshot({'scope_key':'invented:dropbox-prefix-sample','tracks':tracks,'playlists':[]},
                                       'Native references with leading sampler rows')
        source='snapshot:'+saved['id']
        provider=self.mock_dropbox_audio_metadata()
        result=self.preview(source=source,recorded_root='',namespace='808')
        self.assertEqual(result['unmapped'],24)
        self.assertTrue(any(row['track_id'].startswith('music-') and row['status']=='unmapped' for row in result['examples']))
        self.assertEqual(result['recommended_recorded_root'],prefix)
        self.assertEqual(result['recorded_root_evidence'],{'status':'matched','checked':12,'matched':4})
        self.assertIsNone(result['preview_token'])
        self.assertIsNone(self.saved.setting('dropbox_mapping'))
        self.assertTrue(all(call.args[0]=='files/get_metadata' and call.args[1]['path'].startswith('/Music') and
                            call.kwargs['path_root']=={'.tag':'namespace_id','namespace_id':'808'}
                            for call in provider.call_args_list))
        self.assertEqual(self.attach(result).status_code,400)

        matched=self.preview(source=source,recorded_root=result['recommended_recorded_root'],namespace='808')
        self.assertEqual(matched['matched'],18)
        self.assertTrue(matched['attachable'])
        self.assertEqual(self.attach(matched).status_code,200)

    def test_verified_root_attachment_only_maps_native_dropbox_references(self):
        relative='contents_123456/Album/Cloud.mp3'
        tracks=[{'id':'cloud','current_path':'/'+relative},
                {'id':'local','current_path':'/Users/Old/Other/Local.mp3'}]
        saved=self.saved.save_snapshot({'scope_key':'invented:dropbox-cloud-only-root','tracks':tracks,'playlists':[]},
                                       'Native cloud and unrelated local paths')
        source='snapshot:'+saved['id']
        self.dropbox_entries=[{'.tag':'file','id':'id:cloud','rev':'abc123','size':12,
                               'path_lower':('/Music/'+relative).lower()}]
        self.mock_dropbox_audio_metadata()
        result=self.preview(source=source,recorded_root='')
        self.assertEqual(result['recommended_recorded_root'],'/')
        self.assertEqual(result['recorded_root_evidence']['status'],'matched')
        result=self.preview(source=source,recorded_root='/',recorded_root_cloud_only=True)
        self.assertEqual(result['matched'],1)
        self.assertEqual(result['unmapped'],1)
        response=self.attach(result)
        self.assertEqual(response.status_code,200,response.json)
        self.assertFalse(response.json['audio_mapping_applied'])
        mapping=self.saved.setting('dropbox_mapping')
        self.assertIs(mapping['recorded_root_cloud_only'],True)
        self.assertEqual(audio_paths.mappings_for(self.saved,saved),[])
        self.assertIsNone(dropbox_files.target(tracks[1],mapping))
        self.assertEqual(dropbox_files.target(tracks[0],mapping)['remote_path'],'/Music/'+relative)


if __name__=='__main__':unittest.main()

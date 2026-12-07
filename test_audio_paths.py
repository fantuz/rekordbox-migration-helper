"""Mounted Windows audio is resolved locally without rewriting source metadata."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
import json
import os
import unittest

import app
from audio_paths import allowed_roots, inherit, mapping_reference, mappings_for, mapped_path, recorded, signature, validate
from enrichment_context import playable_collection
from file_health import recovery_references
from file_status_cache import inspect
from musicbrainz_pilot import create_batch, run_batch
from test_support import no_share_access
from track_playback import available_audio, inspect_audio
from workbench_store import Store


class MountedAudioTests(unittest.TestCase):
    def test_replaced_posix_mapping_does_not_fall_back_to_recorded_file(self):
        maps=validate([{'recorded_root':str(self.volume),'local_root':str(self.volume)}],[self.root])
        maps[0]['inode']=-1
        track={'current_path':str(self.audio)}
        self.assertEqual(inspect_audio(track,maps),('unverified',None))
        self.assertIsNone(available_audio(track,maps))

    def test_directory_index_is_reused_and_invalidated_when_entries_change(self):
        from audio_paths import _directory_index
        _directory_index.cache_clear()
        # A missing entry exercises the fallback index on case-insensitive
        # Windows/macOS volumes too; existing differently cased names may
        # resolve directly there, without needing the fallback cache.
        self.assertIsNotNone(mapped_path('D:/NEW.wav',self.maps))
        initial=_directory_index.cache_info()
        self.assertIsNotNone(mapped_path('D:/NEW.wav',self.maps))
        self.assertGreater(_directory_index.cache_info().hits,initial.hits)
        new=self.volume/'new.wav';new.write_bytes(b'fixture')
        self.assertTrue(mapped_path('D:/NEW.wav',self.maps).samefile(new))

    def setUp(self):
        temp=TemporaryDirectory();self.addCleanup(temp.cleanup);self.root=Path(temp.name)
        self.volume=self.root/'Mounted NTFS';self.volume.mkdir()
        music=self.volume/'Music 日本';music.mkdir()
        self.audio=music/'Café.wav';self.audio.write_bytes(b'RIFF synthetic availability fixture')
        self.track={'id':'1','title':'Café','artist':'DJ','genre':'House','duration':180,
                    'current_path':'D:/MUSIC 日本/CAFÉ.wav','xml_location':'file://localhost/D:/Music%20%E6%97%A5%E6%9C%AC/Caf%C3%A9.wav'}
        self.maps=validate([{'recorded_root':'D:/','local_root':str(self.volume)}], [self.root])
        self.store=Store(self.root/'workbench-sidecar.sqlite3')
        self.snapshot={'scope_key':'capture:'+'a'*32,'tracks':[self.track],'playlists':[]}
        self.sid=self.store.save_snapshot(self.snapshot,'Mounted collection')['id']
        self.snapshot=self.store.snapshot(self.sid)
        self.store.set_setting('audio_paths:'+self.snapshot['scope_key'],self.maps)

    def test_windows_drive_uri_case_unicode_and_cache_use_the_same_mapping(self):
        original=deepcopy(self.track)
        self.assertTrue(mapped_path(self.track['xml_location'],self.maps).samefile(self.audio))
        self.assertEqual(inspect_audio(self.track,self.maps)[0],'playable')
        self.assertTrue(available_audio(self.track,self.maps).samefile(self.audio))
        owner=SimpleNamespace(DATA=self.root)
        first,hits=inspect(owner,{'1':self.track},mappings=self.maps)
        self.assertEqual(first,{'1':'playable'});self.assertFalse(hits['1'])
        self.assertTrue(inspect(owner,{'1':self.track},mappings=self.maps)[1]['1'])
        changed=[{**self.maps[0],'inode':-1}]
        self.assertEqual(inspect(owner,{'1':self.track},mappings=changed)[0]['1'],'unverified')
        self.assertEqual(self.track,original)

    def test_traversal_network_paths_prefix_boundary_and_replaced_mount_are_rejected(self):
        for path in ('D:/Music/../secret.wav','file://other/D:/Music/a.wav','//server/share/a.wav',
                     'file://localhost/D:/Music/%2e%2e/secret.wav','D:/Music/a.wav:stream'):
            self.assertIsNone(mapped_path(path,self.maps),path)
        specific=validate([{'recorded_root':'D:/Music','local_root':str(self.volume)}], [self.root])
        self.assertIsNone(mapped_path('D:/Musical/a.wav',specific))
        changed=[{**self.maps[0],'device':-1}]
        self.assertIsNone(mapped_path(self.track['current_path'],changed))
        outside=self.root/'Outside';outside.mkdir();(outside/'outside.wav').write_bytes(b'a')
        try:(self.volume/'link').symlink_to(outside,target_is_directory=True)
        except OSError:return
        self.assertIsNone(mapped_path('D:/link/outside.wav',self.maps))

    def test_windows_share_locations_are_recorded_as_text(self):
        for value in ('//NAS/Music/Music 日本/Café.wav','\\\\NAS\\Music\\Music 日本\\Café.wav',
                      'file://localhost//NAS/Music/Music%20%E6%97%A5%E6%9C%AC/Caf%C3%A9.wav',
                      'file://NAS/Music/Music%20%E6%97%A5%E6%9C%AC/Caf%C3%A9.wav',
                      'file:////NAS/Music/Music 日本/Café.wav','//NAS/Music//./Music 日本/Café.wav'):
            with self.subTest(value=value):
                self.assertEqual(recorded(value),'//NAS/Music/Music 日本/Café.wav')
        for value in ('//NAS','//NAS/','\\\\NAS','///NAS/Music/a.wav','//NAS//Music/a.wav',
                      '//?/C:/Music/a.wav','\\\\?\\UNC\\NAS\\Music\\a.wav','//./C:/Music/a.wav','//../Music/a.wav',
                      '//NAS/Music/../a.wav','//NAS/C:/a.wav','//NAS/Music/a.wav:stream','//NA S/Music/a.wav',
                      'file://user@NAS/Music/a.wav','file://NAS:445/Music/a.wav','file://NAS//Music/a.wav',
                      'file://NAS','file://NAS/Music/a.wav?x','file://other/D:/Music/a.wav',
                      '//NAS/./Music/a.wav','file://NAS/./Music/a.wav'):
            with self.subTest(value=value):
                self.assertIsNone(recorded(value))

    def test_windows_share_recorded_root_maps_to_a_local_folder(self):
        for root in ('//NAS/Music','\\\\NAS\\Music\\','file://localhost//NAS/Music','file://NAS/Music'):
            with self.subTest(root=root):
                saved=validate([{'recorded_root':root,'local_root':str(self.volume)}],[self.root])
                self.assertEqual(saved[0]['recorded_root'],'//NAS/Music')
        maps=validate([{'recorded_root':'\\\\NAS\\Music','local_root':str(self.volume)}],[self.root])
        track={'id':'2','current_path':'//nas/MUSIC/Music 日本/CAFÉ.wav',
               'xml_location':'file://localhost//NAS/Music/Music%20%E6%97%A5%E6%9C%AC/Caf%C3%A9.wav'}
        with no_share_access():
            for field in ('current_path','xml_location'):
                self.assertTrue(mapped_path(track[field],maps).samefile(self.audio),field)
            self.assertEqual(inspect_audio(track,maps)[0],'playable')
            self.assertTrue(available_audio(track,maps).samefile(self.audio))
            owner=SimpleNamespace(DATA=self.root)
            self.assertEqual(inspect(owner,{'2':track},mappings=maps,refresh=True)[0],{'2':'playable'})
            reference=recovery_references(track,maps)[0]
            self.assertEqual(reference['recorded_root'],'//NAS/Music')
            self.assertEqual(reference['expected_path'],str(self.volume.resolve()/'Music 日本'/'CAFÉ.wav'))
            # Another share, a sibling prefix and an unmapped share are never opened.
            for value in ('//NAS/Musical/Music 日本/Café.wav','//OTHER/Music/Music 日本/Café.wav'):
                self.assertIsNone(mapped_path(value,maps),value)
                self.assertEqual(inspect_audio({'current_path':value},maps),('unverified',None))
            self.assertEqual(inspect_audio(track,self.maps),('unverified',None))
            # A POSIX root mapping does not reach into a share.
            posix=validate([{'recorded_root':'/','local_root':str(self.volume)}],[self.root])
            self.assertIsNone(mapped_path(track['current_path'],posix))
        with self.assertRaisesRegex(ValueError,'only one'):
            validate([{'recorded_root':'//NAS/Music','local_root':str(self.volume)},
                      {'recorded_root':'//nas/MUSIC/','local_root':str(self.root)}],[self.root])
        for root in ('//NAS','\\\\NAS\\','//?/C:/Music'):
            with self.subTest(root=root),self.assertRaisesRegex(ValueError,'absolute recorded folder'):
                validate([{'recorded_root':root,'local_root':str(self.volume)}],[self.root])

    def test_windows_share_is_still_refused_as_the_local_folder(self):
        with no_share_access():
            for local in ('//NAS/Music','\\\\NAS\\Music','file://NAS/Music','file://localhost//NAS/Music'):
                with self.subTest(local=local),self.assertRaises(ValueError):
                    validate([{'recorded_root':'//NAS/Music','local_root':local}],[self.root,Path('//NAS/Music')])

    def test_recorded_folder_matches_by_component_when_casefold_changes_length(self):
        # 'Straße' and 'STRASSE' are the same Windows name after casefold(),
        # but differ in length. The relative part must start after the whole
        # recorded folder, never inside a name (local/E/x/a.wav).
        local=self.root/'Strasse local';(local/'x').mkdir(parents=True);(local/'E'/'x').mkdir(parents=True)
        wanted=local/'x'/'a.wav';wanted.write_bytes(b'RIFF wanted');(local/'E'/'x'/'a.wav').write_bytes(b'RIFF other')
        (local/'a.wav').write_bytes(b'RIFF other')
        cases=(('D:/Straße','D:/STRASSE/x/a.wav'),('D:/STRASSE','D:/Straße/x/a.wav'),
               ('//NAS/Straße','//NAS/STRASSE/x/a.wav'),('//NAS/Music/Straße','\\\\nas\\music\\STRASSE\\x\\a.wav'),
               ('D:/SSSS','D:/ßß/x/a.wav'))
        with no_share_access():
            for root,value in cases:
                with self.subTest(root=root,value=value):
                    maps=validate([{'recorded_root':root,'local_root':str(local)}],[self.root])
                    self.assertEqual(mapping_reference(value,maps)[1],('x','a.wav'))
                    self.assertTrue(mapped_path(value,maps).samefile(wanted))
                    self.assertTrue(available_audio({'current_path':value},maps).samefile(wanted))
                    reference=recovery_references({'current_path':value},maps)[0]
                    self.assertEqual(reference['expected_path'],str(local.resolve()/'x'/'a.wav'))
            # A name that only shares a casefolded text prefix is still another folder.
            maps=validate([{'recorded_root':'D:/Straße','local_root':str(local)}],[self.root])
            for value in ('D:/STRASSEN/x/a.wav','D:/STRAS/SE/x/a.wav','D:/Straß/x/a.wav'):
                with self.subTest(value=value):
                    self.assertIsNone(mapping_reference(value,maps))
                    self.assertIsNone(mapped_path(value,maps))

    def test_api_suggests_maps_and_plays_a_windows_share_location(self):
        headers={'X-Workbench-Token':app.TOKEN}
        track={'id':'1','title':'Café','current_path':'\\\\NAS\\Music\\Music 日本\\Café.wav'}
        snapshot={'scope_key':'capture:'+'c'*32,'tracks':[track],'playlists':[]}
        sid=self.store.save_snapshot(snapshot,'Share collection')['id'];source='snapshot:'+sid
        mappings=[{'recorded_root':'//NAS/Music','local_root':str(self.volume)}]
        with patch.object(app,'DATA',self.root),patch.object(app,'tasks',{}),\
                patch('audio_paths.allowed_roots',return_value=[self.root]):
            client=app.app.test_client()
            info=client.get('/api/audio-paths',query_string={'source':source}).json
            self.assertEqual(info['recorded_roots'],['//NAS/Music'])
            with no_share_access():
                response=client.post('/api/audio-paths/preview',json={'source':source,'mappings':mappings},headers=headers)
                self.assertEqual(response.status_code,200,response.json)
                self.assertEqual(response.json['examples'][0]['status'],'playable')
                response=client.post('/api/audio-paths',json={'source':source,'revision':info['revision'],'mappings':mappings},headers=headers)
                self.assertEqual(response.status_code,200,response.json)
                self.assertEqual(response.json['mappings'][0]['recorded_root'],'//NAS/Music')
                with patch('track_playback.open_audio') as launch:
                    response=client.post('/api/playback/open',json={'snapshot':sid,'track_id':'1'},headers=headers)
                    self.assertEqual(response.status_code,200,response.json)
                    self.assertTrue(launch.call_args.args[0].samefile(self.audio))
            bad={'source':source,'mappings':[{'recorded_root':'//NAS/Music','local_root':'//NAS/Music'}]}
            self.assertEqual(client.post('/api/audio-paths/preview',json=bad,headers=headers).status_code,400)
        self.assertEqual(self.store.snapshot(sid)['tracks'][0],track)

    @unittest.skipIf(os.name=='nt','Case-sensitive directory ambiguity is a Linux/macOS fixture')
    def test_ambiguous_case_matches_are_held(self):
        (self.volume/'one.wav').write_bytes(b'a');(self.volume/'ONE.WAV').write_bytes(b'b')
        if len([p for p in self.volume.iterdir() if p.name.casefold()=='one.wav'])<2:self.skipTest('Case-insensitive volume')
        self.assertIsNone(mapped_path('D:/One.wav',self.maps))

    def test_musicbrainz_preview_worker_and_recapture_keep_mapping_scope(self):
        eligible,excluded=playable_collection(self.snapshot,False,lambda *_:None,self.maps)
        self.assertEqual(excluded,0);self.assertEqual(len(eligible['tracks']),1)
        eligible['audio_mapping_revision']=signature(self.maps)
        batch=create_batch(self.store,eligible)
        calls=[]
        def get(*args):calls.append(args);return {'recordings':[]}
        client=SimpleNamespace(requests=0,cache_hits=0,get=get)
        result=run_batch(self.store,batch['id'],client,lambda *_:None)
        self.assertEqual(result['status'],'complete');self.assertTrue(calls)
        inherit(self.store,self.snapshot['scope_key'],'capture:'+'b'*32)
        self.assertEqual(mappings_for(self.store,{'scope_key':'capture:'+'b'*32}),self.maps)
        self.assertEqual(self.store.snapshot(self.sid)['tracks'][0],self.track)

    def test_api_preview_save_playback_and_invalidation(self):
        headers={'X-Workbench-Token':app.TOKEN};source='snapshot:'+self.sid
        with patch.object(app,'DATA',self.root),patch.object(app,'tasks',{}):
            client=app.app.test_client()
            info=client.get('/api/audio-paths',query_string={'source':source}).json
            response=client.post('/api/audio-paths/preview',json={'source':source,'mappings':self.maps},headers=headers)
            self.assertEqual(response.status_code,200,response.json)
            self.assertEqual(response.json['examples'][0]['status'],'playable')
            with patch('track_playback.open_audio') as launch:
                response=client.post('/api/playback/open',json={'snapshot':self.sid,'track_id':'1'},headers=headers)
                self.assertEqual(response.status_code,200,response.json);launch.assert_called_once();self.assertTrue(launch.call_args.args[0].samefile(self.audio))
            with self.store.connection() as db:
                db.execute('INSERT INTO file_health_scans (source,total,done,checked_at,state) VALUES (?,?,?,?,?)',(source,1,1,1,'complete'))
                db.execute('INSERT INTO file_health_records (source,track_id,title,artist,genre,status,checked_at,search_text) VALUES (?,?,?,?,?,?,?,?)',(source,'1','Title','DJ','House','playable',1,'title'))
            response=client.post('/api/audio-paths',json={'source':source,'revision':info['revision'],'mappings':[]},headers=headers)
            self.assertEqual(response.status_code,200,response.json)
            with self.store.connection() as db:
                self.assertEqual(db.execute('SELECT count(*) FROM file_health_records').fetchone()[0],0)
            self.assertEqual(client.post('/api/audio-paths',json={'source':source,'revision':info['revision'],'mappings':[]},headers=headers).status_code,409)


    def test_root_boundary_rejects_prefix_siblings_and_link_escapes(self):
        allowed=self.root/'allowed';allowed.mkdir()
        nested=allowed/'Music';nested.mkdir()
        outside=self.root/'allowed-other';outside.mkdir()
        def check(path):return validate([{'recorded_root':'E:/','local_root':str(path)}],[allowed])
        self.assertEqual(Path(check(allowed)[0]['local_root']),allowed.resolve())
        self.assertEqual(Path(check(nested)[0]['local_root']),nested.resolve())
        self.assertEqual(Path(check(str(allowed)+os.sep)[0]['local_root']),allowed.resolve())
        for path in (outside,allowed/'..'/'allowed-other',self.root):
            with self.subTest(path=path),self.assertRaises(ValueError):check(path)
        try:(allowed/'escape').symlink_to(outside,target_is_directory=True)
        except OSError:return
        with self.assertRaises(ValueError):check(allowed/'escape')

    def test_mapping_api_cannot_expand_server_selected_roots(self):
        source='snapshot:'+self.sid;headers={'X-Workbench-Token':app.TOKEN}
        outside=self.root/'outside';outside.mkdir()
        with patch.object(app,'DATA',self.root),patch('audio_paths.allowed_roots',return_value=[self.volume]):
            client=app.app.test_client()
            info=client.get('/api/audio-paths',query_string={'source':source}).json
            self.assertEqual(info['allowed_roots'],[str(self.volume)])
            bad={'source':source,'revision':info['revision'],'allowed_roots':[str(outside)],
                 'mappings':[{'recorded_root':'E:/','local_root':str(outside)}]}
            for endpoint in ('/api/audio-paths/preview','/api/audio-paths'):
                response=client.post(endpoint,json=bad,headers=headers)
                self.assertEqual(response.status_code,400,response.json)
            self.assertEqual(self.store.setting('audio_paths:'+self.snapshot['scope_key']),self.maps)
            good={**bad,'mappings':self.maps}
            self.assertEqual(client.post('/api/audio-paths/preview',json=good,headers=headers).status_code,200)
            self.assertEqual(client.post('/api/audio-paths/preview',json=good).status_code,403)
            self.assertEqual(client.post('/api/audio-paths/preview',json=good,headers=headers,
                environ_overrides={'REMOTE_ADDR':'192.0.2.1'}).status_code,400)

    def test_audio_roots_are_host_discovery_or_process_configuration(self):
        home=self.root/'Home';home.mkdir();extra=self.root/'Custom';extra.mkdir()
        owner=SimpleNamespace(DATA=self.root/'Workspace')
        with patch('audio_paths.Path.home',return_value=home),patch('discovery.mounted_roots',
                return_value=[{'path':str(self.volume),'kind':'test mount'}]):
            with patch.dict(os.environ,{'LIBRARY_WORKBENCH_AUDIO_ROOTS':json.dumps([str(extra)])}):
                roots=allowed_roots(owner)
                self.assertEqual(set(roots),{home.resolve(),self.volume.resolve(),extra.resolve(),owner.DATA.resolve()})
            for invalid in ('not-json','{}','["relative"]','[42]'):
                with patch.dict(os.environ,{'LIBRARY_WORKBENCH_AUDIO_ROOTS':invalid}),self.assertRaises(ValueError):
                    allowed_roots(owner)

    def test_registered_provider_root_outside_home_can_be_selected_but_not_a_sibling(self):
        home=self.root/'Home';home.mkdir();cloud=self.root/'Registered stream';cloud.mkdir()
        outside=self.root/'Other folder';outside.mkdir()
        owner=SimpleNamespace(DATA=self.root/'Workspace')
        with patch('audio_paths.Path.home',return_value=home),patch('discovery.mounted_roots',return_value=[]),\
                patch('platform_paths.discover_cloud_roots',return_value=[{'root':str(cloud),'kind':'google_drive'}]),\
                patch.dict(os.environ,{'LIBRARY_WORKBENCH_AUDIO_ROOTS':''}):
            roots=allowed_roots(owner)
        selected=validate([{'recorded_root':'E:/Music','local_root':str(cloud)}],roots)[0]['local_root']
        self.assertTrue(Path(selected).samefile(cloud))
        with self.assertRaises(ValueError):
            validate([{'recorded_root':'E:/Music','local_root':str(outside)}],roots)


if __name__=='__main__':unittest.main()

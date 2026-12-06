from test_support import no_share_access,workspace_client
"""Playback boundaries are tested with synthetic files and mocked OS dispatch."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from types import SimpleNamespace
import os
import time

from track_playback import available_audio,recorded_path,open_audio,inspect_audio,playback_file_type
from file_status_cache import inspect as cached_inspect
from workbench_store import Store


class PlaybackTests(TestCase):
    def test_empty_file_is_unverified_and_cannot_be_launched(self):
        with TemporaryDirectory() as temp:
            path=Path(temp)/'empty.mp3';path.touch();track={'current_path':str(path)}
            self.assertEqual(inspect_audio(track),('unverified',None))
            self.assertIsNone(available_audio(track))

    def test_only_recorded_existing_audio_is_resolved_without_writes(self):
        with TemporaryDirectory() as temp:
            root=Path(temp);audio=root/'Café & remix.mp3';audio.write_bytes(b'synthetic')
            original={'current_path':str(root/'missing.mp3'),'original_path':audio.as_uri()}
            self.assertEqual(available_audio(original),audio.resolve())
            self.assertEqual(audio.read_bytes(),b'synthetic')
            for value in ['https://example.com/test.mp3','file://remote/music/a.mp3','file://[broken/a.mp3',str(root/'code.py'),'../track.mp3',str(audio)+'\0']:
                self.assertIsNone(recorded_path(value))
            self.assertIsNone(available_audio({'current_path':str(root/'missing.mp3')}))
            executable=root/'script.py';executable.write_text('raise Exception')
            link=root/'alias.mp3'
            try:link.symlink_to(executable)
            except OSError:return
            self.assertIsNone(available_audio({'current_path':str(link)}))

    def test_four_file_states_and_recorded_fallbacks(self):
        with TemporaryDirectory() as temp:
            root=Path(temp)
            audio=root/'present.mp3'
            audio.write_bytes(b'synthetic')
            missing=root/'absent.mp3'
            self.assertEqual(inspect_audio({'current_path':str(audio)})[0],'playable')
            self.assertEqual(inspect_audio({'current_path':str(missing)})[0],'missing')
            self.assertEqual(inspect_audio({'current_path':str(root/'not-mounted'/'song.mp3')})[0],'unverified')
            self.assertEqual(inspect_audio({'current_path':'C:\\\\elsewhere\\\\song.mp3'})[0],'unverified' if os.name!='nt' else 'unverified')
            self.assertEqual(inspect_audio({})[0],'unverified')
            self.assertEqual(inspect_audio({'current_path':str(missing),'original_path':str(audio)})[0],'playable')
            # A permissions error takes precedence over a missing alternative.
            original_access=os.access
            with patch('track_playback.os.access',side_effect=lambda p,mode: False if str(p)==str(audio.resolve()) else original_access(p,mode)):
                self.assertEqual(inspect_audio({'current_path':str(audio)})[0],'inaccessible')

    def test_persistent_cache_freshness_refresh_and_path_privacy(self):
        with TemporaryDirectory() as temp:
            root=Path(temp)
            audio=root/'private - artist.mp3';audio.write_bytes(b'synthetic')
            owner=SimpleNamespace(DATA=root)
            tracks={'one':{'current_path':str(audio)},'two':{'current_path':str(audio)}}
            states,hits=cached_inspect(owner,tracks)
            self.assertEqual(states,{'one':'playable','two':'playable'})
            self.assertEqual(hits,{'one':False,'two':False})
            states,hits,evidence=cached_inspect(owner,tracks,details=True)
            self.assertTrue(all(hits.values()))
            self.assertEqual(evidence['one']['logical_size'],len(b'synthetic'))
            self.assertEqual(evidence['one']['observed_path'],str(audio.resolve()))
            self.assertEqual(evidence['one']['modified_at'],audio.stat().st_mtime)
            with Store(root/'workbench-sidecar.sqlite3').connection() as db:
                rows=db.execute('SELECT key,status,checked_at,evidence FROM file_status_cache').fetchall()
                self.assertEqual(len(rows),1)
                self.assertNotIn(str(audio),str(tuple(rows[0])))
                self.assertNotIn(audio.name,rows[0]['evidence'])
            audio.unlink()
            self.assertEqual(cached_inspect(owner,tracks)[0]['one'],'playable')  # cached, advisory only
            self.assertEqual(cached_inspect(owner,tracks,refresh=True)[0]['one'],'missing')
            with Store(root/'workbench-sidecar.sqlite3').connection() as db:
                db.execute('UPDATE file_status_cache SET checked_at=0')
            self.assertEqual(cached_inspect(owner,tracks)[0]['one'],'missing')
            self.assertEqual(cached_inspect(owner,{'none':{}})[0]['none'],'unverified')

    def test_os_dispatch_uses_argument_array_and_reaps_children(self):
        path=Path('/music/$(not a command); remix.mp3')
        for platform,command in [('darwin',['/usr/bin/open',str(path)]),('linux',['xdg-open',str(path)])]:
            with patch('track_playback.sys.platform',platform),patch('track_playback.subprocess.Popen') as launch:
                launch.return_value.wait.return_value=0
                open_audio(path);self.assertEqual(launch.call_args.args[0],command)
                self.assertNotIn('shell',launch.call_args.kwargs)
        with patch('track_playback.sys.platform','win32'),patch('track_playback.os.startfile',create=True) as launch:
            open_audio(path);launch.assert_called_once_with(str(path),'open')
        with patch('track_playback.sys.platform','linux'),patch('track_playback.subprocess.Popen') as launch:
            launch.return_value.wait.return_value=1
            with self.assertRaises(ValueError):open_audio(path)

    def test_api_uses_snapshot_identity_and_requires_local_token(self):
        import app
        with TemporaryDirectory() as temp,patch.object(app,'DATA',Path(temp)):
            audio=Path(temp)/'synthetic.mp3';audio.write_bytes(b'fixture')
            saved=Store(Path(temp)/'workbench-sidecar.sqlite3')
            sid=saved.save_snapshot({'scope_key':'synthetic','tracks':[{'id':'a','current_path':str(audio)}]},'Synthetic')['id']
            before=saved.snapshot(sid);client=workspace_client(app);headers={'X-Workbench-Token':app.TOKEN}
            data={'snapshot':sid,'track_id':'a'}
            self.assertEqual(client.post('/api/playback/open',json=data).status_code,403)
            with patch('track_playback.open_audio') as launch:
                self.assertEqual(client.post('/api/playback/open',json=data,headers=headers,environ_overrides={'REMOTE_ADDR':'192.0.2.1'}).status_code,400)
                self.assertEqual(client.post('/api/playback/open',json={**data,'track_id':'missing','path':str(audio)},headers=headers).status_code,400)
                launch.assert_not_called()
                result=client.post('/api/playback/open',json=data,headers=headers)
                self.assertEqual(result.status_code,200,result.json);launch.assert_called_once_with(audio.resolve())
            evidence=client.post('/api/playback/availability',json={'snapshot':sid,'track_ids':['a','missing']},headers=headers).json
            self.assertEqual(evidence['tracks'],{'a':True,'missing':False})
            self.assertEqual(evidence['statuses'],{'a':'playable','missing':'unverified'})
            self.assertEqual(evidence['fresh_for_ms'],{'a':60_000,'missing':0})
            self.assertEqual(evidence['evidence']['a']['logical_size'],len(b'fixture'))
            self.assertEqual(evidence['evidence']['a']['observed_path'],str(audio.resolve()))
            self.assertNotIn('missing',evidence['evidence'])
            audio.unlink()
            # A cached positive must never authorize a launch, and callers may
            # request new evidence after storage or path changes.
            refreshed=client.post('/api/playback/availability',json={'snapshot':sid,'track_ids':['a'],'refresh':True},headers=headers).json
            self.assertEqual(refreshed['statuses']['a'],'missing')
            self.assertFalse(refreshed['cached']['a'])
            self.assertNotIn('observed_path',refreshed['evidence']['a'])
            with saved.connection() as db:
                db.execute('UPDATE file_status_cache SET checked_at=?',(time.time()-60,))
            near_expiry=client.post('/api/playback/availability',json={'snapshot':sid,'track_ids':['a']},headers=headers).json
            self.assertEqual(near_expiry['statuses']['a'],'missing')
            self.assertTrue(near_expiry['cached']['a'])
            self.assertGreater(near_expiry['fresh_for_ms']['a'],0)
            self.assertLessEqual(near_expiry['fresh_for_ms']['a'],30_000)
            with patch('track_playback.open_audio') as launch:
                self.assertEqual(client.post('/api/playback/open',json=data,headers=headers).status_code,400);launch.assert_not_called()
            self.assertEqual(saved.snapshot(sid),before)

    def test_windows_share_is_opened_only_through_a_mapped_local_folder(self):
        from audio_paths import validate
        import app
        values=('//NAS/Music/Album/song.mp3','\\\\NAS\\Music\\Album\\song.mp3',
                'file://localhost//NAS/Music/Album/song.mp3','file://NAS/Music/Album/song.mp3')
        with TemporaryDirectory() as temp,patch.object(app,'DATA',Path(temp)):
            root=Path(temp);local=root/'Mounted share';(local/'Album').mkdir(parents=True)
            audio=local/'Album'/'Song.mp3';audio.write_bytes(b'synthetic')
            maps=validate([{'recorded_root':'//nas/music','local_root':str(local)}],[root])
            saved=Store(root/'workbench-sidecar.sqlite3')
            tracks=[{'id':str(i),'current_path':value} for i,value in enumerate(values)]
            sid=saved.save_snapshot({'scope_key':'share','tracks':tracks},'Share')['id']
            client=workspace_client(app);headers={'X-Workbench-Token':app.TOKEN}
            with no_share_access(),patch('track_playback.open_audio') as launch:
                for track in tracks:
                    with self.subTest(value=track['current_path']):
                        self.assertIsNone(recorded_path(track['current_path']))
                        self.assertEqual(inspect_audio(track),('unverified',None))
                        self.assertTrue(available_audio(track,maps).samefile(audio))
                response=client.post('/api/playback/open',json={'snapshot':sid,'track_id':'0'},headers=headers)
                self.assertEqual(response.status_code,400,response.json);launch.assert_not_called()
                saved.set_setting('audio_paths:share',maps)
                for track in tracks:
                    response=client.post('/api/playback/open',json={'snapshot':sid,'track_id':track['id']},headers=headers)
                    self.assertEqual(response.status_code,200,response.json)
                    self.assertTrue(launch.call_args.args[0].samefile(audio))
                self.assertEqual(launch.call_count,len(tracks))

    def test_file_type_is_read_from_recorded_text_and_must_agree(self):
        self.assertEqual(playback_file_type({'current_path':'/Music/Set/Intro.WMA'}),'.wma')
        self.assertEqual(playback_file_type({'xml_location':'file://localhost/Music/A%20b.alac'}),'.alac')
        self.assertEqual(playback_file_type({'current_path':'C:\\Music\\Edit.flac','original_path':'/Old/Edit.flac'}),'.flac')
        # Different recorded types leave the type unknown, unless the file found on disk decides.
        mixed={'current_path':'/Music/Converted.mp3','original_path':'/Music/Converted.wma'}
        self.assertIsNone(playback_file_type(mixed))
        self.assertEqual(playback_file_type(mixed,'/Music/Converted.mp3'),'.mp3')
        for track in ({},{'current_path':'/Music/notes.txt'},{'current_path':'/Music/.mp3/folder'},None):
            self.assertIsNone(playback_file_type(track))

    def test_availability_names_file_types_and_only_whether_ffmpeg_was_found(self):
        import app
        import ffmpeg_decoder
        with TemporaryDirectory() as temp,patch.object(app,'DATA',Path(temp)):
            folder=Path(temp)
            for name in ('windows.wma','tone.mp3'):(folder/name).write_bytes(b'synthetic')
            saved=Store(folder/'workbench-sidecar.sqlite3')
            sid=saved.save_snapshot({'scope_key':'synthetic','tracks':[
                {'id':'wma','current_path':str(folder/'windows.wma')},{'id':'mp3','current_path':str(folder/'tone.mp3')},
                {'id':'gone','current_path':str(folder/'gone.wma')}]},'Synthetic')['id']
            client=workspace_client(app);headers={'X-Workbench-Token':app.TOKEN}
            def availability(ids,found):
                tools=ffmpeg_decoder.Tools('/private/tools/ffmpeg','/private/tools/ffprobe',True) if found else None
                with patch('track_playback.ffmpeg_decoder.locate',return_value=tools) as locate:
                    response=client.post('/api/playback/availability',json={'snapshot':sid,'track_ids':ids},headers=headers)
                self.assertEqual(response.status_code,200,response.json)
                return response,locate
            response,_=availability(['wma','mp3','gone'],False)
            self.assertEqual(response.json['formats'],{'wma':'.wma','mp3':'.mp3'})
            self.assertIs(response.json['ffmpeg'],False)
            response,_=availability(['wma'],True)
            self.assertIs(response.json['ffmpeg'],True)
            self.assertNotIn('/private/tools',response.get_data(as_text=True))
            # Without a track found on this computer, FFmpeg is not looked for.
            response,locate=availability(['gone'],True)
            self.assertNotIn('formats',response.json);self.assertNotIn('ffmpeg',response.json)
            locate.assert_not_called()
            refused=client.post('/api/playback/availability',json={'snapshot':sid,'track_ids':['wma']},headers=headers,
                                environ_overrides={'REMOTE_ADDR':'192.0.2.1'})
            self.assertEqual(refused.status_code,400)

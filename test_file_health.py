from test_support import workspace_client
"""Private file-health index: scoped, opt-in, bounded, read-only and sortable."""
from pathlib import Path
from hashlib import sha256
import tempfile
import unittest
import wave
from unittest.mock import patch

import app as application
from file_status_cache import inspect as inspect_file_status
from onetagger_catalog_ids import save_catalog_ids
from task_control import OperationCancelled
from workbench_store import Store


class FileHealthTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup)
        self.root=Path(temp.name);self.data=self.root/'work'
        self.audio=self.root/'Synthetic Audio.mp3';self.audio.write_bytes(b'never touched')
        self.records=[
          {'id':'playable','title':'Z playable','artist':'DJ Beta','genre':'House','current_path':str(self.audio)},
          {'id':'missing','title':'A missing','artist':'DJ Alpha','genre':'Techno','current_path':str(self.root/'not-there.mp3')},
          {'id':'unknown','title':'M unknown','artist':'DJ Gamma','genre':'','current_path':None}]
        self.store=Store(self.data/'workbench-sidecar.sqlite3')
        saved=self.store.save_snapshot({'schema':1,'scope_key':'synthetic:file-health','tracks':self.records,
                                        'playlists':[],'capabilities':{}},'Synthetic status fixture')
        self.source='snapshot:'+saved['id']
        for name,value in [('DATA',self.data),('sessions',{}),('tasks',{}),('active',None)]:
            p=patch.object(application,name,value);p.start();self.addCleanup(p.stop)
        # Run explicit jobs synchronously; no external paths or real libraries.
        def execute(work,_message,*,local_only=False,**_kwargs):
            self.launched_local_only=local_only
            self.result=work(lambda *_:None)
            return 'synthetic-health-job'
        p=patch.object(application,'launch',execute);p.start();self.addCleanup(p.stop)
        self.client=workspace_client(application)
        self.headers={'X-Workbench-Token':application.TOKEN}

    def query(self,**kwargs):
        return self.client.get('/api/file-health',query_string={'source':self.source,**kwargs})

    def scan(self,**kwargs):
        return self.client.post('/api/file-health/scan',
            json={'source':self.source,**kwargs},headers=self.headers)

    def recovery(self, track_ids, **kwargs):
        return self.client.post('/api/file-health/recovery',
            json={'source': self.source, 'track_ids': track_ids, **kwargs}, headers=self.headers)

    def saved_recovery_mapping(self):
        from audio_paths import signature

        folder = self.root.resolve() / 'Mapped Music'
        album = folder / 'Album'
        album.mkdir(parents=True)
        audio = album / 'Synthetic Audio.mp3'
        audio.write_bytes(b'synthetic file')
        recorded_root = 'Q:/Old Library'
        recorded = recorded_root + '/Album/Synthetic Audio.mp3'
        size = audio.stat().st_size
        self.records = [
            {'id': 'match', 'title': 'Exact match', 'artist': 'DJ Alpha',
             'current_path': recorded, 'size': size},
            {'id': 'mismatch', 'title': 'Different bytes', 'artist': 'DJ Beta',
             'current_path': recorded, 'size_bytes': size + 1},
            {'id': 'unknown', 'title': 'Unknown size', 'artist': 'DJ Gamma',
             'current_path': recorded_root + '/Album/Missing.mp3'},
            {'id': 'unselected', 'title': 'Unselected', 'artist': 'DJ Delta',
             'current_path': recorded_root + '/Album/Unselected.mp3'},
        ]
        saved = self.store.save_snapshot({'schema': 1, 'scope_key': 'synthetic:recovery',
                                          'tracks': self.records, 'playlists': [], 'capabilities': {}},
                                         'Synthetic recovery fixture')
        self.source = 'snapshot:' + saved['id']
        with patch('audio_paths.allowed_roots', return_value=[self.root.resolve()]):
            response = self.client.post('/api/audio-paths', headers=self.headers, json={
                'source': self.source, 'revision': signature([]),
                'mappings': [{'recorded_root': recorded_root, 'local_root': str(folder)}],
            })
        self.assertEqual(response.status_code, 200, response.json)
        return audio, recorded_root

    def test_recovery_checks_only_selected_tracks_with_their_saved_audio_mapping(self):
        from track_playback import inspect_audio_details

        with patch('cloud_file_status.provider_context', return_value=[]):
            audio, recorded_root = self.saved_recovery_mapping()
            original = self.store.snapshot(self.source[9:])
            with patch('file_status_cache.inspect_audio_details', wraps=inspect_audio_details) as inspect:
                response = self.recovery(['mismatch', 'match', 'unknown'])
                self.assertEqual(response.status_code, 200, response.json)
                self.assertEqual(response.json, {'job': 'synthetic-health-job', 'source': self.source})
                self.assertEqual({call.args[0]['id'] for call in inspect.call_args_list} -
                                 {'mismatch', 'match', 'unknown'}, set())
        self.assertTrue(self.launched_local_only)
        self.assertEqual(self.result['source'], self.source)
        mismatch, match, unknown = self.result['rows']
        self.assertEqual([r['track_id'] for r in (mismatch, match, unknown)],
                         ['mismatch', 'match', 'unknown'])
        for row, evidence in ((match, 'match'), (mismatch, 'different')):
            self.assertEqual(row['status'], 'playable')
            self.assertEqual(row['observed_location'], 'mapped')
            self.assertEqual(Path(row['observed_path']), audio)
            self.assertEqual(row['logical_size'], len(b'synthetic file'))
            self.assertEqual(row['size_evidence'], evidence)
            self.assertGreater(row['checked_at'], 0)
        self.assertEqual(match['recorded_size'], match['logical_size'])
        self.assertEqual(mismatch['recorded_size'], mismatch['logical_size'] + 1)
        self.assertEqual(unknown['status'], 'missing')
        self.assertEqual(unknown['size_evidence'], 'unknown')
        reference, = match['references']
        self.assertEqual(reference['recorded'], recorded_root + '/Album/Synthetic Audio.mp3')
        self.assertEqual(reference['recorded_root'], recorded_root)
        self.assertEqual(Path(reference['local_root']), audio.parent.parent)
        self.assertEqual(Path(reference['relative_path']).as_posix(), 'Album/Synthetic Audio.mp3')
        self.assertEqual(Path(reference['expected_path']), audio)
        self.assertEqual(self.store.snapshot(self.source[9:]), original)
        self.assertEqual(audio.read_bytes(), b'synthetic file')

    def test_recovery_reuses_cached_evidence_until_explicit_refresh(self):
        with patch('cloud_file_status.provider_context', return_value=[]):
            audio, _ = self.saved_recovery_mapping()
            response = self.recovery(['match'])
            self.assertEqual(response.status_code, 200, response.json)
            before, = self.result['rows']
            audio.write_bytes(b'replaced file with a different length')
            with (patch('file_status_cache.inspect_audio_details',
                        side_effect=AssertionError('reopening recovery probed the audio file')) as inspect,
                  patch('audio_paths.mapped_path',
                        side_effect=AssertionError('cached path preview performed filesystem resolution'))):
                response = self.recovery(['match'])
                self.assertEqual(response.status_code, 200, response.json)
                inspect.assert_not_called()
            warm, = self.result['rows']
            self.assertEqual(warm['logical_size'], before['logical_size'])
            self.assertEqual(warm['checked_at'], before['checked_at'])
            self.assertEqual(warm['references'], before['references'])
            response = self.recovery(['match'], refresh=True)
            self.assertEqual(response.status_code, 200, response.json)
        fresh, = self.result['rows']
        self.assertEqual(fresh['logical_size'], audio.stat().st_size)
        self.assertEqual(fresh['size_evidence'], 'different')
        self.assertEqual(fresh['status'], 'playable')

    def test_recovery_cost_follows_the_requested_tracks_on_a_large_snapshot(self):
        from track_playback import inspect_audio_details

        root = self.root / 'Bulk fixture'
        tracks = [{'id': str(index), 'current_path': str(root / (str(index) + '.mp3'))}
                  for index in range(40_000)]
        saved = self.store.save_snapshot({'schema': 1, 'scope_key': 'synthetic:large-recovery',
                                          'tracks': tracks, 'playlists': [], 'capabilities': {}},
                                         '40,000 synthetic recovery tracks')
        self.source = 'snapshot:' + saved['id']
        selected = ['39999', '147', '0']
        with (patch('cloud_file_status.provider_context', return_value=[]),
              patch('file_status_cache.inspect_audio_details', wraps=inspect_audio_details) as inspect):
            cold = self.recovery(selected)
            self.assertEqual(cold.status_code, 200, cold.json)
            self.assertEqual([row['track_id'] for row in self.result['rows']], selected)
            self.assertCountEqual([call.args[0]['id'] for call in inspect.call_args_list], selected)

            inspect.reset_mock()
            warm = self.recovery(selected)
            self.assertEqual(warm.status_code, 200, warm.json)
            self.assertEqual([row['track_id'] for row in self.result['rows']], selected)
            inspect.assert_not_called()

    def test_recovery_keeps_an_online_only_file_separate_from_a_readable_candidate(self):
        with patch('cloud_file_status.provider_context', return_value=[]):
            audio, _ = self.saved_recovery_mapping()
            with (patch('media.cloud_placeholder', return_value=True),
                  patch('track_playback.open_audio', side_effect=AssertionError('recovery opened audio')),
                  patch('media_recovery.read_tags', side_effect=AssertionError('recovery read tags'))):
                response = self.recovery(['match'])
                self.assertEqual(response.status_code, 200, response.json)
        row, = self.result['rows']
        self.assertEqual(row['cloud_state'], 'online_only')
        self.assertEqual(row['status'], 'unverified')
        self.assertEqual(row['logical_size'], audio.stat().st_size)
        self.assertEqual(Path(row['references'][0]['expected_path']), audio)

    def test_recovery_rejects_invalid_or_remote_requests_and_track_ids_from_another_source(self):
        other = self.store.save_snapshot({'schema': 1, 'scope_key': 'synthetic:other-recovery',
                                          'tracks': [{'id': 'another-source', 'title': 'Other source'}],
                                          'playlists': [], 'capabilities': {}}, 'Other synthetic snapshot')
        self.assertIsNotNone(other['id'])
        for invalid in (None, 'playable', [], [''], [True], ['playable', 'playable'],
                        [str(i) for i in range(51)], ['another-source']):
            with self.subTest(track_ids=invalid):
                response = self.recovery(invalid)
                self.assertEqual(response.status_code, 400, response.json)
        self.assertEqual(self.recovery(['playable'], refresh='yes').status_code, 400)
        self.assertEqual(self.recovery(['playable'], source='workspace').status_code, 400)
        body = {'source': self.source, 'track_ids': ['playable']}
        response = self.client.post('/api/file-health/recovery', headers=self.headers, json=body,
                                    environ_overrides={'REMOTE_ADDR': '192.0.2.1'})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.client.post('/api/file-health/recovery', json=body).status_code, 403)

    def test_explicit_scan_and_file_statuses_are_distinct_from_unchecked(self):
        initial=self.query()
        self.assertEqual(initial.status_code,200)
        self.assertEqual(initial.json['unchecked'],3)
        self.assertEqual(initial.json['counts']['unverified'],0)
        self.assertEqual(initial.json['rows'],[])
        scanned=self.scan()
        self.assertEqual(scanned.status_code,200,scanned.json)
        self.assertEqual(self.result['checked'],3)
        self.assertEqual(self.audio.read_bytes(),b'never touched')
        status=self.query().json
        self.assertEqual(status['scan_state'],'complete')
        self.assertEqual(status['unchecked'],0)
        self.assertEqual(status['counts'],{'playable':1,'missing':1,'inaccessible':0,'unverified':1})
        self.assertEqual(self.query(status='missing').json['rows'][0]['track_id'],'missing')
        self.assertEqual(self.query(status='not_playable').json['rows'][0]['track_id'],'missing')
        self.assertEqual(self.query(status='not_playable').json['total'],1)
        self.assertEqual([row['track_id'] for row in self.query(sort='playability').json['rows']],['playable','missing','unknown'])
        self.assertEqual(self.query(status='unverified').json['rows'][0]['track_id'],'unknown')
        self.assertEqual(self.query(q='dj gamma').json['rows'][0]['track_id'],'unknown')
        self.assertEqual([r['track_id'] for r in self.query(sort='title').json['rows']],['missing','unknown','playable'])
        self.assertEqual([r['track_id'] for r in self.query(sort='status').json['rows']],['playable','missing','unknown'])
        self.assertEqual([r['track_id'] for r in self.query(sort='title',direction='desc').json['rows']],['playable','unknown','missing'])
        self.assertFalse(any('current_path' in r for r in status['rows']))

    def test_indexed_sort_and_pagination_do_not_reload_large_snapshot(self):
        self.scan()
        # Once scanned, page/sort queries must use the indexed SQLite rows,
        # not reconstruct the complete saved collection for every request.
        with patch('file_health.resolve',side_effect=AssertionError('unexpected JSON reload')),patch('file_health.shared',side_effect=AssertionError('unexpected library read')):
            rows=self.query(sort='status',direction='desc')
            self.assertEqual(rows.status_code,200,rows.json)
            self.assertEqual(rows.json['source_total'],3)
            self.assertEqual(rows.json['checked'],3)
            self.assertEqual(rows.json['rows'][-1]['status'],'playable')
        # An index is not permission to expose an archived/deleted snapshot.
        with self.store.connection() as db:
            db.execute('DELETE FROM snapshots WHERE id=?',(self.source[9:],))
        self.assertEqual(self.query().status_code,400)

    def test_large_local_scan_checkpoints_and_resumes_without_a_track_ceiling(self):
        class LargeCollection:
            def __len__(self):
                return 250_001

            def __iter__(self):
                return ({'id': str(index)} for index in range(len(self)))

        tracks = LargeCollection()
        snapshot = dict(self.store.snapshot(self.source[9:]), tracks=tracks)

        def cancel_after_checkpoint(progress, _message):
            if progress > 0:
                raise OperationCancelled('Stop after one synthetic checkpoint')

        def run_one_checkpoint(work, _message, **_kwargs):
            with self.assertRaises(OperationCancelled):
                work(cancel_after_checkpoint)
            return 'synthetic-partial-health-job'

        with (patch('file_health.resolve', return_value=snapshot),
              patch('file_health.shared', return_value=snapshot),
              patch('cloud_file_status.provider_context', return_value=[]),
              patch('file_status_cache.Store', side_effect=AssertionError('reuse the scan store')),
              patch('file_health.cached_inspect', wraps=inspect_file_status) as inspect,
              patch.object(application, 'launch', run_one_checkpoint)):
            initial = self.query()
            self.assertEqual(initial.status_code, 200, initial.json)
            self.assertEqual(initial.json['unchecked'], len(tracks))

            for checked, force in ((100, True), (200, False)):
                scan = self.scan(force=force)
                self.assertEqual(scan.status_code, 200, scan.json)
                result = self.query()
                self.assertEqual(result.status_code, 200, result.json)
                self.assertEqual(result.json['source_total'], len(tracks))
                self.assertEqual(result.json['scan_state'], 'partial')
                self.assertEqual(result.json['checked'], checked)
                self.assertEqual(result.json['unchecked'], len(tracks) - checked)
                probes = inspect.call_args.args[1]
                self.assertEqual(list(probes), [str(index) for index in range(checked - 100, checked)])
                self.assertTrue(inspect.call_args.kwargs['refresh'])
            self.assertEqual(inspect.call_count, 2)

    def test_exact_library_and_provider_catalog_ids_use_saved_scan(self):
        self.scan()
        snapshot = self.store.snapshot(self.source[9:])
        save_catalog_ids(self.store, snapshot, 'playable', 'beatport', '12345678', '7654321', 0)
        with patch('file_health.resolve', side_effect=AssertionError('unexpected JSON reload')), patch('file_health.shared', side_effect=AssertionError('unexpected library read')):
            row = self.query(q='library-id:playable').json['rows'][0]
            self.assertEqual(row['track_id'], 'playable')
            self.assertEqual(row['catalog_ids']['beatport']['track_id'], '12345678')
            self.assertEqual(self.query(q='library-id:playab').json['total'], 0)
            for wanted in ('beatport:12345678', '12345678'):
                self.assertEqual([r['track_id'] for r in self.query(q=wanted).json['rows']], ['playable'])
            self.assertEqual(self.query(q='beatport:1234567').json['total'], 0)

    def test_cloud_location_sort_keeps_unclassified_records_last(self):
        self.assertEqual(self.scan().status_code,200)
        with self.store.connection() as db:
            db.executemany('UPDATE file_health_records SET providers=?,provider_checked=? WHERE source=? AND track_id=?',
                           [(2,1,self.source,'playable'), (1,1,self.source,'missing'), (0,0,self.source,'unknown')])
        for direction,expected in [('asc',['missing','playable','unknown']),('desc',['playable','missing','unknown'])]:
            response=self.query(sort='cloud_location',direction=direction)
            self.assertEqual(response.status_code,200,response.json)
            self.assertEqual([row['track_id'] for row in response.json['rows']],expected)
        filtered=self.query(provider='dropbox',sort='cloud_location').json
        self.assertEqual([row['track_id'] for row in filtered['rows']],['missing'])

    def test_explicit_refresh_recaptures_changed_media_state(self):
        self.scan()
        self.audio.unlink()
        self.assertEqual(self.query(status='playable').json['total'],1)
        self.assertEqual(self.scan(force=True).status_code,200)
        self.assertEqual(self.query(status='playable').json['total'],0)
        self.assertEqual(self.query(status='missing').json['total'],2)

    def test_sampler_wav_assets_remain_separate_read_only_accessibility_records(self):
        # Loop captures can keep the source rate; rendered sequences can use 44.1 kHz.
        # Matching display metadata is not proof that these are the same recording.
        folder=self.root/'Sampler'/'Capture';folder.mkdir(parents=True)
        paths=[]
        for name,rate,frame in (('Loop_capture(1).wav',48000,b'\x01\x00\x01\x00'),
                                ('Synthetic pattern.wav',44100,b'\x00\x00\x00\x00')):
            path=folder/name
            with wave.open(str(path),'wb') as audio:
                audio.setnchannels(2);audio.setsampwidth(2);audio.setframerate(rate)
                audio.writeframes(frame*rate)
            paths.append(path)
        saved=self.store.save_snapshot({'schema':1,'scope_key':'synthetic:sampler-wavs','playlists':[],
            'tracks':[{'id':str(i),'title':'Synthetic pattern','artist':'Test artist','genre':'',
                       'bpm':120,'duration':1.0,'current_path':str(path)} for i,path in enumerate(paths)]},'Generated WAV assets')
        self.source='snapshot:'+saved['id'];snapshot=self.store.snapshot(saved['id'])
        before={path:sha256(path.read_bytes()).hexdigest() for path in paths}
        self.assertEqual(self.scan().status_code,200)
        result=self.query().json
        self.assertEqual(result['counts']['playable'],2)
        self.assertEqual({row['track_id'] for row in result['rows']},{'0','1'})
        self.assertFalse(self.result['audio_files_modified'])
        self.assertEqual(self.store.snapshot(saved['id']),snapshot)
        self.assertEqual({path:sha256(path.read_bytes()).hexdigest() for path in paths},before)

    def test_input_and_remote_guards_and_read_only_scope(self):
        for kwargs in ({'status':'garbage'},{'sort':'status;DELETE'},{'direction':'up'},{'offset':'nope'}):
            self.assertEqual(self.query(**kwargs).status_code,400)
        self.assertEqual(self.client.get('/api/file-health',query_string={'source':'../malformed'}).status_code,400)
        response=self.client.post('/api/file-health/scan',json={'source':self.source},headers=self.headers,
                                  environ_overrides={'REMOTE_ADDR':'8.8.8.8'})
        self.assertEqual(response.status_code,400)
        self.assertEqual(self.audio.read_bytes(),b'never touched')

    def test_pagination_across_the_index_not_the_rendered_rows(self):
        tracks=[{'id':str(n),'title':'Track '+str(n),'artist':'DJ','current_path':None} for n in range(61)]
        saved=self.store.save_snapshot({'schema':1,'scope_key':'synthetic:large','tracks':tracks,
                                        'playlists':[]},'61 synthetic')
        self.source='snapshot:'+saved['id']
        self.assertEqual(self.scan().status_code,200)
        first=self.query(sort='title').json
        later=self.query(sort='title',offset=50).json
        self.assertEqual(first['total'],61)
        self.assertEqual(len(first['rows']),50)
        self.assertEqual(len(later['rows']),11)
        self.assertFalse({r['track_id'] for r in first['rows']} & {r['track_id'] for r in later['rows']})


if __name__=='__main__':unittest.main()

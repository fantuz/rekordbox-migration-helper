from test_support import workspace_client
"""Private file-health index: scoped, opt-in, bounded, read-only and sortable."""
from pathlib import Path
from hashlib import sha256
import tempfile
import unittest
import wave
from types import SimpleNamespace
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
        def execute(work,_message):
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
        with patch('file_health.resolve',side_effect=AssertionError('unexpected JSON reload')):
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

        def run_one_checkpoint(work, _message):
            with self.assertRaises(OperationCancelled):
                work(cancel_after_checkpoint)
            return 'synthetic-partial-health-job'

        with (patch('file_health.resolve', return_value=snapshot),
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
        with patch('file_health.resolve', side_effect=AssertionError('unexpected JSON reload')):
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

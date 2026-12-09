"""Exercise real catalog SQL, cancellation, same-upload retries and missing metadata."""
from contextlib import closing
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
import json
import os
import shutil
import sqlite3
from threading import Event
import time
import unittest
import zipfile

import app as application
from engine import analyze,Catalog
from research_capture import capture_workspace
from task_control import OperationCancelled
from temporary_files import TemporaryWorkspace
from track_flags import flags


class ImportReliabilityTests(unittest.TestCase):
    def setUp(self):
        temporary=TemporaryDirectory();self.addCleanup(temporary.cleanup);self.root=Path(temporary.name)
        master=self.root/'master.db'
        with closing(sqlite3.connect(master)) as db:
            db.executescript('''
              CREATE TABLE djmdArtist(ID TEXT,Name TEXT);
              CREATE TABLE djmdContent(ID TEXT,Title TEXT,ArtistID TEXT,FileSize INTEGER,Length INTEGER,
                Rating INTEGER,Commnt TEXT,DeviceID TEXT,ServiceID INTEGER,FolderPath TEXT,OrgFolderPath TEXT,
                AnalysisDataPath TEXT,ImagePath TEXT,DJPlayCount INTEGER,rb_local_deleted INTEGER);
              CREATE TABLE djmdCue(ID TEXT,ContentID TEXT,rb_local_deleted INTEGER);
              CREATE TABLE contentCue(ContentID TEXT,Cues TEXT,rb_local_deleted INTEGER);
            ''')
            for identity,size,seconds in [('known',100,240),('zero',0,0),('unknown',None,None)]:
                db.execute('INSERT INTO djmdContent VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                    (identity,identity,None,size,seconds,0,'',None,0,'D:/Music/'+identity+'.wav',None,'','',0,0))
            db.commit()
        self.backup=self.root/'library.zip';self.xml=self.root/'library.xml'
        with zipfile.ZipFile(self.backup,'w') as archive:archive.write(master,'master.db')
        self.xml.write_text('<DJ_PLAYLISTS><PRODUCT Version="7.2.0"/><COLLECTION Entries="3">'+
            ''.join('<TRACK TrackID="'+identity+'" Size="'+str(size)+'" Location="file://localhost/D:/Music/'+identity+'.wav"/>'
                    for identity,size in [('known',100),('zero',0),('unknown',0)])+'</COLLECTION></DJ_PLAYLISTS>',encoding='utf-8')
        # Ordinary synthetic SQLite substitutes only for source decryption; importer SQL is real.
        for p in (patch('engine.open_master',side_effect=lambda path:sqlite3.connect(path)),
                  patch.dict('sys.modules',{'sqlcipher3':SimpleNamespace(Row=sqlite3.Row)})):
            p.start();self.addCleanup(p.stop)
        self.output=self.root/'saved'

    def run_analysis(self,progress=lambda *_:None):
        return analyze(self.backup,self.xml,self.output,progress)

    def test_cancel_or_failure_after_table_creation_can_retry_and_preserves_previous_catalog(self):
        self.run_analysis();previous=(self.output/'catalog.sqlite3').read_bytes()
        for error in (OperationCancelled('Cancelled'),OSError('disk full')):
            def interrupted(amount,_text):
                if amount==80:raise error
            with self.subTest(error=type(error).__name__):
                with self.assertRaises(type(error)):self.run_analysis(interrupted)
                self.assertEqual((self.output/'catalog.sqlite3').read_bytes(),previous)
                self.assertEqual(list(self.output.glob('.catalog-*')),[])
                self.assertEqual(len(Catalog(self.run_analysis()['source'],{}).tracks),3)

    def test_a_backup_without_analysis_files_or_manifest_is_recorded_and_explained(self):
        from engine import fingerprint_notice
        parts=self.run_analysis()['backup_parts']
        self.assertEqual(parts,{'contents_xml':False,'analysis_files':0,'fingerprinted_tracks':0,'tracks':3})
        notice=fingerprint_notice(parts)
        self.assertIn('no analysis files',notice);self.assertIn('Source analyzer',notice)
        # Analysis files with few usable fingerprints are reported with the coverage.
        thin=fingerprint_notice({'contents_xml':True,'analysis_files':40,'fingerprinted_tracks':12,'tracks':24000})
        self.assertIn('12 of 24,000 tracks',thin)
        # Ordinary coverage, an empty library and an import made before the parts were recorded say nothing.
        for value in ({'analysis_files':9,'fingerprinted_tracks':240,'tracks':24000},{'analysis_files':0,'fingerprinted_tracks':0,'tracks':0},None,{}):
            self.assertIsNone(fingerprint_notice(value),value)
        with zipfile.ZipFile(self.backup,'a') as archive:archive.writestr('contents.xml','<ROOT/>')
        self.assertTrue(self.run_analysis()['backup_parts']['contents_xml'])

    def test_a_backup_with_cues_records_its_manifest_and_allows_native_exports(self):
        # #204: the cue import reused the name of the archive member set, so every backup
        # with at least one cue was recorded as having no contents.xml.
        from file_workflow import NO_CONTENTS
        with closing(sqlite3.connect(self.root/'master.db')) as db:
            db.execute("INSERT INTO djmdCue VALUES ('cue-1','known',0)");db.commit()
        with zipfile.ZipFile(self.backup,'w') as archive:
            archive.write(self.root/'master.db','master.db');archive.writestr('contents.xml','<ROOT/>')
        metadata=self.run_analysis()
        catalog=Catalog(metadata['source'],metadata)
        self.assertEqual(len(catalog.cues['known']),1)
        self.assertIs(metadata['backup_parts']['contents_xml'],True)
        session={'id':'b'*32,'name':'Synthetic','catalog':catalog,'metadata':metadata,'decisions':{},'relocations':{},
                 'events':[],'policy':'newest','backup_acknowledged':'2026-01-01T00:00:00+00:00'}
        launched=[]
        for name,value in [('DATA',self.root),('active',session['id']),('sessions',{session['id']:session}),
                           ('launch',lambda _work,label,**_kwargs:launched.append(label) or str(len(launched)))]:
            p=patch.object(application,name,value);p.start();self.addCleanup(p.stop)
        from test_support import workspace_client
        client=workspace_client(application);headers={'X-Workbench-Token':application.TOKEN}
        def export(kind):
            response=client.post('/api/export',json={'format':kind},headers=headers)
            return response.status_code,response.json.get('error')
        for kind in ('zip','pair'):
            self.assertEqual(export(kind),(200,None),kind)
        # A workspace saved by 1.3.19 to 1.3.22 recorded the manifest as missing. While the
        # backup is there it is looked up again, and the corrected answer is saved.
        metadata['backup_parts']['contents_xml']=False
        for kind in ('zip','pair'):
            self.assertEqual(export(kind),(200,None),kind)
            self.assertIs(metadata['backup_parts']['contents_xml'],True)
            state=json.loads((self.root/session['id']/'state.json').read_text(encoding='utf-8'))
            self.assertIs(state['metadata']['backup_parts']['contents_xml'],True)
            metadata['backup_parts']['contents_xml']=False
        self.assertEqual(len(launched),4)
        # A different backup in the analysed one's place does not correct the record, even when it has the manifest.
        from file_workflow import fingerprint_inputs
        analysed=self.backup.read_bytes();metadata['input_fingerprints']=fingerprint_inputs(metadata)
        application.persist(session)
        with zipfile.ZipFile(self.backup,'w') as archive:
            archive.write(self.root/'master.db','master.db');archive.writestr('contents.xml','<ROOT/>');archive.writestr('other','x')
        for kind in ('zip','pair'):
            status,error=export(kind)
            self.assertEqual(status,400,kind);self.assertIn('An input file has changed',error)
            self.assertIs(metadata['backup_parts']['contents_xml'],False)
            state=json.loads((self.root/session['id']/'state.json').read_text(encoding='utf-8'))
            self.assertIs(state['metadata']['backup_parts']['contents_xml'],False)
        self.assertEqual(len(launched),4)
        self.backup.write_bytes(analysed);del metadata['input_fingerprints']
        # A backup that really lacks contents.xml is still refused, whatever was recorded.
        with zipfile.ZipFile(self.backup,'w') as archive:archive.write(self.root/'master.db','master.db')
        for recorded in (False,None):
            metadata['backup_parts']['contents_xml']=recorded
            for kind in ('zip','pair'):
                self.assertEqual(export(kind),(400,NO_CONTENTS),(recorded,kind))
        self.assertIs(metadata['backup_parts']['contents_xml'],None)
        self.assertEqual(len(launched),4)

    def test_failed_catalog_replace_can_retry(self):
        self.run_analysis();previous=(self.output/'catalog.sqlite3').read_bytes()
        with patch('engine.os.replace',side_effect=OSError('publication failed')):
            with self.assertRaises(OSError):self.run_analysis()
        self.assertEqual((self.output/'catalog.sqlite3').read_bytes(),previous)

    def test_schema_preflight_names_missing_fields_without_publishing_partial_import(self):
        self.run_analysis();previous=(self.output/'catalog.sqlite3').read_bytes()
        with closing(sqlite3.connect(self.root/'master.db')) as db:
            db.execute('ALTER TABLE djmdContent RENAME COLUMN AnalysisDataPath TO RemovedAnalysisPath')
            db.commit()
        with zipfile.ZipFile(self.backup,'w') as archive:archive.write(self.root/'master.db','master.db')
        before=(self.backup.read_bytes(),self.xml.read_bytes())
        with self.assertRaisesRegex(ValueError,r'Unsupported backup schema.*djmdContent.AnalysisDataPath'):
            self.run_analysis()
        self.assertEqual((self.output/'catalog.sqlite3').read_bytes(),previous)
        self.assertEqual(before,(self.backup.read_bytes(),self.xml.read_bytes()))
        self.assertEqual(list(self.output.glob('.catalog-*')),[])

    def test_schema_preflight_accepts_case_insensitive_consumed_content_columns(self):
        with closing(sqlite3.connect(self.root/'master.db')) as db:
            db.execute('ALTER TABLE djmdContent RENAME COLUMN AnalysisDataPath TO analysisdatapath')
            db.commit()
        with zipfile.ZipFile(self.backup,'w') as archive:archive.write(self.root/'master.db','master.db')
        before=self.backup.read_bytes()
        result=self.run_analysis()
        self.assertEqual(len(Catalog(result['source'],{}).tracks),3)
        self.assertEqual(self.backup.read_bytes(),before)
        self.assertFalse(list(self.output.glob('.catalog-*')))
        self.assertEqual(len(Catalog(self.run_analysis()['source'],{}).tracks),3)

    def test_nulls_survive_import_capture_filters_and_statistics(self):
        metadata=self.run_analysis();catalog=Catalog(metadata['source'],metadata)
        rows={t['id']:t for t in capture_workspace(catalog,'session:test')['tracks']}
        self.assertIsNone(rows['unknown']['duration']);self.assertIsNone(rows['unknown']['size'])
        self.assertEqual([flag for flag in flags(rows['unknown']) if flag.startswith('zero_')],[])
        self.assertEqual([flag for flag in flags(rows['zero']) if flag.startswith('zero_')],['zero_duration','zero_size'])
        session={'id':'test','catalog':catalog,'metadata':metadata,'decisions':{},'relocations':{},'events':[]}
        with patch.object(application,'DATA',self.root),patch.object(application,'active','test'),patch.object(application,'sessions',{'test':session}):
            client=application.app.test_client()
            response=client.get('/api/statistics')
            self.assertEqual(response.status_code,200,response.json)
            self.assertEqual(response.json['counters']['total'],3)
            self.assertEqual(response.json['unknown_duration'],1)
            self.assertEqual(sum(b['count'] for b in response.json['histogram']),2)
            hidden=client.get('/api/statistics?hide_unknown=1')
            self.assertEqual(hidden.status_code,200,hidden.json)
            for name,chart in hidden.json['charts'].items():
                self.assertEqual(chart['displayed']+chart['excluded'],3,name)
                self.assertFalse(any(row.get('unknown') for row in chart['rows']),name)
            self.assertEqual(hidden.json['charts']['duration']['excluded'],1)
            self.assertEqual(hidden.json['charts']['duration']['rows'][0]['count'],1)
            self.assertEqual(hidden.json['charts']['genre']['excluded'],3)
            self.assertEqual(hidden.json['charts']['release_year']['excluded'],3)
            self.assertEqual(client.get('/api/statistics?hide_unknown=invalid').status_code,400)
            filtered=client.get('/api/statistics?max=1')
            self.assertEqual(filtered.json['counters']['total'],1)
            self.assertEqual(filtered.json['charts']['duration']['excluded'],0)
        self.assertTrue(application.duration_in_range(None,0,float('inf')))
        self.assertFalse(application.duration_in_range(None,0,60))

    def test_same_uploaded_pair_retries_after_state_save_failure_without_reupload(self):
        runtime=TemporaryWorkspace(self.root);self.addCleanup(runtime.best_effort_cleanup)
        old={'id':'old','decisions':{'pair':{'action':'skip'}}};tasks={}
        for name,value in [('DATA',self.root),('TEMPORARY',runtime),('active','old'),('sessions',{'old':old}),('tasks',tasks)]:
            p=patch.object(application,name,value);p.start();self.addCleanup(p.stop)
        client=application.app.test_client();headers={'X-Workbench-Token':application.TOKEN}
        sid=client.post('/api/import',json={'zip':'library.zip','xml':'library.xml'},headers=headers).json['session']
        for kind,path in [('zip',self.backup),('xml',self.xml)]:
            response=client.put('/api/upload/'+sid+'/'+kind,data=path.read_bytes(),headers=headers)
            self.assertEqual(response.status_code,200,response.json)
        def launch(work,*_args,**_kwargs):
            job=str(len(tasks));tasks[job]={'id':job,'status':'running'}
            try:tasks[job].update(status='complete',result=work(lambda *_:None))
            except OSError as error:tasks[job].update(status='error',message=str(error))
            return job
        with patch.object(application,'enrich_usage'),patch.object(application,'launch',side_effect=launch):
            with patch.object(application,'persist',side_effect=OSError('disk full')):
                first=client.post('/api/import/'+sid+'/analyze',json={},headers=headers)
            self.assertEqual(tasks[first.json['job']]['status'],'error')
            self.assertFalse((self.root/sid).exists(), 'failed import must not keep a published catalog without workspace state')
            self.assertEqual(application.active,'old');self.assertIs(application.sessions['old'],old)
            self.assertTrue(all(f['complete'] for f in client.get('/api/import/'+sid).json['files'].values()))
            second=client.post('/api/import/'+sid+'/analyze',json={},headers=headers)
            self.assertEqual(tasks[second.json['job']]['status'],'complete')
            self.assertEqual(application.active,sid)
            self.assertEqual(len(application.sessions[sid]['catalog'].tracks),3)
            state=json.loads((self.root/sid/'state.json').read_text())
            self.assertEqual(state['id'],sid)
            self.assertFalse((self.root/sid/'import-pending.json').exists())


    def test_new_linked_import_does_not_create_a_folder_until_run_and_cleans_on_cancel(self):
        from import_artifacts import MARKER
        from task_control import OperationCancelled
        runtime = TemporaryWorkspace(self.root)
        self.addCleanup(runtime.best_effort_cleanup)
        queued = []
        originals = self.backup.read_bytes(), self.xml.read_bytes()
        with (patch.object(application, 'DATA', self.root), patch.object(application, 'TEMPORARY', runtime),
              patch.object(application, 'launch', side_effect=lambda work, _, **_options: queued.append(work) or 'fixture')):
            client = application.app.test_client()
            reply = client.post('/api/import/local', json={'zip':str(self.backup),'xml':str(self.xml)},
                                headers={'X-Workbench-Token':application.TOKEN})
            self.assertEqual(reply.status_code, 200, reply.json)
            folder = self.root / reply.json['session']
            self.assertFalse(folder.exists())

            def cancel(*args, **kwargs):
                self.assertTrue((folder / MARKER).is_file())
                attempt = folder / '.catalog-interrupted'
                attempt.mkdir()
                (attempt / 'catalog.sqlite3').write_bytes(b'half')
                raise OperationCancelled('fixture')
            with patch.object(application, 'analyze', side_effect=cancel):
                with self.assertRaises(OperationCancelled):
                    queued[0](lambda *_:None)
        self.assertFalse(folder.exists())
        self.assertEqual((self.backup.read_bytes(), self.xml.read_bytes()), originals)


    def test_late_stop_does_not_hide_a_published_linked_import(self):
        runtime = TemporaryWorkspace(self.root)
        self.addCleanup(runtime.best_effort_cleanup)
        queued = []
        shutdown = SimpleNamespace(requested=Event())
        actual_load = application.load_session
        tasks, controls, sessions = {}, {}, {}

        def late_stop(*args, **kwargs):
            result = actual_load(*args, **kwargs)
            job, = tasks.keys()
            tasks[job]['cancel_requested'] = True
            controls[job].cancel()
            shutdown.requested.set()
            return result

        with (patch.object(application, 'DATA', self.root), patch.object(application, 'TEMPORARY', runtime),
              patch.object(application, 'launch', wraps=application.launch), patch.object(application, 'active', None),
              patch.object(application, 'sessions', sessions), patch.object(application, 'tasks', tasks),
              patch.object(application, 'task_controls', controls), patch.object(application, 'pool_jobs', {}),
              patch.object(application, 'shutdown', shutdown), patch.object(application, 'enrich_usage'),
              patch.object(application, 'executor', SimpleNamespace(submit=queued.append)),
              patch.object(application, 'load_session', side_effect=late_stop)):
            reply = application.app.test_client().post('/api/import/local',
                json={'zip':str(self.backup),'xml':str(self.xml)}, headers={'X-Workbench-Token':application.TOKEN})
            self.assertEqual(reply.status_code, 200, reply.json)
            job = reply.json['job']
            self.assertEqual(tasks[job]['status'], 'running')
            queued[0]()
            self.assertEqual(tasks[job]['status'], 'complete', tasks[job])
            self.assertEqual(tasks[job]['result'], {'session':reply.json['session']})
            folder = self.root / reply.json['session']
            self.assertTrue((folder/'state.json').is_file())
            self.assertFalse((folder/'import-pending.json').exists())


class MovedDataFolderTests(unittest.TestCase):
    """A data folder moved or copied as a whole keeps its saved workspaces (#208)."""
    def setUp(self):
        fixture=ImportReliabilityTests('run_analysis');fixture.setUp();self.addCleanup(fixture.doCleanups)
        self.root,self.backup,self.xml=fixture.root,fixture.backup,fixture.xml
        self.first=self.root/'first';self.first.mkdir()
        self.tasks={}
        for name,value in [('tasks',self.tasks),('active',None),('sessions',{})]:
            p=patch.object(application,name,value);p.start();self.addCleanup(p.stop)
        for p in (patch.object(application,'enrich_usage'),patch.object(application,'launch',side_effect=self.launch)):
            p.start();self.addCleanup(p.stop)
        self.headers={'X-Workbench-Token':application.TOKEN}

    def launch(self,work,*_args,**_kwargs):
        job=str(len(self.tasks));self.tasks[job]={'id':job,'status':'running'}
        try:self.tasks[job].update(status='complete',result=work(lambda *_:None))
        except (OSError,ValueError) as error:self.tasks[job].update(status='error',message=str(error))
        return job

    def start(self,data):
        """Start the application on ``data``, as a new process would."""
        import data_folder
        runtime=TemporaryWorkspace(data);self.addCleanup(runtime.best_effort_cleanup)
        for name,value in [('DATA',data),('TEMPORARY',runtime)]:
            p=patch.object(application,name,value);p.start();self.addCleanup(p.stop)
        application.sessions.clear();application.active=None
        data_folder.prepare(data,'test')
        return runtime

    def import_workspace(self):
        from audio_paths import validate
        runtime=self.start(self.first)
        client=application.app.test_client()
        response=client.post('/api/import/local',json={'zip':str(self.backup),'xml':str(self.xml)},headers=self.headers)
        self.assertEqual(self.tasks[response.json['job']]['status'],'complete',self.tasks[response.json['job']])
        sid=response.json['session'];session=application.sessions[sid]
        inventory=self.first/sid/('inventory-'+'1'*32+'.json')
        inventory.write_text(json.dumps({'scan_id':'scan','matches':{},'counts':{},'file_count':4,'roots':[],'warnings':[]}),encoding='utf-8')
        (self.first/'music').mkdir()
        mapping=validate([{'recorded_root':'D:/Music','local_root':str(self.first/'music')}],[self.first])
        from workbench_store import Store
        Store(self.first/'workbench-sidecar.sqlite3').set_setting('audio_paths:session:'+sid,mapping)
        with application.lock:
            session['decisions']={'a~b':{'action':'merge','keeper':'a'},'c~d':{'action':'merge','keeper':'c'},'e~f':{'action':'skip'}}
            session['relocations']={'known':'file://localhost/E:/Music/known.wav'}
            session['inventory']=json.loads(inventory.read_text(encoding='utf-8'));session['inventory_path']=str(inventory)
            application.log(session,'Staged two merges and one skip')
        runtime.best_effort_cleanup()
        return sid,deepcopy({key:session[key] for key in ('decisions','relocations')})

    def test_a_moved_data_folder_keeps_workspaces_available_resumable_and_reviewed(self):
        sid,reviewed=self.import_workspace()
        # Written by the previous release, which did not record where the data folder was.
        with closing(sqlite3.connect(self.first/'workbench-sidecar.sqlite3')) as db,db:db.execute("DELETE FROM settings WHERE name='data_folder'")
        second=self.root/'second';os.replace(self.first,second);self.start(second)
        client=application.app.test_client()
        entry,=client.get('/api/sessions').json['sessions']
        self.assertEqual((entry['id'],entry['available'],entry['staged']),(sid,True,2))
        response=client.post('/api/sessions/'+sid+'/resume',headers=self.headers)
        self.assertEqual(response.status_code,200,response.json)
        self.assertEqual(self.tasks[response.json['job']]['status'],'complete',self.tasks[response.json['job']])
        session=application.sessions[sid]
        self.assertEqual({key:session[key] for key in reviewed},reviewed)
        self.assertEqual((session['inventory']['scan_id'],session['inventory']['file_count']),('scan',4))
        self.assertEqual(session['metadata']['source'],str(second/sid/'catalog.sqlite3'))
        saved=json.loads((second/sid/'state.json').read_text(encoding='utf-8'))
        self.assertEqual(saved['metadata']['source'],str(second/sid/'catalog.sqlite3'))
        self.assertEqual(saved['inventory_path'],str(second/sid/('inventory-'+'1'*32+'.json')))
        from workbench_store import Store
        mapping,=Store(second/'workbench-sidecar.sqlite3').setting('audio_paths:session:'+sid)
        self.assertEqual(mapping['local_root'],str(second/'music'))
        self.assertEqual((mapping['device'],mapping['inode']),((second/'music').stat().st_dev,(second/'music').stat().st_ino))
        # Reattaching the same originals also finds the saved review in the moved folder.
        result=application.reattach_inputs(sid,{'zip':self.backup,'xml':self.xml},lambda *_:None,'linked')
        self.assertEqual(result['session'],sid)
        self.assertEqual({key:application.sessions[sid][key] for key in reviewed},reviewed)

    def test_a_copied_data_folder_uses_its_own_catalog_and_inventory(self):
        sid,reviewed=self.import_workspace()
        second=self.root/'second';shutil.copytree(self.first,second,ignore=shutil.ignore_patterns('.temporary'))
        self.start(second)
        client=application.app.test_client()
        response=client.post('/api/sessions/'+sid+'/resume',headers=self.headers)
        self.assertEqual(self.tasks[response.json['job']]['status'],'complete',self.tasks[response.json['job']])
        session=application.sessions[sid]
        self.assertEqual(session['metadata']['source'],str(second/sid/'catalog.sqlite3'))
        self.assertTrue(session['inventory_path'].startswith(str(second)))
        self.assertEqual({key:session[key] for key in reviewed},reviewed)
        # The original folder is left as it was.
        self.assertEqual(json.loads((self.first/sid/'state.json').read_text(encoding='utf-8'))['metadata']['source'],
                         str(self.first/sid/'catalog.sqlite3'))

    def copy_without_times(self,tamper=False):
        """Import originals from the inputs folder, then copy the data folder as plain ``cp -r`` or exFAT would."""
        (self.first/'inputs').mkdir()
        for source,name in ((self.backup,'library.zip'),(self.xml,'library.xml')):shutil.copyfile(source,self.first/'inputs'/name)
        self.start(self.first)
        client=application.app.test_client()
        response=client.post('/api/import/local',json={'zip':str(self.first/'inputs'/'library.zip'),'xml':str(self.first/'inputs'/'library.xml')},
                             headers=self.headers)
        self.assertEqual(self.tasks[response.json['job']]['status'],'complete',self.tasks[response.json['job']])
        sid=response.json['session']
        self.assertTrue(application.sessions[sid]['metadata']['input_fingerprints']['xml'].get('sha256'))
        second=self.root/'second'
        shutil.copytree(self.first,second,ignore=shutil.ignore_patterns('.temporary'),copy_function=shutil.copyfile)
        later=time.time()+3600
        for name in ('library.zip','library.xml'):os.utime(second/'inputs'/name,(later,later))
        if tamper:
            data=bytearray((second/'inputs'/'library.xml').read_bytes());data[-2:]=b'!>' if data[-2:]!=b'!>' else b'?>'
            (second/'inputs'/'library.xml').write_bytes(bytes(data));os.utime(second/'inputs'/'library.xml',(later,later))
        self.start(second)
        response=application.app.test_client().post('/api/sessions/'+sid+'/resume',headers=self.headers)
        return sid,second,response

    def test_a_data_folder_copied_without_file_times_still_resumes_from_its_inputs_folder(self):
        sid,second,response=self.copy_without_times()
        self.assertEqual(response.status_code,200,response.json)
        self.assertEqual(self.tasks[response.json['job']]['status'],'complete',self.tasks[response.json['job']])
        metadata=application.sessions[sid]['metadata']
        self.assertEqual(metadata['xml_path'],str(second/'inputs'/'library.xml'))
        # The verified file is recorded with its new time, so the next checks are quick again.
        self.assertEqual(metadata['input_fingerprints']['xml']['mtime_ns'],(second/'inputs'/'library.xml').stat().st_mtime_ns)

    def test_a_changed_original_in_a_copied_inputs_folder_is_still_refused(self):
        sid,_second,response=self.copy_without_times(tamper=True)
        if response.status_code==200:
            task=self.tasks[response.json['job']]
            self.assertEqual(task['status'],'error',task)
            self.assertIn('changed',task['message'])
        else:
            self.assertIn('changed',response.json['error'])
        self.assertNotIn(sid,application.sessions)

    def test_paths_recorded_through_a_symbolic_link_still_move_with_the_data_folder(self):
        # macOS reaches its temporary folders through /var, a link to /private/var: one path can be recorded either way.
        import data_folder
        real=self.root/'real';real.mkdir();link=self.root/'link'
        try:link.symlink_to(real,target_is_directory=True)
        except (OSError,NotImplementedError):self.skipTest('symbolic links are not available')
        sid='d'*32;first=link/'first';(first/sid).mkdir(parents=True);(first/sid/'catalog.sqlite3').write_bytes(b'catalog')
        (first/'inputs').mkdir();(first/'inputs'/'library.xml').write_bytes(b'original')
        metadata={'source':str(first/sid/'catalog.sqlite3'),'xml_path':str(real/'first'/'inputs'/'library.xml'),
                  'input_fingerprints':{'xml':{'path':str(real/'first'/'inputs'/'library.xml'),'bytes':8,'sha256':'0'*64,'mtime_ns':1}}}
        second=link/'second';os.replace(first,second)
        moved=data_folder.workspace_metadata(second,sid,metadata)
        self.assertEqual(moved['xml_path'],str(second/'inputs'/'library.xml'))
        self.assertEqual(moved['input_fingerprints']['xml']['path'],str((second/'inputs'/'library.xml').resolve()))
        self.assertNotIn('mtime_ns',moved['input_fingerprints']['xml'])
        # The same folder named through the link is not an earlier location.
        same=data_folder.workspace_metadata(real/'second',sid,{**metadata,'source':str(second/sid/'catalog.sqlite3')})
        self.assertEqual(same['input_fingerprints']['xml']['mtime_ns'],1)

    def test_originals_in_the_inputs_folder_and_saved_folders_move_with_the_data_folder(self):
        import data_folder
        sid='a'*32;first=self.first;(first/sid).mkdir();(first/sid/'catalog.sqlite3').write_bytes(b'catalog')
        (first/'inputs').mkdir()
        for name in ('library.zip','library.xml'):(first/'inputs'/name).write_bytes(b'original')
        stamps={kind:{'path':str((first/'inputs'/('library.'+kind)).resolve()),'bytes':8} for kind in ('zip','xml')}
        metadata={'source':str(first/sid/'catalog.sqlite3'),'zip_path':str(first/'inputs'/'library.zip'),
                  'xml_path':str(first/'inputs'/'library.xml'),'input_fingerprints':stamps}
        report=first/'analyzers'/('b'*32);report.mkdir(parents=True)
        (report/'report.json').write_text(json.dumps({'id':'b'*32,'directory':str(report)}),encoding='utf-8')
        export=first/'exports'/('c'*32);export.mkdir(parents=True)
        (export/'export.json').write_text(json.dumps({'id':'c'*32,'status':'complete','created':'now','files':[],'directory':str(export)}),encoding='utf-8')
        second=self.root/'second';os.replace(first,second)
        moved=data_folder.workspace_metadata(second,sid,metadata)
        self.assertEqual(moved['source'],str(second/sid/'catalog.sqlite3'))
        for kind in ('zip','xml'):
            self.assertEqual(moved[kind+'_path'],str(second/'inputs'/('library.'+kind)))
            self.assertEqual(moved['input_fingerprints'][kind]['path'],str((second/'inputs'/('library.'+kind)).resolve()))
        self.assertEqual(metadata['source'],str(first/sid/'catalog.sqlite3'))
        self.start(second)
        client=application.app.test_client()
        self.assertEqual(client.get('/api/analyzer/'+'b'*32).json['directory'],str(second/'analyzers'/('b'*32)))
        self.assertEqual(client.get('/api/workspace').json['exports'][0]['directory'],str((second/'exports'/('c'*32)).resolve()))

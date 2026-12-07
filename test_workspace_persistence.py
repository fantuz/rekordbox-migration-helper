"""Failed writes must leave durable and in-memory review state in agreement."""
from contextlib import closing
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
import errno
import json
import os
import sqlite3
import subprocess
import sys
import unittest

import app as application
import data_folder
import storage_errors
from workbench_store import Store
from workspace_safety import revision


class WorkspacePersistenceTests(unittest.TestCase):
    def setUp(self):
        temp=TemporaryDirectory();self.addCleanup(temp.cleanup);self.root=Path(temp.name)
        metadata={'name':'Original','version':'7.2.0'}
        self.catalog=SimpleNamespace(metadata=metadata,counts={},policy='newest',
            tracks={'1':{'title':'Track','current_path':'D:/Music/Track.wav','original_path':None,'xml_location':None}},
            pairs={'pair':{}},descriptions={'pair':{'title':'Track'}})
        self.session={'id':'a'*32,'name':'Original','catalog':self.catalog,'metadata':metadata,
            'decisions':{'pair':{'action':'skip'}},'relocations':{},'held_pairs':{},'events':[],
            'policy':'newest','last_batch':['pair'],'batches':[],'media_verifications':{},'backup_acknowledged':None}
        for name,value in [('DATA',self.root),('active',self.session['id']),('sessions',{self.session['id']:self.session})]:
            p=patch.object(application,name,value);p.start();self.addCleanup(p.stop)
        p=patch.dict(application.app.config,TESTING=False,PROPAGATE_EXCEPTIONS=False);p.start();self.addCleanup(p.stop)
        self.headers={'X-Workbench-Token':application.TOKEN,'X-Workbench-Workspace':self.session['id'],
                      'X-Workbench-Revision':revision(self.session,self.root)}
        application.persist(self.session)
        self.path=self.root/self.session['id']/'state.json';self.client=application.app.test_client()

    def working(self):return deepcopy({k:v for k,v in self.session.items() if k!='catalog'})

    def test_failed_write_or_replace_restores_mutations_events_revision_and_disk(self):
        actions=[('/api/session/name',{'name':'Failed rename'}),('/api/backup/acknowledge',{'confirmed':True}),
                 ('/api/decision',{'pair':'pair','action':'undo'}),('/api/bulk/undo',{}),
                 ('/api/relocation',{'track_id':'1','uri':'file://localhost/D:/New.wav'}),
                 ('/api/export-target',{'target':'windows'})]
        for fault in ('report_files.os.fsync','app.os.replace'):
            for endpoint,body in actions:
                with self.subTest(fault=fault,endpoint=endpoint):
                    before=self.working();disk=self.path.read_bytes();stamp=revision(self.session,self.root)
                    with patch(fault,side_effect=OSError('disk full')):
                        response=self.client.post(endpoint,json=body,headers=self.headers)
                    self.assertEqual(response.status_code,500)
                    self.assertEqual(self.working(),before);self.assertEqual(self.path.read_bytes(),disk)
                    self.assertEqual(revision(self.session,self.root),stamp)
                    self.assertEqual(list(self.path.parent.glob('*.tmp')),[])
        saved=self.client.post('/api/session/name',json={'name':'Successful'},headers=self.headers)
        self.assertEqual(saved.status_code,200,saved.json)
        durable=json.loads(self.path.read_text())
        self.assertEqual(durable['name'],'Successful');self.assertEqual(durable['decisions'],{'pair':{'action':'skip'}})
        self.assertEqual(durable['relocations'],{});self.assertIsNone(durable['backup_acknowledged'])
        self.assertEqual(len(durable['events']),1)

    def test_failed_background_policy_save_restores_derived_suggestions(self):
        def refresh():
            self.catalog.counts={'changed':1};self.catalog.descriptions={'changed':{}}
        self.catalog.refresh_counts=refresh
        before=self.working();counts=self.catalog.counts;descriptions=self.catalog.descriptions
        with patch.object(application,'launch',side_effect=lambda work,*_args,**_kwargs:work(lambda *_:None)),patch.object(application,'persist',side_effect=OSError('disk full')):
            response=self.client.post('/api/policy',json={'policy':'last_played'},headers=self.headers)
        self.assertEqual(response.status_code,500);self.assertEqual(self.working(),before)
        self.assertEqual(self.catalog.policy,'newest');self.assertIs(self.catalog.counts,counts)
        self.assertIs(self.catalog.descriptions,descriptions)

    def test_failed_inventory_save_does_not_replace_previous_inventory_file(self):
        previous=self.path.parent/'inventory.json';previous.write_text('{"old":true}')
        self.session.update(inventory={'scan_id':'old'},inventory_path=str(previous))
        application.persist(self.session);self.headers['X-Workbench-Revision']=revision(self.session,self.root)
        before=self.working();disk=self.path.read_bytes()
        result={'file_count':1,'counts':{},'warnings':[]}
        with patch.object(application,'scan_media',return_value=result),patch.object(application,'launch',side_effect=lambda work,*_args,**_kwargs:work(lambda *_:None)),patch.object(application,'persist',side_effect=OSError('disk full')):
            response=self.client.post('/api/inventory/scan',json={'workspace':self.session['id'],'roots':[]},headers=self.headers)
        self.assertEqual(response.status_code,500);self.assertEqual(self.working(),before)
        self.assertEqual(self.path.read_bytes(),disk);self.assertEqual(previous.read_text(),'{"old":true}')
        self.assertFalse(list(self.path.parent.glob('inventory-*.json')))

    def full_disk(self):
        return patch('report_files.os.fsync',side_effect=OSError(errno.ENOSPC,'No space left on device'))

    def leftovers(self):
        return [str(p.relative_to(self.root)) for p in self.root.rglob('*') if p.name.endswith('.tmp')]

    def test_failed_preset_save_keeps_saved_presets_and_leaves_no_temporary_file(self):
        saved=self.client.post('/api/presets',json={'name':'Kept','criteria':{'q':'synthetic'}},headers=self.headers)
        self.assertEqual(saved.status_code,200,saved.json);disk=(self.root/'filter-presets.json').read_bytes()
        with self.full_disk():
            response=self.client.post('/api/presets',json={'name':'Lost','criteria':{'q':'other'}},headers=self.headers)
        # A full disk is named, with the data folder, instead of reported as an unexpected error.
        self.assertEqual((response.status_code,response.json['error_key']),(507,storage_errors.FULL))
        self.assertEqual((self.root/'filter-presets.json').read_bytes(),disk);self.assertEqual(self.leftovers(),[])

    def test_failed_inventory_write_leaves_no_temporary_file(self):
        result={'file_count':1,'counts':{},'warnings':[]}
        with patch.object(application,'scan_media',return_value=result),patch.object(application,'launch',side_effect=lambda work,*_args,**_kwargs:work(lambda *_:None)),self.full_disk():
            response=self.client.post('/api/inventory/scan',json={'workspace':self.session['id'],'roots':[]},headers=self.headers)
        self.assertEqual((response.status_code,response.json['error_key']),(507,storage_errors.FULL))
        self.assertFalse(list(self.path.parent.glob('inventory-*')));self.assertEqual(self.leftovers(),[])

    def test_failed_storage_audit_write_leaves_no_temporary_file(self):
        audit={'id':'c'*32,'created':'2026-01-01T00:00:00+00:00','policy_hint':None,'file_locations':[],'totals':{}}
        with self.full_disk(),self.assertRaises(OSError):application.save_storage(audit)
        self.assertFalse((self.root/'storage'/audit['id']/'audit.json').exists());self.assertEqual(self.leftovers(),[])

    def test_workspace_state_reaches_the_disk_before_it_replaces_the_previous_state(self):
        # Patching report_files.os.replace patches os.replace itself, so keep the real one: os.rename
        # cannot stand in for it, because on Windows it refuses to overwrite the existing state.json.
        order=[];real_replace=os.replace
        with patch('report_files.os.fsync',side_effect=lambda descriptor:order.append('fsync')),\
             patch('report_files.os.replace',side_effect=lambda *paths:order.append('replace') or real_replace(*paths)):
            application.persist(self.session)
        self.assertEqual(order,['fsync','replace']);self.assertEqual(self.leftovers(),[])

    def test_response_failure_after_commit_keeps_memory_and_disk_in_agreement(self):
        with patch.object(application,'summary',side_effect=RuntimeError('render failed')):
            response=self.client.post('/api/session/name',json={'name':'Committed'},headers=self.headers)
        self.assertEqual(response.status_code,500)
        self.assertEqual(self.session['name'],'Committed')
        self.assertEqual(json.loads(self.path.read_text())['name'],'Committed')


class LaterReleaseStateTests(unittest.TestCase):
    """Working state written by a later release is kept or refused, never partly discarded (#209)."""
    def setUp(self):
        temp=TemporaryDirectory();self.addCleanup(temp.cleanup);self.root=Path(temp.name)

    def test_an_unknown_state_field_survives_a_resume(self):
        sid='c'*32;folder=self.root/sid;folder.mkdir()
        metadata={'name':'Future','source':str(folder/'catalog.sqlite3'),'zip_path':'synthetic.zip','xml_path':'synthetic.xml','pair_signature':'fixed'}
        saved={'id':sid,'metadata':metadata,'decisions':{'pair':{'action':'skip'}},'events':[],
               'future_review_notes':{'pair':'Checked by ear'},'future_flag':True}
        (folder/'state.json').write_text(json.dumps(saved),encoding='utf-8')
        catalog=SimpleNamespace(tracks={},pairs={},refresh_counts=lambda:None)
        with patch.object(application,'DATA',self.root),patch.object(application,'sessions',{}),patch.object(application,'active',None),\
             patch.object(application,'Catalog',return_value=catalog),patch.object(application,'check_inputs',return_value={}),\
             patch.object(application,'enrich_usage'):
            application.load_session(metadata,sid,lambda *_:None)
            session=application.sessions[sid]
            with application.lock:
                session['name']='Renamed';application.log(session,'Workspace renamed to Renamed')
        written=json.loads((folder/'state.json').read_text(encoding='utf-8'))
        self.assertEqual((written['future_review_notes'],written['future_flag']),({'pair':'Checked by ear'},True))
        self.assertEqual((written['name'],written['decisions']),('Renamed',saved['decisions']))

    def sidecar_format(self):
        with closing(sqlite3.connect(self.root/'workbench-sidecar.sqlite3')) as db:
            return db.execute('PRAGMA user_version').fetchone()[0],dict(db.execute("SELECT name,value FROM settings WHERE name LIKE 'workspace_format%'"))

    def test_the_format_is_recorded_once_and_a_second_start_changes_nothing(self):
        data_folder.prepare(self.root,'1.3.23')
        self.assertEqual(self.sidecar_format(),(data_folder.FORMAT,{'workspace_format':'1','workspace_format_release':'"1.3.23"'}))
        before=(self.root/'workbench-sidecar.sqlite3').read_bytes()
        data_folder.prepare(self.root,'1.3.24')
        self.assertEqual(self.sidecar_format()[1]['workspace_format_release'],'"1.3.23"')
        self.assertEqual((self.root/'workbench-sidecar.sqlite3').read_bytes(),before)

    def test_a_folder_of_an_earlier_release_is_marked_with_the_current_format(self):
        Store(self.root/'workbench-sidecar.sqlite3').set_setting('colour_meanings',{'red':'Peak'})
        self.assertEqual(self.sidecar_format(),(0,{}))
        data_folder.prepare(self.root,'1.3.23')
        self.assertEqual(self.sidecar_format()[0],data_folder.FORMAT)
        self.assertEqual(Store(self.root/'workbench-sidecar.sqlite3').setting('colour_meanings'),{'red':'Peak'})

    def test_a_folder_marked_with_a_newer_format_is_refused_with_the_release_that_wrote_it(self):
        store=Store(self.root/'workbench-sidecar.sqlite3')
        store.set_setting('workspace_format',data_folder.FORMAT+1);store.set_setting('workspace_format_release','9.0.0')
        with self.assertRaises(data_folder.NewerDataFolder) as refused:data_folder.prepare(self.root,'1.3.23')
        self.assertIn('was written by Library Workbench 9.0.0',str(refused.exception))
        self.assertIn('Update Library Workbench to open it',str(refused.exception))
        with closing(sqlite3.connect(self.root/'workbench-sidecar.sqlite3')) as db,db:
            db.execute('PRAGMA user_version='+str(data_folder.FORMAT+2))
        with self.assertRaises(data_folder.NewerDataFolder) as refused:data_folder.prepare(self.root,'1.3.23')
        self.assertIn('was written by a newer Library Workbench (workspace format '+str(data_folder.FORMAT+2)+')',str(refused.exception))

    def test_start_up_refuses_a_newer_folder_before_writing_into_it(self):
        Store(self.root/'workbench-sidecar.sqlite3')
        with closing(sqlite3.connect(self.root/'workbench-sidecar.sqlite3')) as db,db:
            db.execute('PRAGMA user_version='+str(data_folder.FORMAT+1))
        before=sorted(path.name for path in self.root.iterdir())
        result=subprocess.run([sys.executable,'-c','import app'],cwd=Path(application.__file__).parent,capture_output=True,text=True,
                              env={**os.environ,'LIBRARY_WORKBENCH_DATA_DIR':str(self.root)},timeout=120)
        self.assertEqual(result.returncode,1,result.stderr)
        self.assertIn('was written by a newer Library Workbench',result.stderr)
        self.assertNotIn('Traceback',result.stderr)
        self.assertEqual(sorted(path.name for path in self.root.iterdir()),before)

    def test_a_column_added_by_a_later_release_does_not_break_writes(self):
        store=Store(self.root/'workbench-sidecar.sqlite3')
        with store.connection() as db:
            # An earlier release created these triggers with positional INSERT statements.
            db.execute('DROP TRIGGER override_insert_revision')
            db.execute('''CREATE TRIGGER override_insert_revision AFTER INSERT ON overrides BEGIN
                INSERT INTO override_revisions VALUES (NEW.scope_key,1) ON CONFLICT(scope_key) DO UPDATE SET revision=revision+1; END''')
            for table in ('snapshots','reports','report_rows','report_facets','overrides','override_history','override_revisions','settings'):
                db.execute('ALTER TABLE '+table+' ADD COLUMN later_release TEXT')
        store=Store(self.root/'workbench-sidecar.sqlite3')
        snapshot={'scope_key':'scope','tracks':[{'id':'1','title':'One','artist':'A'}]}
        identity=store.save_snapshot(snapshot,'Synthetic')['id']
        report=store.save_report('synthetic',{},{'rows':1},[{'section':'info','track_id':'1'}])
        self.assertEqual(store.report(report['id'])['total'],1)
        state=store.save_override('scope','1','title','Two','One',expected_revision='0')
        self.assertEqual(state['edit_revision'],'1')
        store.save_bulk({**store.snapshot(identity),'scope_key':'scope'},['1'],'artist','B')
        store.clear_override('scope','1','title')
        store.set_setting('colour_meanings',{'red':'Peak'})
        self.assertEqual(store.setting('colour_meanings'),{'red':'Peak'})
        self.assertEqual([row['field'] for row in store.override_history('scope')],['title','artist','title'])

    def test_stores_opened_at_the_same_time_replace_old_triggers_once(self):
        from threading import Barrier, Thread
        import workbench_store
        def old_triggers(path):
            Store(path)
            with closing(sqlite3.connect(path)) as db,db:
                for name in workbench_store.REVISION_TRIGGERS:
                    db.execute('DROP TRIGGER '+name)
                    event,row={'insert':('INSERT','NEW'),'update':('UPDATE','NEW'),'delete':('DELETE','OLD')}[name.split('_')[1]]
                    db.execute('CREATE TRIGGER '+name+' AFTER '+event+' ON overrides BEGIN INSERT INTO override_revisions VALUES ('
                               +row+'.scope_key,1) ON CONFLICT(scope_key) DO UPDATE SET revision=revision+1; END')
        for round_number in range(12):
            for label,prepare in (('fresh',lambda path:None),('old',old_triggers)):
                # A file name without '<' or '>', which Windows refuses.
                path=self.root/'race'/(str(round_number)+label+'.sqlite3');prepare(path)
                barrier=Barrier(8);errors=[]
                def open_store():
                    barrier.wait()
                    try:Store(path)
                    except Exception as error:errors.append(error)
                threads=[Thread(target=open_store) for _ in range(8)]
                for thread in threads:thread.start()
                for thread in threads:thread.join(60)
                self.assertEqual(errors,[],label)
                with closing(sqlite3.connect(path)) as db:
                    triggers=dict(db.execute("SELECT name,sql FROM sqlite_schema WHERE type='trigger'").fetchall())
                self.assertEqual(triggers,workbench_store.REVISION_TRIGGERS)
        store=Store(path)
        self.assertEqual(store.save_override('scope','1','title','Two','One',expected_revision='0')['edit_revision'],'1')

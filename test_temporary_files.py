from contextlib import nullcontext
from pathlib import Path
from threading import Event, Thread
from unittest.mock import patch
import errno
import json
import sqlite3
import tempfile
import unittest
import os
import signal
import subprocess
import sys
import time
import urllib.request

from temporary_files import OWNER, TemporaryWorkspace, file_lock
from shutdown_cleanup import ShutdownController
from file_workflow import pair_signature


class TemporaryFilesTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup);self.root=Path(temp.name)
        self.runtime=TemporaryWorkspace(self.root);self.addCleanup(self.runtime.best_effort_cleanup)

    def test_cleanup_removes_owned_copies_only_and_keeps_reports_exports_and_originals(self):
        original=self.root/'my-original.zip';original.write_bytes(b'original')
        report=self.root/'reports/decision.json';report.parent.mkdir();report.write_text('keep')
        exported=self.root/'exports/summary.html';exported.parent.mkdir();exported.write_text('keep')
        copy=self.runtime.folder('upload')/'copy.zip';copy.write_bytes(original.read_bytes())
        try:(self.runtime.path/'source-link').symlink_to(original)
        except OSError:pass
        self.runtime.cleanup()
        self.assertFalse(copy.exists());self.assertFalse(self.runtime.path.exists())
        self.assertEqual(original.read_bytes(),b'original');self.assertEqual(report.read_text(),'keep');self.assertEqual(exported.read_text(),'keep')

    def test_running_operations_and_other_instances_are_protected(self):
        with self.runtime.operation():
            with self.assertRaises(RuntimeError):self.runtime.cleanup()
        other=TemporaryWorkspace(self.root);self.addCleanup(other.best_effort_cleanup)
        self.assertTrue(self.runtime.path.exists());self.assertNotIn(self.runtime.path.name,other.recovered)

    def test_only_marked_unlocked_stale_folders_are_recovered(self):
        old=self.runtime.path;self.runtime.lock.close();self.runtime.lock=None
        (old/'large.partial').write_bytes(b'private analysis')
        unrelated=self.runtime.parent/'unrelated';unrelated.mkdir();(unrelated/'original.db').write_bytes(b'keep')
        recovered=TemporaryWorkspace(self.root);self.addCleanup(recovered.best_effort_cleanup)
        self.assertIn(old.name,recovered.recovered);self.assertFalse(old.exists());self.assertTrue((unrelated/'original.db').exists())

    def test_a_forced_kill_during_the_removal_leaves_no_copy_that_the_next_start_keeps(self):
        # A kill can land after any one file is removed. APFS and NTFS list the marks before the copy.
        class Killed(BaseException):pass
        class Listing:
            # An iterator like os.scandir's: os.walk, which shutil.rmtree uses on Windows, calls next() on it.
            def __init__(self,entries):self.entries=iter(entries)
            def __iter__(self):return self
            def __next__(self):return next(self.entries)
            def __enter__(self):return self
            def __exit__(self,*_):pass
            def close(self):pass
        listing,unlink=os.scandir,os.unlink
        def by_name(path='.'):
            with listing(path) as found:return Listing(sorted(found,key=lambda entry:entry.name))
        for removed in (1,2,3):
            with self.subTest(killed_after_files=removed):
                runtime=TemporaryWorkspace(self.root);self.addCleanup(runtime.best_effort_cleanup)
                (runtime.folder('analyzers','run','snapshot')/'master.db').write_bytes(b'private analysis')
                gone=[]
                def killing(path,*arguments,**options):
                    unlink(path,*arguments,**options);gone.append(path)
                    if len(gone)==removed:raise Killed
                with patch('os.scandir',by_name),patch('os.unlink',killing),self.assertRaises(Killed):runtime.cleanup()
                TemporaryWorkspace(self.root).best_effort_cleanup()
                kept=[p.name for p in runtime.path.rglob('*') if p.is_file()] if runtime.path.exists() else []
                self.assertLessEqual(set(kept),{'.lock','owner.json'},kept)

    def test_shutdown_requires_acknowledgement_and_waits_for_workers(self):
        stopped=Event();cancelled=Event()
        control=ShutdownController(self.runtime,cancelled.set,lambda:None,stopped.set)
        with self.assertRaises(ValueError):control.request(False)
        self.assertFalse(control.requested.is_set());self.assertTrue(self.runtime.path.exists())
        control.request(True);control.thread.join(5)
        self.assertTrue(stopped.is_set());self.assertTrue(cancelled.is_set());self.assertEqual(control.status()['phase'],'complete')
        self.assertFalse(self.runtime.path.exists());self.assertFalse(json.loads((self.root/'cleanup-last.json').read_text())['originals_modified'])

    def test_cleanup_failure_keeps_app_open_for_retry(self):
        stopped=Event();control=ShutdownController(self.runtime,lambda:None,lambda:None,stopped.set)
        with patch.object(self.runtime,'cleanup',side_effect=OSError('file busy')):
            control.request(True);control.thread.join(5)
        self.assertEqual(control.status()['phase'],'error');self.assertFalse(stopped.is_set())
        control.request(True);control.thread.join(5);self.assertTrue(stopped.is_set())

    def test_copies_are_removed_before_the_cache_and_a_failed_cache_or_record_still_stops(self):
        # A full disk (#222): the copies are what frees space, and the rest is best-effort.
        faults=(OSError(errno.ENOSPC,'No space left on device'),sqlite3.OperationalError('disk I/O error'))
        for fault in faults:
            for record_fails in (False,True):
                with self.subTest(fault=type(fault).__name__,record_fails=record_fails):
                    runtime=TemporaryWorkspace(self.root);self.addCleanup(runtime.best_effort_cleanup)
                    (runtime.folder('upload')/'master.db').write_bytes(b'synthetic copy')
                    (self.root/'cleanup-last.json').unlink(missing_ok=True)
                    seen=[]
                    def clean_cache():
                        seen.append(runtime.path.exists());raise fault
                    stopped=Event();control=ShutdownController(runtime,lambda:None,clean_cache,stopped.set)
                    record=patch('report_files.os.fsync',side_effect=OSError(errno.ENOSPC,'No space left on device')) if record_fails else nullcontext()
                    with record,patch('shutdown_cleanup.time.sleep'):
                        control.request(True);control.thread.join(5)
                    self.assertEqual(seen,[False]);self.assertFalse(runtime.path.exists());self.assertTrue(stopped.is_set())
                    status=control.status();self.assertEqual(status['phase'],'complete')
                    self.assertIn('MusicBrainz response cache was not cleared',status['message'])
                    self.assertEqual(len(status['warnings']),2 if record_fails else 1)
                    self.assertEqual((self.root/'cleanup-last.json').exists(),not record_fails)
                    self.assertEqual([p.name for p in self.root.iterdir() if p.name.endswith('.tmp')],[])

    def test_termination_request_stops_even_when_the_copies_cannot_be_removed(self):
        stopped=Event();control=ShutdownController(self.runtime,lambda:None,lambda:None,stopped.set)
        with patch.object(self.runtime,'cleanup',side_effect=OSError(errno.ENOSPC,'No space left on device')):
            control.request(True,'operating system termination',force=True);control.thread.join(5)
        self.assertTrue(stopped.is_set());self.assertEqual(control.status()['phase'],'stopped')
        self.assertIn('removed at the next start',control.status()['message'])

    def test_termination_during_a_running_cleanup_turns_its_failure_into_a_stop(self):
        release=Event();entered=Event();stopped=Event()
        def blocked_cleanup():
            entered.set();release.wait(5);raise OSError('file busy')
        control=ShutdownController(self.runtime,lambda:None,lambda:None,stopped.set)
        with patch.object(self.runtime,'cleanup',side_effect=blocked_cleanup):
            control.request(True);self.assertTrue(entered.wait(5))
            control.request(True,'operating system termination',force=True);release.set();control.thread.join(5)
        self.assertTrue(stopped.is_set());self.assertEqual(control.status()['phase'],'stopped')

    def test_termination_after_a_failed_cleanup_recorded_its_error_still_stops(self):
        # The failed run has recorded 'error' and released the lock but has not yet returned.
        stopped=Event();finishing=Event();self.addCleanup(finishing.set)
        control=ShutdownController(self.runtime,lambda:None,lambda:None,stopped.set)
        old=Thread(target=finishing.wait,args=(5,),daemon=True);old.start()
        control.thread=old;control.state.update(phase='error',message='Cleanup did not finish: file busy. The app remains open; retry cleanup.')
        with patch.object(self.runtime,'cleanup',side_effect=OSError(errno.ENOSPC,'No space left on device')):
            control.request(True,'operating system termination',force=True)
            self.assertIsNot(control.thread,old);control.thread.join(5)
        self.assertTrue(stopped.is_set());self.assertEqual(control.status()['phase'],'stopped')

    def test_identity_is_written_only_while_the_lock_is_held(self):
        write=Path.write_text;held=[]
        def checking(path,*arguments,**options):
            if path.name=='owner.json':held.append(file_lock(path.parent/'.lock'))
            return write(path,*arguments,**options)
        with patch('temporary_files.Path.write_text',checking):
            runtime=TemporaryWorkspace(self.root);self.addCleanup(runtime.best_effort_cleanup)
        self.assertEqual(held,[None])

    def test_a_start_that_cannot_write_its_identity_leaves_no_folder(self):
        before=set(self.runtime.parent.iterdir())
        with patch('temporary_files.Path.write_text',side_effect=OSError(errno.ENOSPC,'No space left on device')):
            with self.assertRaises(OSError):TemporaryWorkspace(self.root)
        self.assertEqual(set(self.runtime.parent.iterdir()),before)

    def test_a_folder_with_an_empty_or_cut_short_identity_is_recovered_unless_its_lock_is_held(self):
        cases={'0'*32:(b'',False),'1'*32:(b'{"owner":',False),'2'*32:(b'',True),'3'*32:(b' \n',False),'4'*32:(b'',None)}
        held=[]
        for name,(identity,lock) in cases.items():
            folder=self.runtime.parent/name;folder.mkdir();(folder/'owner.json').write_bytes(identity)
            (folder/'master.db').write_bytes(b'synthetic copy')
            if lock is not None:
                (folder/'.lock').write_bytes(b'0')
                if lock:held.append(file_lock(folder/'.lock'))
        for stream in held:self.addCleanup(stream.close)
        not_hex=self.runtime.parent/('g'*32);not_hex.mkdir();(not_hex/'owner.json').write_bytes(b'')
        valid_without_lock=self.runtime.parent/('5'*32);valid_without_lock.mkdir()
        (valid_without_lock/'owner.json').write_text(json.dumps({'owner':OWNER,'id':valid_without_lock.name}))
        recovered=TemporaryWorkspace(self.root);self.addCleanup(recovered.best_effort_cleanup)
        self.assertEqual(sorted(recovered.recovered),['0'*32,'1'*32,'3'*32,'4'*32])
        self.assertTrue((self.runtime.parent/('2'*32)/'master.db').exists())
        self.assertTrue(not_hex.exists());self.assertTrue(valid_without_lock.exists());self.assertTrue(self.runtime.path.exists())

    def test_a_folder_whose_identity_is_not_this_apps_is_kept(self):
        # Only an identity cut short by a full disk or a kill marks an abandoned start (#223).
        def folder(name,identity,lock):
            path=self.runtime.parent/name;path.mkdir();(path/'owner.json').write_bytes(identity)
            (path/'master.db').write_bytes(b'synthetic copy')
            if lock:(path/'.lock').write_bytes(b'0')
            return path
        cut=json.dumps({'owner':OWNER,'id':'b'*32})[:30].encode()
        kept=[
            folder('c'*32,json.dumps({'owner':'Other tool','id':'c'*32}).encode(),False),
            folder('d'*32,b'[]',True),
            folder('e'*32,json.dumps({'owner':OWNER,'id':'0'*32}).encode(),True),
            folder('f'*32,json.dumps({'owner':OWNER,'id':'0'*32})[:-5].encode(),False),
            folder('ab'*16,b'\xff\xfe{\x00',False),
        ]
        removed=folder('b'*32,cut,False)
        recovered=TemporaryWorkspace(self.root);self.addCleanup(recovered.best_effort_cleanup)
        self.assertEqual(recovered.recovered,['b'*32]);self.assertFalse(removed.exists())
        for path in kept:self.assertTrue((path/'master.db').exists(),path.name)


    def test_a_folder_holding_only_an_old_free_lock_is_recovered(self):
        # A start killed between creating its lock and writing its identity (#223).
        old=time.time()-3600
        def lock_only(name,age):
            folder=self.runtime.parent/name;folder.mkdir();(folder/'.lock').write_bytes(b'0')
            os.utime(folder/'.lock',(age,age));return folder
        abandoned=lock_only('6'*32,old);empty_lock=lock_only('7'*32,old);(empty_lock/'.lock').write_bytes(b'');os.utime(empty_lock/'.lock',(old,old))
        fresh=lock_only('8'*32,time.time())
        held=lock_only('9'*32,old);stream=file_lock(held/'.lock');self.addCleanup(stream.close)
        with_data=lock_only('a'*32,old);(with_data/'master.db').write_bytes(b'synthetic copy')
        recovered=TemporaryWorkspace(self.root);self.addCleanup(recovered.best_effort_cleanup)
        self.assertEqual(sorted(recovered.recovered),['6'*32,'7'*32])
        self.assertFalse(abandoned.exists());self.assertFalse(empty_lock.exists())
        self.assertTrue(fresh.exists());self.assertTrue(held.exists());self.assertTrue((with_data/'master.db').exists())

    def test_a_lock_that_cannot_be_written_is_closed_before_the_error_is_raised(self):
        # On Windows an open stream keeps the folder of a failed start from being removed.
        class Stream:
            closed=False
            def seek(self,*_arguments):return 0
            def write(self,_data):raise OSError(errno.ENOSPC,'No space left on device')
            def close(self):self.closed=True
        stream=Stream()
        with patch('temporary_files.Path.open',return_value=stream),self.assertRaises(OSError):file_lock(self.root/'new.lock')
        self.assertTrue(stream.closed)

class ResumeIdentityTests(unittest.TestCase):
    def test_reattached_pair_ignores_filename_but_detects_changed_metadata(self):
        import zipfile,shutil
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);xml=root/'first.xml';zip=root/'first.zip';xml.write_text('<collection/>')
            with zipfile.ZipFile(zip,'w') as z:z.writestr('master.db',b'native database');z.writestr('analysis',b'assets')
            identity=pair_signature(zip,xml)
            newzip=root/'renamed.zip';newxml=root/'renamed.xml';shutil.copyfile(zip,newzip);shutil.copyfile(xml,newxml)
            self.assertEqual(identity,pair_signature(newzip,newxml));newxml.write_text('<changed/>')
            self.assertNotEqual(identity,pair_signature(newzip,newxml))

    def test_reattach_preserves_workspace_identity_and_rejects_other_snapshots(self):
        import app as application
        import zipfile
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);sid='b'*32;folder=root/sid;folder.mkdir();catalog=folder/'catalog.sqlite3';catalog.write_bytes(b'saved review metadata')
            xml=root/'original.xml';xml.write_text('<collection/>');backup=root/'original.zip'
            with zipfile.ZipFile(backup,'w') as z:z.writestr('master.db',b'native database')
            state={'metadata':{'source':str(catalog),'pair_signature':pair_signature(backup,xml)},'decisions':{'pair':{'action':'merge','keeper':'one'}}}
            saved=folder/'state.json';saved.write_text(json.dumps(state))
            with patch.object(application,'DATA',root),patch.object(application,'load_session',return_value={'session':sid}) as load:
                result=application.reattach_inputs(sid,{'zip':backup,'xml':xml},lambda *_:None,'linked')
                self.assertEqual(result['session'],sid);self.assertEqual(load.call_args.args[1],sid)
                xml.write_text('<different/>')
                with self.assertRaisesRegex(ValueError,'differ'):application.reattach_inputs(sid,{'zip':backup,'xml':xml},lambda *_:None,'linked')
            self.assertEqual(json.loads(saved.read_text())['decisions'],state['decisions'])


@unittest.skipIf(sys.platform=='win32','Console signals are tested on Linux/macOS; Windows uses acknowledged HTTP shutdown')
class ConsoleShutdownTests(unittest.TestCase):
    def test_first_ctrl_c_warns_and_second_cleans_then_exits(self):
        with tempfile.TemporaryDirectory() as temp:
            data=Path(temp);report=data/'saved-report.json';report.write_text('keep')
            process=subprocess.Popen([sys.executable,str(Path(__file__).parent/'desktop_launcher.py'),'--no-browser','--port','0'],
                                     env={**os.environ,'LIBRARY_WORKBENCH_DATA_DIR':str(data)},stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True)
            try:
                deadline=time.monotonic()+60
                while not (data/'instance.json').exists() and process.poll() is None and time.monotonic()<deadline:time.sleep(.05)
                if not (data/'instance.json').exists():
                    if process.poll() is None:process.terminate()
                    try:output=process.communicate(timeout=5)[0]
                    except subprocess.TimeoutExpired:process.kill();output=process.communicate()[0]
                    log=(data/'application.log').read_text() if (data/'application.log').exists() else 'No application log was created'
                    self.fail('Console app did not start; exit='+str(process.returncode)+'\n'+output+'\n'+log)
                base=json.loads((data/'instance.json').read_text())['url']
                with urllib.request.urlopen(base+'/api/cleanup',timeout=5) as response:temporary=json.load(response)['directory']
                process.send_signal(signal.SIGINT);time.sleep(.1)
                self.assertIsNone(process.poll());self.assertTrue(Path(temporary).is_dir())
                with urllib.request.urlopen(base+'/api/status',timeout=5) as response:self.assertEqual(json.load(response)['cleanup']['phase'],'running')
                process.send_signal(signal.SIGINT);output=process.communicate(timeout=15)[0]
                self.assertEqual(process.returncode,0,output);self.assertIn('Press Ctrl+C again to confirm',output)
                self.assertFalse(Path(temporary).exists());self.assertEqual(report.read_text(),'keep')
            finally:
                if process.poll() is None:
                    process.terminate()
                    try:process.communicate(timeout=10)
                    except subprocess.TimeoutExpired:process.kill();process.communicate()


if __name__=='__main__':unittest.main()

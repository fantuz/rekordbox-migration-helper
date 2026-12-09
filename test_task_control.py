from test_support import workspace_client
import unittest
from unittest.mock import patch
from task_control import TaskControl, OperationCancelled
import app as application


class CancellationTests(unittest.TestCase):
    def test_checkpoints_and_published_result(self):
        control=TaskControl();control.checkpoint(0);control.cancel()
        with self.assertRaises(OperationCancelled):control.checkpoint(75)
        control.checkpoint(100)

    def test_cancel_requires_local_token_and_preserves_other_tasks(self):
        first,second=TaskControl(),TaskControl()
        with patch.object(application,'tasks',{'one':{'status':'running'},'two':{'status':'running'}}),patch.object(application,'task_controls',{'one':first,'two':second}):
            client=workspace_client(application)
            self.assertEqual(client.post('/api/tasks/one/cancel').status_code,403)
            response=client.post('/api/tasks/one/cancel',json={},headers={'X-Workbench-Token':application.TOKEN})
            self.assertTrue(response.json['cancel_requested']);self.assertTrue(first.event.is_set())
            self.assertFalse(second.event.is_set())
            self.assertEqual(application.tasks['two'],{'status':'running'})

    def test_late_cancel_reports_completion(self):
        with patch.object(application,'tasks',{'done':{'status':'complete','result':{'id':'kept'}}}),patch.object(application,'task_controls',{}):
            response=workspace_client(application).post('/api/tasks/done/cancel',json={},headers={'X-Workbench-Token':application.TOKEN})
            self.assertEqual(response.json['status'],'complete');self.assertFalse(response.json['cancel_requested'])
            self.assertEqual(application.tasks['done']['result'],{'id':'kept'})


class QueuedPool:
    def submit(self,work):self.work=work


class TaskLifecycleTests(unittest.TestCase):
    def setUp(self):
        from contextlib import nullcontext
        for patcher in (patch.object(application,'tasks',{}),patch.object(application,'task_controls',{}),
                        patch.object(application.TEMPORARY,'operation',side_effect=lambda:nullcontext())):
            patcher.start();self.addCleanup(patcher.stop)
        self.pool=QueuedPool()

    def test_cloud_activity_is_local_transient_and_keeps_exact_page_counts(self):
        from cloud_progress import CloudProgress
        client=workspace_client(application)
        def work(report):
            report(5,CloudProgress('Dropbox','Reading folder metadata',unit='entries',completed=85,pages=2))
            report(70,CloudProgress('Dropbox','Matching library paths',unit='tracks',completed=100,total=251,
                                   item='C:/private/old-user/Band\u200d mix\u202e.mp3'))
            local=client.get('/api/tasks/'+job)
            self.assertEqual(local.headers['Cache-Control'],'no-store')
            self.assertEqual(local.json['cloud_progress'],{'provider':'Dropbox','phase':'Matching library paths',
                'unit':'tracks','completed':100,'total':251,'pages':2,'entries':85,'item':'Band\u200d mix.mp3'})
            remote=client.get('/api/tasks/'+job,environ_overrides={'REMOTE_ADDR':'192.0.2.13'})
            self.assertNotIn('cloud_progress',remote.json);self.assertNotIn('Band',remote.get_data(as_text=True))
        job=application.launch(work,'Check metadata',self.pool);self.pool.work()
        terminal=client.get('/api/tasks/'+job).json
        self.assertEqual(terminal['status'],'complete',terminal);self.assertNotIn('cloud_progress',terminal)

    def test_cancel_queued_task_never_starts_work_and_releases_control(self):
        from unittest.mock import Mock
        work=Mock();job=application.launch(work,'Queued',self.pool)
        application.task_controls[job].cancel();self.pool.work()
        work.assert_not_called();self.assertEqual(application.tasks[job]['status'],'cancelled')
        self.assertNotIn(job,application.task_controls)

    def test_cancel_running_task_stops_at_checkpoint_and_keeps_completed_decisions(self):
        retained=[]
        def work(progress):
            retained.append('saved decision');application.task_controls[job].cancel();progress(40,'Next checkpoint')
            self.fail('Cancelled work must stop at its checkpoint')
        job=application.launch(work,'Working',self.pool);self.pool.work()
        self.assertEqual(application.tasks[job]['status'],'cancelled');self.assertEqual(retained,['saved decision'])
        self.assertNotIn(job,application.task_controls)

    def test_cancel_after_publication_keeps_completed_result_visible(self):
        def work(progress):
            application.task_controls[job].cancel();progress(100,'Published')
            return {'id':'deliberate-export'}
        job=application.launch(work,'Exporting',self.pool);self.pool.work()
        self.assertEqual(application.tasks[job]['status'],'complete')
        self.assertEqual(application.tasks[job]['result'],{'id':'deliberate-export'})
        self.assertNotIn(job,application.task_controls)

    def test_work_error_releases_only_its_own_control(self):
        other=TaskControl();application.task_controls['other']=other
        def work(progress):raise ValueError('Synthetic failure')
        job=application.launch(work,'Working',self.pool);self.pool.work()
        self.assertEqual(application.tasks[job]['status'],'error');self.assertNotIn(job,application.task_controls)
        self.assertIs(application.task_controls['other'],other);self.assertFalse(other.event.is_set())


class WaitingJobTests(unittest.TestCase):
    """Real single-worker pools: the first job holds the worker until the test releases it."""

    def setUp(self):
        from concurrent.futures import ThreadPoolExecutor
        from contextlib import nullcontext
        from threading import Event
        for patcher in (patch.object(application,'tasks',{}),patch.object(application,'task_controls',{}),
                        patch.object(application,'pool_jobs',{}),
                        patch.object(application.TEMPORARY,'operation',side_effect=lambda:nullcontext())):
            patcher.start();self.addCleanup(patcher.stop)
        self.pool=ThreadPoolExecutor(max_workers=1);self.gate=Event();self.started=Event()
        self.addCleanup(lambda:(self.gate.set(),self.pool.shutdown(wait=True)))
        self.client=workspace_client(application);self.headers={'X-Workbench-Token':application.TOKEN}
        def hold(progress):
            self.started.set()
            if not self.gate.wait(10):raise AssertionError('The test never released the first job')
            return 'first result'
        self.first=application.launch(hold,'Comparing media folders',self.pool)
        self.assertTrue(self.started.wait(10))

    def state(self,job):return self.client.get('/api/tasks/'+job).json
    def finish(self):
        self.gate.set();self.pool.shutdown(wait=True)

    def test_a_job_behind_another_says_what_it_is_waiting_for(self):
        second=application.launch(lambda progress:'second result','Preparing an offline summary',self.pool)
        third=application.launch(lambda progress:'third result','Capturing a snapshot',self.pool)
        running=self.state(self.first)
        self.assertEqual((running['status'],running['message']),('running','Comparing media folders'))
        self.assertNotIn('queued',running);self.assertNotIn('waiting_for',running)
        waiting=self.state(second)
        self.assertEqual((waiting['status'],waiting['queued'],waiting['ahead'],waiting['waiting_for']),
                         ('running',True,1,'Comparing media folders'))
        self.assertEqual(waiting['message'],'Waiting for: Comparing media folders')
        self.assertEqual((self.state(third)['ahead'],self.state(third)['waiting_for']),(2,'Comparing media folders'))
        self.finish()
        for job,result in ((self.first,'first result'),(second,'second result'),(third,'third result')):
            done=self.state(job)
            self.assertEqual((done['status'],done['result']),('complete',result))
            self.assertNotIn('queued',done);self.assertNotIn('waiting_for',done);self.assertNotIn('ahead',done)
        self.assertEqual(application.pool_jobs,{})

    def test_a_started_job_shows_its_own_message_again(self):
        from threading import Event
        began,release=Event(),Event()
        def work(progress):
            began.set();release.wait(10);return 'ok'
        second=application.launch(work,'Preparing an offline summary',self.pool)
        self.assertEqual(self.state(second)['message'],'Waiting for: Comparing media folders')
        self.gate.set();self.assertTrue(began.wait(10))
        started=self.state(second)
        self.assertEqual((started['status'],started['message']),('running','Preparing an offline summary'))
        self.assertNotIn('queued',started)
        release.set()

    def test_a_waiting_job_is_cancelled_at_once_and_never_starts(self):
        from unittest.mock import Mock
        work,finished=Mock(),Mock()
        second=application.launch(work,'Preparing an offline summary',self.pool,on_finished=finished)
        third=application.launch(lambda progress:'third result','Capturing a snapshot',self.pool)
        response=self.client.post('/api/tasks/'+second+'/cancel',json={},headers=self.headers)
        # The first job still holds the worker; the cancelled one is already settled.
        self.assertFalse(self.gate.is_set())
        self.assertEqual((response.status_code,response.json['status']),(200,'cancelled'))
        self.assertEqual(self.state(second)['status'],'cancelled');self.assertNotIn('queued',self.state(second))
        finished.assert_called_once_with('cancelled');self.assertNotIn(second,application.task_controls)
        self.assertEqual(self.state(third)['ahead'],1)
        self.finish()
        work.assert_not_called();finished.assert_called_once_with('cancelled')
        self.assertEqual(self.state(third)['status'],'complete');self.assertEqual(self.state(self.first)['status'],'complete')

    def test_jobs_on_another_pool_do_not_wait(self):
        from concurrent.futures import ThreadPoolExecutor
        other=ThreadPoolExecutor(max_workers=1);self.addCleanup(lambda:other.shutdown(wait=True))
        job=application.launch(lambda progress:'network result','Looking up public metadata',other)
        other.shutdown(wait=True)
        done=self.state(job)
        self.assertEqual((done['status'],done['result']),('complete','network result'));self.assertNotIn('queued',done)


class IndependentReportTests(unittest.TestCase):
    def setUp(self):
        from concurrent.futures import ThreadPoolExecutor
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from temporary_files import TemporaryWorkspace
        from shutdown_cleanup import ShutdownController
        from threading import Event

        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.runtime = TemporaryWorkspace(self.root)
        self.addCleanup(self.runtime.best_effort_cleanup)
        self.stopped = Event()
        self.shutdown = ShutdownController(self.runtime, lambda:None, lambda:None, self.stopped.set)
        self.writer = ThreadPoolExecutor(max_workers=1)
        self.reports = ThreadPoolExecutor(max_workers=1)
        for name, value in (('DATA',self.root),('TEMPORARY',self.runtime),('executor',self.writer),
                            ('report_executor',self.reports),('shutdown',self.shutdown),
                            ('tasks',{}),('pool_jobs',{}),('task_controls',{}),('sessions',{}),('active',None)):
            p=patch.object(application,name,value)
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self.reports.shutdown)
        self.addCleanup(self.writer.shutdown)
        self.gate = Event()
        self.addCleanup(self.gate.set)
        self.client = workspace_client(application)
        self.headers = {'X-Workbench-Token':application.TOKEN}

    def discovery(self):
        return self.client.post('/api/discovery/scan',json={'roots':[str(self.root/'fixture')]},headers=self.headers)

    def state(self,job):
        return self.client.get('/api/tasks/'+job).json

    def test_discovery_and_frozen_export_do_not_wait_for_serial_writer(self):
        from threading import Event
        from workbench_store import Store
        begun = Event()
        def writer(progress):
            begun.set()
            if not self.gate.wait(5):
                raise AssertionError('Test did not release the writer')
            return 'writer'
        blocking = application.launch(writer,'Importing original files')
        self.assertTrue(begun.wait(2))
        other = application.launch(lambda progress:'next writer','Resuming saved workspace')
        (self.root/'fixture').mkdir()
        original = self.root/'fixture'/'master.db'
        original.write_bytes(b'known original')
        requested = self.discovery()
        self.assertEqual(requested.status_code,200,requested.json)
        discovery = requested.json['job']
        # A completion event via the Future of a temporary no-op does not use a
        # Workbench job slot and proves the preceding report left its lease.
        self.reports.submit(lambda:None).result(timeout=3)
        report = self.state(discovery)
        self.assertEqual(report['status'],'complete',report)
        self.assertNotIn('queued',report)
        self.assertFalse(report['result']['source_writes'])
        self.assertTrue((self.root/'discovery'/(report['result']['id']+'.json')).is_file())
        self.assertEqual(original.read_bytes(),b'known original')
        self.assertTrue(self.state(other)['queued'])
        self.assertEqual(self.state(blocking)['status'],'running')

        saved = Store(self.root/'workbench-sidecar.sqlite3').save_snapshot(
            {'schema':1,'scope_key':'fixture','tracks':[{'id':'a','title':'One frozen track'}]},'Fixture')
        requested = self.client.post('/api/quick-export',json={'source':'lab:'+saved['id']},headers=self.headers)
        self.assertEqual(requested.status_code,200,requested.json)
        self.reports.submit(lambda:None).result(timeout=4)
        report = self.state(requested.json['job'])
        self.assertEqual(report['status'],'complete',report)
        self.assertEqual(report['result']['tracks'],1)
        self.assertTrue(self.state(other)['queued'])
        self.assertEqual(self.state(blocking)['status'],'running')

    def test_cancelled_report_admission_is_retained_until_worker_observes_cancellation(self):
        from unittest.mock import Mock
        controlled = QueuedPool()
        (self.root/'fixture').mkdir()
        with (patch.object(application,'report_executor',controlled),
              patch.object(application,'discover_scan',Mock()) as scan):
            first = self.discovery()
            self.assertEqual(first.status_code,200,first.json)
            job = first.json['job']
            self.assertNotIn('_future',application.tasks[job])
            for _ in range(3):
                self.assertEqual(self.discovery().status_code,409)
            cancel = self.client.post('/api/tasks/'+job+'/cancel',headers=self.headers)
            self.assertTrue(cancel.json['cancel_requested'])
            self.assertEqual(self.discovery().status_code,409)
            self.assertEqual(len(application.tasks),1)
            controlled.work()
            self.assertEqual(self.state(job)['status'],'cancelled')
            scan.assert_not_called()
            self.assertEqual(self.discovery().status_code,200)
            # Settle the newly admitted fixture job without leaving a holder.
            self.shutdown.requested.set()
            controlled.work()

    def test_stop_after_report_publication_preserves_success(self):
        from task_control import IndependentReport
        published = self.root/'saved-report.json'
        def report(progress):
            published.write_text('{}')
            self.shutdown.requested.set()
            progress(100,'Report published')
            return {'published':True}
        job = application.launch_report(report,'Working on report',IndependentReport.DISCOVERY)
        self.reports.submit(lambda:None).result(timeout=3)
        task = self.state(job)
        self.assertEqual(task['status'],'complete',task)
        self.assertEqual(task['result'],{'published':True})
        self.assertTrue(published.is_file())

    def test_stop_waits_for_report_lease_and_report_ends_at_checkpoint(self):
        from threading import Event
        from task_control import IndependentReport
        ready, cancellation = Event(), Event()
        def scan(progress):
            (self.runtime.folder('report')/'lease.txt').write_text('held')
            ready.set()
            if not self.gate.wait(5):
                raise AssertionError('Test did not release the report')
            try:
                progress(50,'Checking independent report')
            except OperationCancelled:
                cancellation.set()
                raise
        job = application.launch_report(scan,'Working on report',IndependentReport.DISCOVERY)
        self.assertTrue(ready.wait(2))
        self.shutdown.request(True)
        try:
            self.assertTrue(self.runtime.path.is_dir())
            self.assertFalse(self.stopped.is_set())
        finally:
            self.gate.set()
        self.shutdown.thread.join(4)
        self.assertTrue(cancellation.is_set())
        self.assertTrue(self.stopped.is_set())
        self.assertFalse(self.runtime.path.exists())
        self.assertEqual(self.state(job)['status'],'cancelled')
        self.assertEqual(application.pool_jobs,{})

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


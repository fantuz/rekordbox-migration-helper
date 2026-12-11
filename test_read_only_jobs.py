"""Read-only jobs run beside the single writer job without sharing its queue (#191)."""
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import patch

import app as application


class ReadOnlyLaneTests(unittest.TestCase):
    def setUp(self):
        self.writer = ThreadPoolExecutor(max_workers=1)
        self.readers = ThreadPoolExecutor(max_workers=2)
        self.gate = Event()
        for name, value in (('executor', self.writer), ('read_executor', self.readers), ('tasks', {}),
                            ('pool_jobs', {}), ('task_controls', {})):
            patcher = patch.object(application, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.addCleanup(self.writer.shutdown)
        self.addCleanup(self.readers.shutdown)
        self.addCleanup(self.gate.set)

    def wait_for(self, job, status):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if application.tasks[job]['status'] == status:
                return
            time.sleep(.01)
        self.fail((job, application.tasks[job]))

    def test_reads_do_not_wait_for_the_writer(self):
        started = Event()
        blocker = application.launch(lambda progress: (started.set(), self.gate.wait(5)), 'Writer')
        self.assertTrue(started.wait(2))
        job = application.launch(lambda progress: 'done', 'Read', read_only=True)
        self.wait_for(job, 'complete')
        self.assertEqual(application.tasks[blocker]['status'], 'running')
        self.assertIsNone(application.waiting(job))

    def test_third_read_waits_and_reports_one_job_ahead(self):
        hold = Event()
        started = [Event(), Event()]
        for index in range(2):
            application.launch(lambda progress, i=index: (started[i].set(), hold.wait(5)), 'Read %d' % index, read_only=True)
        self.assertTrue(all(event.wait(2) for event in started))
        third = application.launch(lambda progress: 'done', 'Third read', read_only=True)
        state = application.waiting(third)
        self.assertEqual((state['queued'], state['ahead']), (True, 1))
        hold.set()
        self.wait_for(third, 'complete')

    def test_a_waiting_read_can_be_cancelled_without_touching_the_writer(self):
        hold = Event()
        started = [Event(), Event()]
        for index in range(2):
            application.launch(lambda progress, i=index: (started[i].set(), hold.wait(5)), 'Read %d' % index, read_only=True)
        self.assertTrue(all(event.wait(2) for event in started))
        waiting = application.launch(lambda progress: 'never', 'Waiting read', read_only=True)
        application.task_controls[waiting].cancel()
        hold.set()
        deadline = time.monotonic() + 5
        while application.tasks[waiting]['status'] == 'running' and time.monotonic() < deadline:
            time.sleep(.01)
        self.assertEqual(application.tasks[waiting]['status'], 'cancelled')


if __name__ == '__main__':
    unittest.main()

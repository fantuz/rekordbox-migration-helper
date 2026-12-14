"""#282: memory facts for the log, and a request that runs out of memory frees the caches."""

import logging
import unittest
import unittest.mock
from unittest.mock import patch

import app as application
import resource_policy


class MemoryFactsTests(unittest.TestCase):
    def test_the_process_memory_is_read_on_this_system(self):
        facts = resource_policy.process_memory()
        self.assertGreater(facts['rss'], 0)
        self.assertGreaterEqual(facts['peak'], facts['rss'])

    def test_the_summary_names_the_budget_its_source_and_the_computer(self):
        line = resource_policy.summary()
        self.assertRegex(
            line, r'memory budget [0-9.]+ GiB \((default|chosen in Settings|LIBRARY_WORKBENCH_MEMORY_GIB)\)'
        )
        self.assertRegex(line, r'computer memory ([0-9.]+ GiB|unknown)')

    def test_the_budget_source_follows_a_choice(self):
        self.addCleanup(resource_policy.choose, None)
        resource_policy.choose(1)
        self.assertIn('(chosen in Settings)', resource_policy.summary())


class OutOfMemoryReplyTests(unittest.TestCase):
    def setUp(self):
        self.client = application.app.test_client()

    def test_a_request_that_runs_out_of_memory_frees_the_caches_and_says_so(self):
        def exhausted():
            raise MemoryError()

        with (
            patch.dict(application.app.view_functions, {'status': exhausted}),
            patch('shared_library.clear') as cleared,
            self.assertLogs('app', logging.ERROR) as logged,
        ):
            response = self.client.get('/api/status')
        self.assertEqual(response.status_code, 503)
        self.assertIn('ran short of memory', response.json['error'])
        self.assertEqual(
            response.json['error_key'],
            'Library Workbench ran short of memory. It released its caches; try again. Closing other programs helps.',
        )
        self.assertTrue(response.json['reference'])
        cleared.assert_called_once()
        self.assertRegex(logged.output[0], r'Out of memory [0-9a-f]{8} on GET /api/status; process memory [0-9.]+ MiB')


if __name__ == '__main__':
    unittest.main()


class StartupLineTests(unittest.TestCase):
    def test_starting_the_background_work_logs_the_version_and_memory(self):
        fake = unittest.mock.MagicMock()
        fake.return_value.start.return_value = fake
        previous = application.HISTORY_WATCHER
        application.HISTORY_WATCHER = None
        self.addCleanup(setattr, application, 'HISTORY_WATCHER', previous)
        with patch('history_watch.Watcher', fake), self.assertLogs('app', logging.INFO) as logged:
            application.start_history_watcher()
        self.assertRegex(logged.output[0], r'Library Workbench [0-9]+\.[0-9]+\.[0-9]+ started; .*memory budget')

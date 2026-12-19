"""#252: start-up paths of the desktop launcher that other tests leave out.

Locks, a second launch, the helper environment, the packaged smoke test, signals and the Windows-only
branches, which run here against fakes of the Windows modules. Nothing opens a browser or a dialog.
"""

import contextlib
import ctypes
import errno
import io
import json
import os
from pathlib import Path
import signal
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

import desktop_launcher


class Answer(io.BytesIO):
    """What urlopen returns: a readable body that is also a context manager."""

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def temporary_folder(test):
    folder = tempfile.TemporaryDirectory()
    test.addCleanup(folder.cleanup)
    return Path(folder.name).resolve()


@unittest.skipIf(os.name == 'nt', 'POSIX advisory locks')
class LockTests(unittest.TestCase):
    def test_a_second_launch_cannot_take_the_lock_until_the_first_releases_it(self):
        lock = temporary_folder(self) / 'desktop.lock'
        first = desktop_launcher.acquire_lock(lock)
        self.assertIsNotNone(first)
        self.assertEqual(lock.read_bytes(), b'0')
        self.assertIsNone(desktop_launcher.acquire_lock(lock))
        first.close()
        again = desktop_launcher.acquire_lock(lock)
        self.assertIsNotNone(again)
        again.close()
        # The marker byte is written once, not at every launch.
        self.assertEqual(lock.read_bytes(), b'0')

    def test_windows_locks_one_byte_and_a_refusal_closes_the_file(self):
        lock = temporary_folder(self) / 'desktop.lock'
        calls = []

        def locking(descriptor, mode, size):
            calls.append((mode, size))
            if len(calls) == 2:
                raise OSError(errno.EACCES, 'Synthetic lock held by another launch')

        msvcrt = SimpleNamespace(LK_NBLCK=2, locking=locking)
        with patch.dict(sys.modules, {'msvcrt': msvcrt}), patch.object(desktop_launcher.os, 'name', 'nt'):
            held = desktop_launcher.acquire_lock(lock)
            self.assertIsNotNone(held)
            self.assertIsNone(desktop_launcher.acquire_lock(lock))
        held.close()
        self.assertEqual(calls, [(2, 1), (2, 1)])


class SecondLaunchTests(unittest.TestCase):
    def setUp(self):
        self.instance = temporary_folder(self) / 'instance.json'

    def answer(self, body):
        return patch.object(desktop_launcher.urllib.request, 'urlopen', return_value=Answer(json.dumps(body).encode()))

    def test_a_running_workbench_is_found_from_its_instance_file(self):
        self.instance.write_text(json.dumps({'url': 'http://127.0.0.1:8766', 'pid': 1}), encoding='utf-8')
        with self.answer({'app_id': 'library-workbench'}) as opened:
            self.assertEqual(desktop_launcher.existing_instance(self.instance), 'http://127.0.0.1:8766')
        self.assertEqual(opened.call_args.args[0], 'http://127.0.0.1:8766/api/status')
        self.assertEqual(opened.call_args.kwargs['timeout'], 2)

    def test_another_program_a_missing_file_or_a_broken_file_is_not_a_running_workbench(self):
        self.assertIsNone(desktop_launcher.existing_instance(self.instance))
        self.instance.write_text(json.dumps({'url': 'http://127.0.0.1:8765'}), encoding='utf-8')
        with self.answer({'app_id': 'another-program'}):
            self.assertIsNone(desktop_launcher.existing_instance(self.instance))
        # JSON that is not an object with a text address raised TypeError and ended the second launch with an error.
        for text in ('not json', '{}', '[]', '5', '{"url": null}', '{"url": 8765}'):
            with self.subTest(text=text):
                self.instance.write_text(text, encoding='utf-8')
                self.assertIsNone(desktop_launcher.existing_instance(self.instance))
        self.instance.write_text(json.dumps({'url': 'http://127.0.0.1:8765'}), encoding='utf-8')
        with patch.object(desktop_launcher.urllib.request, 'urlopen', side_effect=OSError('refused')):
            self.assertIsNone(desktop_launcher.existing_instance(self.instance))

    def launch(self, argv, found):
        data = temporary_folder(self)
        printed = io.StringIO()
        with (
            patch.object(sys, 'argv', ['Library Workbench', *argv]),
            patch.dict(os.environ, {'LIBRARY_WORKBENCH_DATA_DIR': str(data)}),
            patch.object(desktop_launcher, 'acquire_lock', return_value=None),
            patch.object(desktop_launcher, 'existing_instance', side_effect=found) as asked,
            patch.object(desktop_launcher.time, 'sleep') as slept,
            patch.object(desktop_launcher, 'open_browser') as browser,
            patch.object(desktop_launcher, 'alert') as alert,
            patch.object(desktop_launcher, 'serve_application') as serve,
            contextlib.redirect_stdout(printed),
        ):
            desktop_launcher.main()
        serve.assert_not_called()
        return SimpleNamespace(asked=asked, slept=slept, browser=browser, alert=alert, printed=printed.getvalue())

    def test_a_second_launch_opens_the_running_one_and_serves_nothing(self):
        result = self.launch([], [None, None, 'http://127.0.0.1:8765'])
        self.assertEqual(result.asked.call_count, 3)
        result.browser.assert_called_once_with('http://127.0.0.1:8765')
        self.assertIn('Library Workbench is already running at http://127.0.0.1:8765', result.printed)
        result.alert.assert_not_called()
        quiet = self.launch(['--no-browser'], ['http://127.0.0.1:8765'])
        quiet.browser.assert_not_called()

    def test_a_launch_that_finds_the_lock_taken_and_no_answer_says_so_and_ends(self):
        result = self.launch([], lambda path: None)
        self.assertEqual(result.asked.call_count, 30)
        self.assertEqual(result.slept.call_count, 30)
        result.alert.assert_called_once_with('Another Library Workbench instance is starting. Try again shortly.')
        result.browser.assert_not_called()


class EntryPointTests(unittest.TestCase):
    def test_health_check_runs_before_the_data_folder_or_the_web_app(self):
        missing = temporary_folder(self) / 'not-created'
        with (
            patch.object(sys, 'argv', ['Library Workbench', 'health-check', 'SOURCE', '--report', 'out.json']),
            patch.dict(os.environ, {'LIBRARY_WORKBENCH_DATA_DIR': str(missing)}),
            patch('health_check.main', return_value=3) as checker,
            patch.object(desktop_launcher, 'acquire_lock') as lock,
        ):
            with self.assertRaises(SystemExit) as raised:
                desktop_launcher.main()
        self.assertEqual(raised.exception.code, 3)
        self.assertEqual(checker.call_args.args[0], ['SOURCE', '--report', 'out.json'])
        self.assertTrue(checker.call_args.kwargs['standalone'])
        self.assertEqual(checker.call_args.kwargs['prog'], 'Library Workbench health-check')
        lock.assert_not_called()
        self.assertFalse(missing.exists())

    def test_the_smoke_test_option_creates_no_data_folder(self):
        missing = temporary_folder(self) / 'not-created'
        with (
            patch.object(sys, 'argv', ['Library Workbench', '--smoke-test']),
            patch.dict(os.environ, {'LIBRARY_WORKBENCH_DATA_DIR': str(missing)}),
            patch.object(desktop_launcher, 'smoke_test') as smoke,
            patch.object(desktop_launcher, 'acquire_lock') as lock,
        ):
            desktop_launcher.main()
        smoke.assert_called_once_with()
        lock.assert_not_called()
        self.assertFalse(missing.exists())

    def test_the_packaged_smoke_test_reads_audio_and_an_encrypted_database(self):
        printed = io.StringIO()
        with contextlib.redirect_stdout(printed):
            desktop_launcher.smoke_test()
        report = json.loads(printed.getvalue())
        self.assertEqual(report['status'], 'passed')
        self.assertEqual(report['sqlcipher'], 'encrypted read/write passed')
        self.assertEqual(report['tls_roots'], 'not exercised')
        self.assertNotIn('macos_frozen_runtime', report)

    def test_a_frozen_linux_build_without_host_certificates_fails_the_smoke_test(self):
        import ssl

        context = SimpleNamespace(cert_store_stats=lambda: {'x509_ca': 0})
        with (
            patch.object(desktop_launcher.sys, 'frozen', True, create=True),
            patch.object(desktop_launcher.sys, 'platform', 'linux'),
            patch.object(ssl, 'create_default_context', return_value=context),
            contextlib.redirect_stdout(io.StringIO()) as printed,
        ):
            with self.assertRaisesRegex(AssertionError, 'No trusted OS certificates'):
                desktop_launcher.smoke_test()
        self.assertEqual(printed.getvalue(), '')
        context = SimpleNamespace(cert_store_stats=lambda: {'x509_ca': 3})
        with (
            patch.object(desktop_launcher.sys, 'frozen', True, create=True),
            patch.object(desktop_launcher.sys, 'platform', 'linux'),
            patch.object(ssl, 'create_default_context', return_value=context),
            contextlib.redirect_stdout(io.StringIO()) as printed,
        ):
            desktop_launcher.smoke_test()
        self.assertEqual(json.loads(printed.getvalue())['tls_roots'], 'loaded from host CA store; no network request')


class HelperEnvironmentTests(unittest.TestCase):
    def test_a_source_run_passes_its_environment_unchanged(self):
        environment = {'LD_LIBRARY_PATH': '/synthetic/bundle', 'LD_LIBRARY_PATH_ORIG': '/synthetic/host'}
        with (
            patch.dict(os.environ, environment, clear=True),
            patch.object(desktop_launcher.sys, 'frozen', False, create=True),
        ):
            self.assertEqual(desktop_launcher.host_environment(), environment)

    def test_a_frozen_linux_build_gives_helpers_the_host_libraries_without_changing_its_own(self):
        for original, expected in (('/synthetic/host', '/synthetic/host'), (None, None)):
            environment = {'LD_LIBRARY_PATH': '/synthetic/bundle'}
            if original:
                environment['LD_LIBRARY_PATH_ORIG'] = original
            with (
                self.subTest(original=original),
                patch.dict(os.environ, environment, clear=True),
                patch.object(desktop_launcher.sys, 'frozen', True, create=True),
                patch.object(desktop_launcher.sys, 'platform', 'linux'),
            ):
                self.assertEqual(desktop_launcher.host_environment().get('LD_LIBRARY_PATH'), expected)
                self.assertEqual(dict(os.environ), environment)

    def test_a_source_run_opens_the_browser_directly(self):
        with (
            patch.object(desktop_launcher.sys, 'frozen', False, create=True),
            patch.object(desktop_launcher.webbrowser, 'open', return_value=True) as opened,
        ):
            self.assertTrue(desktop_launcher.open_browser('http://127.0.0.1:8765'))
        opened.assert_called_once_with('http://127.0.0.1:8765')

    def test_a_frozen_linux_build_without_a_library_path_leaves_none_behind(self):
        seen = []
        environment = {'LD_LIBRARY_PATH_ORIG': '/synthetic/host'}
        with (
            patch.dict(os.environ, environment, clear=True),
            patch.object(desktop_launcher.sys, 'frozen', True, create=True),
            patch.object(desktop_launcher.sys, 'platform', 'linux'),
            patch.object(
                desktop_launcher.webbrowser,
                'open',
                side_effect=lambda url: seen.append(os.environ.get('LD_LIBRARY_PATH')),
            ),
        ):
            desktop_launcher.open_browser('http://127.0.0.1:8765')
            self.assertEqual(seen, ['/synthetic/host'])
            self.assertEqual(dict(os.environ), environment)


class DataFolderTests(unittest.TestCase):
    def test_the_environment_names_the_data_folder(self):
        with patch.dict(os.environ, {'LIBRARY_WORKBENCH_DATA_DIR': '~/synthetic-workbench'}):
            self.assertEqual(desktop_launcher.data_folder(), Path('~/synthetic-workbench').expanduser())

    def test_a_folder_whose_name_cannot_be_worked_out_is_none(self):
        environment = {key: value for key, value in os.environ.items() if key != 'LIBRARY_WORKBENCH_DATA_DIR'}
        with (
            patch.dict(os.environ, environment, clear=True),
            patch.object(desktop_launcher, 'default_data_directory', side_effect=RuntimeError('no home folder')),
        ):
            self.assertIsNone(desktop_launcher.data_folder())
        self.assertIsNone(desktop_launcher.free_space(None))

    def test_free_space_is_read_from_the_nearest_existing_parent(self):
        root = temporary_folder(self)
        with patch.object(desktop_launcher.shutil, 'disk_usage', return_value=SimpleNamespace(free=123)) as usage:
            self.assertEqual(desktop_launcher.free_space(root / 'not' / 'yet' / 'created'), 123)
        usage.assert_called_once_with(root)

    def test_a_disk_that_cannot_be_read_gives_no_figure_and_does_not_stop_the_launch(self):
        root = temporary_folder(self)
        with patch.object(desktop_launcher.shutil, 'disk_usage', side_effect=OSError(errno.EIO, 'Synthetic I/O error')):
            self.assertIsNone(desktop_launcher.free_space(root))
            desktop_launcher.check_free_space(root)
        with patch.object(desktop_launcher.Path, 'exists', side_effect=PermissionError(errno.EACCES, 'Synthetic')):
            self.assertIsNone(desktop_launcher.free_space(root))

    def test_sizes_are_written_in_the_largest_fitting_unit(self):
        self.assertEqual(desktop_launcher.size_text(512), '512 bytes')
        self.assertEqual(desktop_launcher.size_text(1536), '1.5 KB')
        self.assertEqual(desktop_launcher.size_text(32 * 1024**2), '32.0 MB')
        self.assertEqual(desktop_launcher.size_text(5 * 1024**4), '5,120.0 GB')


class MacWorkspaceTests(unittest.TestCase):
    def test_a_workspace_above_the_application_bundle_is_accepted(self):
        root = temporary_folder(self)
        executable = root / 'Apps' / 'Library Workbench.app' / 'Contents' / 'MacOS' / 'Library Workbench'
        executable.parent.mkdir(parents=True)
        executable.touch()
        with patch.multiple(
            desktop_launcher.sys, executable=str(executable), platform='darwin', frozen=True, create=True
        ):
            # Shorter than the bundle's own path, so it cannot be inside it.
            self.assertEqual(desktop_launcher.workspace_directory(root), root)
            self.assertEqual(desktop_launcher.workspace_directory(root / 'Apps'), root / 'Apps')


class WindowsTests(unittest.TestCase):
    def test_windows_shows_a_start_up_failure_in_a_message_box(self):
        user32 = MagicMock()
        with (
            patch.object(desktop_launcher.os, 'name', 'nt'),
            patch.object(ctypes, 'windll', SimpleNamespace(user32=user32), create=True),
            patch.object(desktop_launcher.subprocess, 'run') as run,
            contextlib.redirect_stderr(io.StringIO()) as printed,
        ):
            desktop_launcher.alert('Library Workbench could not start: synthetic.')
        user32.MessageBoxW.assert_called_once_with(
            None, 'Library Workbench could not start: synthetic.', 'Library Workbench', 0x10
        )
        run.assert_not_called()
        self.assertIn('could not start: synthetic.', printed.getvalue())

    def fake_kernel(self, handle):
        kernel = MagicMock()
        kernel.CreateMutexW.return_value = handle
        return kernel

    def test_windows_setup_waits_while_the_installer_mutex_is_held(self):
        kernel = self.fake_kernel(41)
        with (
            patch.object(desktop_launcher.os, 'name', 'nt'),
            patch.object(ctypes, 'WinDLL', return_value=kernel, create=True),
        ):
            with desktop_launcher.windows_setup_guard():
                kernel.CloseHandle.assert_not_called()
        self.assertEqual(kernel.CreateMutexW.call_args.args, (None, False, r'Local\LibraryWorkbenchInstaller'))
        kernel.CloseHandle.assert_called_once_with(41)

    def test_the_mutex_is_closed_when_the_launch_fails_and_a_refused_mutex_stops_it(self):
        kernel = self.fake_kernel(42)
        with (
            patch.object(desktop_launcher.os, 'name', 'nt'),
            patch.object(ctypes, 'WinDLL', return_value=kernel, create=True),
        ):
            with self.assertRaises(RuntimeError), desktop_launcher.windows_setup_guard():
                raise RuntimeError('synthetic start-up failure')
        kernel.CloseHandle.assert_called_once_with(42)
        refused = self.fake_kernel(0)
        with (
            patch.object(desktop_launcher.os, 'name', 'nt'),
            patch.object(ctypes, 'WinDLL', return_value=refused, create=True),
            patch.object(ctypes, 'get_last_error', return_value=5, create=True),
            patch.object(
                ctypes, 'WinError', side_effect=lambda code: OSError(code, 'Synthetic access denied'), create=True
            ),
        ):
            with self.assertRaises(OSError), desktop_launcher.windows_setup_guard():
                self.fail('The launch must not continue without the mutex')
        refused.CloseHandle.assert_not_called()

    def test_other_systems_need_no_installer_mutex(self):
        with patch.object(desktop_launcher.os, 'name', 'posix'), patch.object(ctypes, 'WinDLL', create=True) as library:
            with desktop_launcher.windows_setup_guard():
                pass
        library.assert_not_called()


class PortTests(unittest.TestCase):
    def test_a_launch_with_every_port_taken_reports_it(self):
        busy = OSError(errno.EADDRINUSE, 'Synthetic busy port')
        with patch.object(desktop_launcher, 'listening_socket', side_effect=busy) as bind:
            with self.assertRaises(OSError) as raised:
                desktop_launcher.bind_first_available('127.0.0.1', [8765, 8766])
        self.assertEqual(raised.exception.errno, errno.EADDRINUSE)
        self.assertEqual(str(raised.exception), '[Errno %d] No port is available' % errno.EADDRINUSE)
        self.assertEqual(bind.call_count, 2)

    def test_a_socket_that_cannot_bind_is_closed(self):
        created = MagicMock()
        created.bind.side_effect = OSError(errno.EADDRINUSE, 'Synthetic busy port')
        with patch.object(desktop_launcher.socket, 'socket', return_value=created), self.assertRaises(OSError):
            desktop_launcher.listening_socket('127.0.0.1', 8765)
        created.close.assert_called_once_with()


@unittest.skipIf(sys.platform == 'win32', 'Windows has no termination signal for a desktop app')
class ServeTests(unittest.TestCase):
    """serve_application with a fake server: signals, background work, the instance file and the browser."""

    def serve(self, during=lambda: None, starter=None, no_browser=True, port_file=None):
        folder = temporary_folder(self)
        instance = folder / 'instance.json'
        requests, seen = [], {}

        class Server:
            def serve_forever(self):
                seen['instance'] = json.loads(instance.read_text(encoding='utf-8'))
                during()

            def shutdown(self):
                pass

            def server_close(self):
                seen['closed'] = True

        config = {'REQUEST_SHUTDOWN': lambda *a, **k: requests.append((a, k))}
        if starter:
            config['START_BACKGROUND'] = starter
        app = SimpleNamespace(config=config)
        sock = MagicMock()
        sock.getsockname.return_value = ('127.0.0.1', 8770)
        before = {sig: signal.getsignal(sig) for sig in (signal.SIGINT, signal.SIGTERM)}
        printed = io.StringIO()
        with (
            patch.object(desktop_launcher, 'bind_first_available', return_value=sock),
            patch('werkzeug.serving.make_server', return_value=Server()),
            patch.object(desktop_launcher, 'open_browser') as browser,
            contextlib.redirect_stdout(printed),
        ):
            desktop_launcher.serve_application(app, None, no_browser, instance, port_file=port_file)
        self.assertEqual({sig: signal.getsignal(sig) for sig in before}, before)
        self.assertFalse(instance.exists())
        self.assertTrue(seen['closed'])
        return SimpleNamespace(requests=requests, seen=seen, browser=browser, printed=printed.getvalue(), app=app)

    def test_the_first_ctrl_c_only_warns_and_the_second_asks_for_cleanup(self):
        def press_twice():
            handler = signal.getsignal(signal.SIGINT)
            handler(signal.SIGINT, None)
            self.assertEqual(calls.requests, [])
            handler(signal.SIGINT, None)

        calls = SimpleNamespace(requests=[])
        result = self.serve(press_twice)
        calls.requests = result.requests
        self.assertEqual(result.requests, [((True, 'confirmed Ctrl+C'), {})])
        self.assertIn('Press Ctrl+C again to confirm', result.printed)
        self.assertEqual(result.seen['instance']['url'], 'http://127.0.0.1:8770')
        self.assertEqual(result.seen['instance']['pid'], os.getpid())
        result.browser.assert_not_called()

    def test_background_work_that_does_not_start_leaves_the_server_running(self):
        with self.assertLogs(level='WARNING') as logged:
            result = self.serve(
                starter=lambda: (_ for _ in ()).throw(RuntimeError('synthetic watcher failure')), no_browser=False
            )
        self.assertIn('Background work did not start: synthetic watcher failure', logged.output[0])
        self.assertIn('Library Workbench is running at http://127.0.0.1:8770', result.printed)
        result.browser.assert_called_once_with('http://127.0.0.1:8770')
        self.assertIn('SHUTDOWN_CALLBACK', result.app.config)

    def test_a_port_that_cannot_be_remembered_does_not_stop_the_launch(self):
        port_file = MagicMock()
        port_file.read_text.side_effect = FileNotFoundError('no file yet')
        port_file.write_text.side_effect = PermissionError(errno.EACCES, 'Synthetic read-only data folder')
        with self.assertLogs(level='WARNING') as logged:
            result = self.serve(port_file=port_file)
        self.assertIn('Could not remember the port', logged.output[0])
        self.assertIn('Library Workbench is running at http://127.0.0.1:8770', result.printed)


class RunTests(unittest.TestCase):
    def test_a_start_up_failure_is_logged_and_shown_with_the_data_folder(self):
        data = temporary_folder(self)
        with (
            patch.object(desktop_launcher, 'main', side_effect=RuntimeError('synthetic import failure')),
            patch.object(desktop_launcher, 'data_folder', return_value=data),
            patch.object(desktop_launcher, 'alert') as alert,
            self.assertLogs(level='ERROR') as logged,
        ):
            with self.assertRaises(RuntimeError):
                desktop_launcher.run()
        self.assertIn('Application startup failed', logged.output[0])
        text = alert.call_args.args[0]
        self.assertIn('Library Workbench could not start: synthetic import failure.', text)
        self.assertIn('Data folder: ' + str(data) + '.', text)
        self.assertIn('See application.log in the data folder for details.', text)

    def test_a_status_number_ends_the_launch_without_a_dialog(self):
        with (
            patch.object(desktop_launcher, 'main', side_effect=SystemExit(0)),
            patch.object(desktop_launcher, 'alert') as alert,
        ):
            with self.assertRaises(SystemExit):
                desktop_launcher.run()
        alert.assert_not_called()


class RunAsScriptTests(unittest.TestCase):
    def test_running_the_file_calls_run(self):
        import runpy

        with (
            patch.object(sys, 'argv', ['desktop_launcher.py', '--smoke-test']),
            contextlib.redirect_stdout(io.StringIO()) as printed,
        ):
            runpy.run_path(desktop_launcher.__file__, run_name='__main__')
        self.assertEqual(json.loads(printed.getvalue())['status'], 'passed')


if __name__ == '__main__':
    unittest.main()

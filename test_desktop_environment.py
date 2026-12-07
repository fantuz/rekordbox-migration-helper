"""Portable applications must not inject bundled libraries into a system browser."""
import contextlib
import errno
import importlib.util
import io
import json
import os
from pathlib import Path
import runpy
import signal
import socket
import sqlite3
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

import desktop_launcher


class BrowserEnvironmentTests(unittest.TestCase):
    def test_frozen_linux_browser_uses_host_libraries_and_restores_application_environment(self):
        for original in (None,'/user/original/libraries'):
            environment={'LD_LIBRARY_PATH':'/synthetic/bundle/_internal'}
            if original is not None:environment['LD_LIBRARY_PATH_ORIG']=original
            seen=[]
            with patch.dict(os.environ,environment,clear=True),patch.object(desktop_launcher.sys,'frozen',True,create=True),\
                 patch.object(desktop_launcher.sys,'platform','linux'),\
                 patch.object(desktop_launcher.webbrowser,'open',side_effect=lambda url:seen.append((url,dict(os.environ)))):
                desktop_launcher.open_browser('http://127.0.0.1:8765')
                self.assertEqual(seen[0][0],'http://127.0.0.1:8765')
                self.assertEqual(seen[0][1].get('LD_LIBRARY_PATH'),original)
                self.assertEqual(dict(os.environ),environment)

    def test_browser_failure_does_not_leave_the_runtime_environment_changed(self):
        environment={'LD_LIBRARY_PATH':'/synthetic/bundle/_internal'}
        with patch.dict(os.environ,environment,clear=True),patch.object(desktop_launcher.sys,'frozen',True,create=True),\
             patch.object(desktop_launcher.sys,'platform','linux'),\
             patch.object(desktop_launcher.webbrowser,'open',side_effect=OSError('Synthetic browser failure')):
            with self.assertRaises(OSError):desktop_launcher.open_browser('http://127.0.0.1:8765')
            self.assertEqual(dict(os.environ),environment)


class MacWorkspaceTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.bundle = self.root / "Library Workbench.app"
        self.executable = self.bundle / "Contents" / "MacOS" / "Library Workbench"
        self.executable.parent.mkdir(parents=True)
        self.executable.touch()

    def packaged(self, platform="darwin", frozen=True):
        return patch.multiple(desktop_launcher.sys, executable=str(self.executable),
                              platform=platform, frozen=frozen, create=True)

    def test_frozen_macos_bundle_rejects_workspace_before_creating_anything(self):
        target = self.bundle / "Contents" / "Resources" / "new-workspace"
        with self.packaged(), patch.object(sys, "argv", [str(self.executable), "--no-browser"]), \
                patch.dict(os.environ, {"LIBRARY_WORKBENCH_DATA_DIR": str(target)}), \
                patch.object(desktop_launcher, "acquire_lock") as lock:
            with self.assertRaisesRegex(SystemExit, "outside the signed macOS"):
                desktop_launcher.main()
        lock.assert_not_called()
        self.assertFalse(target.parent.exists())
        with self.packaged(), self.assertRaisesRegex(SystemExit, "outside the signed macOS"):
            desktop_launcher.workspace_directory(self.bundle)

    def test_symlink_alias_of_frozen_macos_bundle_is_rejected(self):
        alias = self.root / "workspace-alias"
        try:
            alias.symlink_to(self.bundle, target_is_directory=True)
        except (NotImplementedError, OSError) as error:
            self.skipTest(f"Cannot create directory symlinks: {error}")
        with self.packaged(), self.assertRaisesRegex(SystemExit, "outside the signed macOS"):
            desktop_launcher.workspace_directory(alias / "new-workspace")

    def test_case_alias_of_the_same_frozen_macos_bundle_is_rejected(self):
        alias = self.bundle.with_name(self.bundle.name.swapcase())
        target = alias / "new-workspace"
        if alias.exists():
            with self.packaged(), self.assertRaisesRegex(SystemExit, "outside the signed macOS"):
                desktop_launcher.workspace_directory(target)
        else:
            # Emulate samefile's result for the alias on case-insensitive APFS.
            with self.packaged(), patch.object(Path, "samefile", autospec=True, return_value=True) as samefile:
                with self.assertRaisesRegex(SystemExit, "outside the signed macOS"):
                    desktop_launcher.workspace_directory(target)
                samefile.assert_called_once_with(alias, self.bundle)

    def test_outside_workspace_and_other_runtime_modes_keep_their_paths(self):
        target = self.bundle / "would-be-workspace"
        outside = self.root / "existing-workspace"
        with self.packaged():
            self.assertEqual(desktop_launcher.workspace_directory(outside), outside)
        for platform, frozen in (("darwin", False), ("linux", True), ("win32", True)):
            with self.subTest(platform=platform, frozen=frozen), self.packaged(platform, frozen):
                self.assertEqual(desktop_launcher.workspace_directory(target), target)
        self.assertFalse(target.exists())

    def test_runtime_hook_prevents_bytecode_writes_for_a_real_source_import(self):
        source = self.bundle / "Contents" / "Resources" / "startup_dependency.py"
        source.parent.mkdir()
        source.write_text("ready = True\n", encoding="utf-8")
        hook = Path(__file__).resolve().parent / "packaging" / "macos_runtime_hook.py"
        with patch.object(sys, "dont_write_bytecode", False):
            runpy.run_path(str(hook))
            spec = importlib.util.spec_from_file_location("startup_dependency", source)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            self.assertTrue(module.ready)
        self.assertEqual(list(source.parent.iterdir()), [source])


class NewerDataFolderTests(unittest.TestCase):
    def test_desktop_start_shows_why_a_newer_data_folder_is_refused(self):
        from types import ModuleType
        import data_folder
        with tempfile.TemporaryDirectory() as temporary:
            data = Path(temporary).resolve()
            class Refusing(ModuleType):
                def __getattr__(self, name):
                    raise data_folder.NewerDataFolder(data, data_folder.FORMAT + 1, '9.0.0')
            with patch.object(sys, "argv", ["Library Workbench", "--no-browser"]), \
                    patch.dict(os.environ, {"LIBRARY_WORKBENCH_DATA_DIR": str(data)}), \
                    patch.dict(sys.modules, {"app": Refusing("app")}), \
                    patch.object(desktop_launcher, "RotatingFileHandler"), \
                    patch.object(desktop_launcher.logging, "basicConfig"), \
                    patch.object(desktop_launcher, "alert") as alert, \
                    patch.object(desktop_launcher, "serve_application") as serve:
                with self.assertRaises(SystemExit) as raised:
                    desktop_launcher.run()
            serve.assert_not_called()
            # A string status: Python prints it and the process exits with status 1.
            self.assertIsInstance(raised.exception.code, str)
            alert.assert_called_once()
            self.assertIn("was written by Library Workbench 9.0.0", alert.call_args.args[0])
            self.assertIn("Update Library Workbench to open it", alert.call_args.args[0])
            # The lock is released: a later start with an updated release is not told another one is starting.
            lock = desktop_launcher.acquire_lock(data / "desktop.lock")
            self.assertIsNotNone(lock)
            lock.close()

    @unittest.skipUnless(sys.platform.startswith("linux"), "Other systems show the refusal in a dialog")
    def test_a_launch_refused_for_a_newer_data_folder_exits_with_a_failure_status(self):
        from contextlib import closing
        from workbench_store import Store
        import data_folder
        with tempfile.TemporaryDirectory() as temporary:
            data = Path(temporary).resolve()
            Store(data / "workbench-sidecar.sqlite3")
            with closing(sqlite3.connect(data / "workbench-sidecar.sqlite3")) as db, db:
                db.execute("PRAGMA user_version=" + str(data_folder.FORMAT + 1))
            environment = {key: value for key, value in os.environ.items() if key not in ("DISPLAY", "WAYLAND_DISPLAY")}
            environment.update(LIBRARY_WORKBENCH_DATA_DIR=str(data), LIBRARY_WORKBENCH_NO_BROWSER="1")
            result = subprocess.run([sys.executable, str(Path(desktop_launcher.__file__).resolve()), "--port", "0"],
                                    capture_output=True, text=True, env=environment, timeout=120,
                                    stdin=subprocess.DEVNULL)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("was written by a newer Library Workbench", result.stderr)
        self.assertNotIn("is running at", result.stdout)


@unittest.skipIf(os.name == "nt", "Windows shows start-up failures in its own message box")
class StartupFailureTests(unittest.TestCase):
    """A desktop launch has no terminal: a failed start must show a dialog (#223)."""

    TEXT = 'Library Workbench could not start: "quoted" \\ back\\slash <b>&amp; $(touch nothing) `x`'

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()

    def shown(self, platform, environment, tools=()):
        calls = []
        which = lambda name: "/usr/bin/" + name if name in tools else None
        with patch.object(desktop_launcher.sys, "platform", platform), patch.dict(os.environ, environment, clear=True), \
             patch.object(desktop_launcher.shutil, "which", which), \
             patch.object(desktop_launcher.subprocess, "run", side_effect=lambda *a, **k: calls.append((a, k))), \
             patch("sys.stderr") as stderr:
            desktop_launcher.alert(self.TEXT)
        self.assertTrue(stderr.write.called)
        return calls

    def test_macos_shows_a_native_alert_with_the_text_as_an_argument(self):
        calls = self.shown("darwin", {})
        self.assertEqual(len(calls), 1)
        (command,), options = calls[0]
        self.assertEqual(command[0], "osascript")
        self.assertEqual(command[-1], self.TEXT)
        self.assertTrue(all(self.TEXT not in part for part in command[:-1]))
        self.assertIn("display alert", " ".join(command))
        self.assertIn("giving up after 300", " ".join(command))
        self.assertEqual(options["timeout"], desktop_launcher.ALERT_SECONDS + 10)
        self.assertNotIn("shell", options)

    def test_linux_desktop_uses_zenity_then_notify_send_with_escaped_markup(self):
        for tools, program in ((("zenity", "notify-send"), "zenity"), (("notify-send",), "notify-send")):
            with self.subTest(program=program):
                calls = self.shown("linux", {"WAYLAND_DISPLAY": "wayland-0"}, tools)
                (command,), options = calls[0]
                self.assertEqual(command[0], program)
                self.assertTrue(any("&lt;b&gt;&amp;amp;" in part for part in command), command)
                self.assertIn("timeout", options)
                if program == "zenity":
                    self.assertIn("--timeout=300", command)
                self.assertNotIn("shell", options)

    def test_linux_without_a_desktop_or_a_dialog_tool_prints_only(self):
        self.assertEqual(self.shown("linux", {}, ("zenity",)), [])
        self.assertEqual(self.shown("linux", {"DISPLAY": ":0"}, ()), [])

    def test_a_missing_dialog_program_does_not_hide_the_failure(self):
        with patch.object(desktop_launcher.sys, "platform", "darwin"), patch("sys.stderr"), \
             patch.object(desktop_launcher.subprocess, "run", side_effect=FileNotFoundError("osascript")):
            desktop_launcher.alert(self.TEXT)

    def test_a_dialog_that_nobody_closes_does_not_hold_the_launch(self):
        expired = desktop_launcher.subprocess.TimeoutExpired(["osascript"], desktop_launcher.ALERT_SECONDS + 10)
        with patch.object(desktop_launcher.sys, "platform", "darwin"), patch("sys.stderr"), \
             patch.object(desktop_launcher.subprocess, "run", side_effect=expired) as run:
            desktop_launcher.alert(self.TEXT)
        self.assertEqual(run.call_args.kwargs["timeout"], desktop_launcher.ALERT_SECONDS + 10)

    def test_full_or_read_only_disk_message_names_the_folder_and_its_free_space(self):
        usage = SimpleNamespace(total=10 * 1024**3, used=10 * 1024**3, free=0)
        for number, extra in ((errno.ENOSPC, None), (errno.EROFS, "read-only")):
            with self.subTest(errno=number), patch.object(desktop_launcher.shutil, "disk_usage", return_value=usage):
                error = OSError(number, os.strerror(number), str(self.root / "owner.json"))
                message = desktop_launcher.startup_failure_message(error, self.root)
                self.assertIn(str(self.root), message)
                self.assertIn("Free space there: 0 bytes", message)
                self.assertIn(os.strerror(number), message)
                if extra:
                    self.assertIn(extra, message)
        other = desktop_launcher.startup_failure_message(RuntimeError("synthetic"), self.root)
        self.assertIn("synthetic", other)
        self.assertIn(str(self.root), other)
        self.assertNotIn("Free space", other)

    def test_a_full_data_disk_stops_before_the_log_or_the_app_is_opened(self):
        usage = SimpleNamespace(total=1024**3, used=1024**3, free=4096)
        with patch.dict(os.environ, {"LIBRARY_WORKBENCH_DATA_DIR": str(self.root)}), \
             patch.object(sys, "argv", ["Library Workbench", "--no-browser"]), \
             patch.object(desktop_launcher.shutil, "disk_usage", return_value=usage), \
             patch.object(desktop_launcher, "acquire_lock"), \
             patch.object(desktop_launcher, "serve_application") as serve:
            with self.assertRaises(OSError) as raised:
                desktop_launcher.main()
        self.assertEqual(raised.exception.errno, errno.ENOSPC)
        serve.assert_not_called()
        self.assertFalse((self.root / "application.log").exists())

    def test_a_failed_start_shows_the_reason_and_the_data_folder(self):
        failure = OSError(errno.ENOSPC, "No space left on device", str(self.root / ".temporary" / "owner.json"))
        with patch.dict(os.environ, {"LIBRARY_WORKBENCH_DATA_DIR": str(self.root)}), \
             patch.object(desktop_launcher, "main", side_effect=failure), \
             patch.object(desktop_launcher, "alert") as alert, patch.object(desktop_launcher.logging, "exception"):
            with self.assertRaises(OSError):
                desktop_launcher.run()
        message = alert.call_args.args[0]
        self.assertIn("No space left on device", message)
        self.assertIn("Data folder: " + str(self.root), message)
        self.assertIn("Free space there:", message)

    def test_a_failed_import_on_macos_opens_a_native_dialog(self):
        # A NumPy built for a newer macOS fails at import; a Finder launch has no terminal to show it (#210).
        failure = ImportError("dlopen(_multiarray_umath.so): Symbol not found: _cblas_sgemm$NEWLAPACK$ILP64")
        calls = []
        with patch.dict(os.environ, {"LIBRARY_WORKBENCH_DATA_DIR": str(self.root)}), \
             patch.object(desktop_launcher.sys, "platform", "darwin"), \
             patch.object(desktop_launcher, "main", side_effect=failure), \
             patch.object(desktop_launcher.subprocess, "run", side_effect=lambda *a, **k: calls.append(a[0])), \
             patch.object(desktop_launcher.logging, "exception"), patch("sys.stderr"):
            with self.assertRaises(ImportError):
                desktop_launcher.run()
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][0], "osascript")
        self.assertIn("NEWLAPACK", calls[0][-1])
        self.assertIn("Data folder: " + str(self.root), calls[0][-1])

    def test_a_launch_refused_with_a_message_shows_it_but_a_status_does_not(self):
        for code, shown in (("Choose a workspace outside the bundle.", True), (2, False), (None, False)):
            with self.subTest(code=code), patch.object(desktop_launcher, "main", side_effect=SystemExit(code)), \
                 patch.object(desktop_launcher, "alert") as alert:
                with self.assertRaises(SystemExit):
                    desktop_launcher.run()
                self.assertEqual(alert.called, shown)


def port_is_free(port):
    probe = socket.socket()
    try:
        probe.bind(("127.0.0.1", port))
        return True
    except OSError:
        return False
    finally:
        probe.close()


class PortSelectionTests(unittest.TestCase):
    """#213: a busy 8765 gives the same next port at every launch, never a random one or a shared one."""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.data = Path(temporary.name)
        self.port_file = self.data / desktop_launcher.PORT_FILE

    def hold(self, port, reuse=False):
        holder = socket.socket()
        self.addCleanup(holder.close)
        if reuse:
            holder.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        holder.bind(("127.0.0.1", port))
        holder.listen()
        return holder

    def launch(self, port=None):
        """Run serve_application on the real socket; return the port served and what was printed."""
        from werkzeug import serving
        real = serving.make_server
        served = []

        def make_server(*args, **kwargs):
            server = real(*args, **kwargs)
            served.append(server.socket.getsockname()[1])
            return SimpleNamespace(serve_forever=lambda: None, shutdown=lambda: None, server_close=server.server_close)

        printed = io.StringIO()
        app = SimpleNamespace(config={})
        with patch.object(serving, "make_server", make_server), contextlib.redirect_stdout(printed), \
                contextlib.redirect_stderr(printed):
            desktop_launcher.serve_application(app, port, True, None, port_file=self.port_file)
        return served[0], printed.getvalue()

    def require_free(self, *ports):
        busy = [port for port in ports if not port_is_free(port)]
        if busy:
            self.skipTest(f"another program on this computer uses port {busy[0]}")

    def test_a_busy_8765_gives_8766_at_this_and_the_next_launch(self):
        for reuse in (False, True):
            with self.subTest(holder_reuses_address=reuse):
                self.port_file.unlink(missing_ok=True)
                self.require_free(8765, 8766)
                holder = self.hold(8765, reuse)
                port, output = self.launch()
                self.assertEqual(port, 8766)
                self.assertIn("Port 8765 is in use or reserved, so Library Workbench is using port 8766.", output)
                self.assertNotIn("Address already in use", output)
                self.assertIn("Library Workbench is running at http://127.0.0.1:8766", output)
                self.assertEqual(json.loads(self.port_file.read_text(encoding="utf-8")), {"port": 8766})
                # Still busy: the next launch chooses the same port and has nothing to explain.
                port, output = self.launch()
                self.assertEqual(port, 8766)
                self.assertNotIn("in use or reserved", output)
                # Free again: the remembered port keeps the browser's preferences for that address.
                holder.close()
                port, _ = self.launch()
                self.assertEqual(port, 8766)

    def test_a_busy_explicit_port_falls_back_to_the_fixed_range(self):
        self.require_free(8765, 8766)
        self.hold(8765)
        port, output = self.launch(8765)
        self.assertEqual(port, 8766)
        self.assertIn("Port 8765 is in use or reserved", output)
        # An explicit port is not remembered for launches without --port.
        self.assertFalse(self.port_file.exists())

    def test_port_zero_asks_the_system_and_is_not_remembered(self):
        port, output = self.launch(0)
        self.assertNotIn(port, desktop_launcher.FALLBACK_PORTS)
        self.assertNotIn("in use or reserved", output)
        self.assertFalse(self.port_file.exists())

    def test_the_order_of_ports_to_try(self):
        candidates = desktop_launcher.port_candidates
        fixed = list(range(8765, 8775))
        self.assertEqual(candidates(None), [*fixed, 0])
        self.assertEqual(candidates(None, 8769), [8769, *(p for p in fixed if p != 8769), 0])
        self.assertEqual(candidates(9000), [9000, *fixed, 0])
        self.assertEqual(candidates(9000, 8769), [9000, *fixed, 0])
        self.assertEqual(candidates(0), [0])

    def test_only_a_port_of_the_fixed_range_is_remembered(self):
        self.assertIsNone(desktop_launcher.remembered_port(self.port_file))
        for stored in ('{"port": 8770}', '{"port": 9000}', '{"port": true}', '{"port": "8766"}', "[]", "not json"):
            self.port_file.write_text(stored, encoding="utf-8")
            with self.subTest(stored=stored):
                self.assertEqual(desktop_launcher.remembered_port(self.port_file), 8770 if "8770" in stored else None)

    def test_ports_windows_reserves_are_skipped_and_other_errors_stop_the_launch(self):
        reserved = OSError(errno.EACCES, "Synthetic reserved port")
        reserved.winerror = 10013
        sock = SimpleNamespace()
        with patch.object(desktop_launcher, "listening_socket", side_effect=[reserved, sock]) as bind:
            self.assertIs(desktop_launcher.bind_first_available("127.0.0.1", [8765, 8766, 0]), sock)
        self.assertEqual([call.args[1] for call in bind.call_args_list], [8765, 8766])
        with patch.object(desktop_launcher, "listening_socket", side_effect=OSError(errno.EADDRNOTAVAIL, "Synthetic")):
            with self.assertRaises(OSError):
                desktop_launcher.bind_first_available("127.0.0.1", [8765, 8766, 0])

    def socket_options(self, system):
        created = []

        def fake_socket(*args):
            created.append(MagicMock())
            return created[-1]

        with patch.object(desktop_launcher.os, "name", system), \
                patch.object(desktop_launcher.socket, "socket", fake_socket), \
                patch.object(desktop_launcher.socket, "SO_EXCLUSIVEADDRUSE", -5, create=True):
            desktop_launcher.listening_socket("127.0.0.1", 8765)
        created[0].bind.assert_called_once_with(("127.0.0.1", 8765))
        return [call.args for call in created[0].setsockopt.call_args_list]

    def test_windows_binds_the_port_exclusively(self):
        self.assertEqual(self.socket_options("nt"), [(socket.SOL_SOCKET, -5, 1)])

    def test_other_systems_can_rebind_after_a_restart_but_never_share_a_listening_port(self):
        self.assertEqual(self.socket_options("posix"), [(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)])

    def test_the_desktop_launch_remembers_its_port_in_the_data_folder(self):
        from types import ModuleType
        application = ModuleType("app")
        application.app = object()
        for argv, port in ((["Library Workbench", "--no-browser"], None), (["Library Workbench", "--no-browser", "--port", "0"], 0)):
            with self.subTest(argv=argv), patch.object(sys, "argv", argv), \
                    patch.dict(os.environ, {"LIBRARY_WORKBENCH_DATA_DIR": str(self.data)}), \
                    patch.dict(sys.modules, {"app": application}), \
                    patch.object(desktop_launcher, "RotatingFileHandler"), \
                    patch.object(desktop_launcher.logging, "basicConfig"), \
                    patch.object(desktop_launcher, "serve_application") as serve:
                desktop_launcher.main()
            serve.assert_called_once()
            self.assertEqual(serve.call_args.args[1], port)
            self.assertEqual(serve.call_args.kwargs["port_file"], self.data.resolve() / "desktop-port.json")


@unittest.skipIf(sys.platform == "win32", "Windows has no termination signal for a desktop app")
class TerminationTests(unittest.TestCase):
    def test_a_termination_signal_stops_even_when_cleanup_fails(self):
        requests = []

        class Server:
            server_port = 1

            def serve_forever(self):
                signal.getsignal(signal.SIGTERM)(signal.SIGTERM, None)

            def shutdown(self):
                pass

            def server_close(self):
                pass

        app = SimpleNamespace(config={"REQUEST_SHUTDOWN": lambda *a, **k: requests.append((a, k))})
        with patch("werkzeug.serving.make_server", return_value=Server()), patch("builtins.print"):
            desktop_launcher.serve_application(app, 0)
        self.assertEqual(requests, [((True, "operating system termination"), {"force": True})])


if __name__=='__main__':unittest.main()

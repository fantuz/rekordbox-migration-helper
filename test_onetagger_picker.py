"""Exercise native dialog contracts without opening a desktop window."""

import ctypes
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import Mock, patch

import onetagger_picker as picker


class OneTaggerPickerTests(TestCase):
    def setUp(self):
        self.ole = Mock()
        self.ole.CoInitializeEx.return_value = 0
        self.ole.CoCreateInstance.side_effect = self.create_dialog
        self.shell = Mock()
        self.shell.SHGetKnownFolderItem.side_effect = self.get_downloads
        self.steps = []
        self.path = r"C:\Users\DJ\Downloads\Música 日本語\OneTagger-windows-cli (2).exe"
        self.path_buffer = ctypes.create_unicode_buffer(self.path)
        self.show_result = 0
        self.modules = {"ole32.dll": self.ole, "shell32.dll": self.shell}

    @staticmethod
    def return_pointer(target, value):
        ctypes.cast(target, ctypes.POINTER(ctypes.c_void_p))[0] = value
        return 0

    def create_dialog(self, clsid, outer, context, iid, result):
        self.assertEqual(bytes(clsid._obj), bytes(picker._FILE_OPEN_DIALOG))
        self.assertEqual(bytes(iid._obj), bytes(picker._I_FILE_OPEN_DIALOG))
        self.assertIsNone(outer)
        self.assertEqual(context, 1)
        return self.return_pointer(result, 101)

    def get_downloads(self, folder, flags, token, iid, result):
        self.assertEqual(bytes(folder._obj), bytes(picker._DOWNLOADS))
        self.assertEqual(bytes(iid._obj), bytes(picker._I_SHELL_ITEM))
        self.assertEqual(flags, 0)
        self.assertIsNone(token)
        return self.return_pointer(result, 102)

    def load_library(self, filename, *, winmode):
        self.assertEqual(winmode, 0x00000800)
        return self.modules[filename]

    def call_method(self, instance, slot, *_):
        def call(*arguments):
            self.steps.append((instance.value, slot))
            if slot == picker._GET_OPTIONS:
                ctypes.cast(arguments[0], ctypes.POINTER(ctypes.c_uint32))[0] = 0x00000800
            if slot == picker._SET_OPTIONS:
                self.assertEqual(arguments[0], 0x02101848)
            if slot == picker._SET_FILE_TYPES:
                self.assertEqual(arguments[0], 1)
                self.assertEqual(arguments[1][0].pattern, "*.exe")
            if slot == picker._SET_TITLE:
                self.assertEqual(arguments[0], "Choose OneTagger CLI")
            if slot == picker._SET_DEFAULT_FOLDER:
                self.assertEqual(arguments[0].value, 102)
            if slot == picker._GET_RESULT:
                return self.return_pointer(arguments[0], 103)
            if slot == picker._GET_DISPLAY_NAME and instance.value == 103:
                self.assertEqual(arguments[0], 0x80058000)
                return self.return_pointer(arguments[1], ctypes.addressof(self.path_buffer))
            if slot == picker._SHOW:
                return self.show_result
            return 0
        return call

    def choose(self):
        with (
            patch.object(picker.sys, "platform", "win32"),
            patch.object(ctypes, "WinDLL", side_effect=self.load_library, create=True),
            patch.object(picker, "_method", side_effect=self.call_method),
        ):
            return picker.choose_executable()

    def test_one_unicode_path_and_com_resources_are_released(self):
        self.assertEqual(self.choose(), self.path)
        self.ole.CoInitializeEx.assert_called_once_with(None, 0x6)
        self.ole.CoTaskMemFree.assert_called_once()
        self.assertEqual(self.ole.CoTaskMemFree.call_args.args[0].value, ctypes.addressof(self.path_buffer))
        self.ole.CoUninitialize.assert_called_once_with()
        self.assertEqual(self.steps, [
            (101, 10), (101, 9), (101, 4), (101, 17), (101, 11), (102, 2),
            (101, 3), (101, 20), (103, 5), (103, 2), (101, 2),
        ])

    def test_cancel_returns_none_and_balances_com_cleanup(self):
        self.show_result = ctypes.c_int32(0x800704C7).value
        self.assertIsNone(self.choose())
        self.assertNotIn((101, picker._GET_RESULT), self.steps)
        self.assertIn((101, picker._RELEASE), self.steps)
        self.ole.CoUninitialize.assert_called_once_with()

    def test_show_error_reports_the_hresult_with_com_cleanup(self):
        self.show_result = ctypes.c_int32(0x80004005).value
        with self.assertRaisesRegex(OSError, "0x80004005"):
            self.choose()
        self.assertIn((101, picker._RELEASE), self.steps)
        self.ole.CoUninitialize.assert_called_once_with()

    def test_unsupported_platform_does_not_load_a_win32_library(self):
        with (
            patch.object(picker.sys, "platform", "freebsd"),
            patch.object(ctypes, "WinDLL", create=True) as load,
        ):
            self.assertFalse(picker.available())
            with self.assertRaises(OSError):
                picker.choose_executable()
        load.assert_not_called()



class PosixOneTaggerPickerTests(TestCase):
    @skipUnless(sys.platform == "darwin", "requires the macOS AppleScript compiler")
    def test_macos_picker_script_compiles(self):
        with TemporaryDirectory() as directory:
            script = Path(directory) / "picker.scpt"
            result = subprocess.run(["/usr/bin/osacompile", "-o", str(script), "-e", picker._MAC_SCRIPT],
                                    capture_output=True, check=False, shell=False)
            self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", errors="replace"))

    def test_macos_uses_a_fixed_script_and_preserves_the_unicode_path(self):
        selected = "/Users/DJ/Downloads/Música 日本語/onetagger-cli"
        with (
            patch.object(picker.sys, "platform", "darwin"),
            patch.object(picker, "_installed", return_value=True) as installed,
            patch.object(subprocess, "run", return_value=Mock(
                returncode=0, stdout=(selected + "\n").encode("utf-8"))) as run,
        ):
            self.assertTrue(picker.available())
            self.assertEqual(picker.choose_executable(), selected)
        self.assertEqual(installed.call_args.args, ("/usr/bin/osascript",))
        args, options = run.call_args
        self.assertEqual(args[0], ["/usr/bin/osascript", "-e", picker._MAC_SCRIPT])
        self.assertIn("path to downloads folder", picker._MAC_SCRIPT)
        self.assertIn("on error number -128", picker._MAC_SCRIPT)
        self.assertFalse(options["shell"])
        self.assertEqual(options["stdin"], subprocess.DEVNULL)

    def test_macos_cancel_and_failure_are_distinct(self):
        with (
            patch.object(picker.sys, "platform", "darwin"),
            patch.object(picker, "_installed", return_value=True),
            patch.object(subprocess, "run") as run,
        ):
            run.return_value = Mock(returncode=0, stdout=b"\n")
            self.assertIsNone(picker.choose_executable())
            for code, output in [(1, b""), (0, b"relative\n"), (0, b"/tmp/\xff\n"),
                                 (0, b"/tmp/path\n/tmp/second\n")]:
                with self.subTest(code=code, output=output):
                    run.return_value = Mock(returncode=code, stdout=output)
                    with self.assertRaises(OSError):
                        picker.choose_executable()

    def test_kdialog_uses_host_libraries_without_changing_the_frozen_process(self):
        with (
            patch.object(picker.sys, "platform", "linux"),
            patch.object(picker.sys, "frozen", True, create=True),
            patch.dict(os.environ, {"WAYLAND_DISPLAY": "wayland-0", "XDG_CURRENT_DESKTOP": "KDE",
                                    "LD_LIBRARY_PATH": "/bundled", "LD_LIBRARY_PATH_ORIG": "/host"}, clear=True),
            patch.object(picker, "_installed", return_value=True) as installed,
            patch.object(picker, "_linux_start_directory", return_value="/home/dj/Downloads"),
            patch.object(subprocess, "run", return_value=Mock(
                returncode=0, stdout=b"/home/dj/Downloads/onetagger-cli\n")) as run,
        ):
            self.assertTrue(picker.available())
            self.assertEqual(picker.choose_executable(), "/home/dj/Downloads/onetagger-cli")
            self.assertEqual(os.environ["LD_LIBRARY_PATH"], "/bundled")
        self.assertEqual(installed.call_args.args, ("/usr/bin/kdialog",))
        args, options = run.call_args
        self.assertEqual(args[0], ["/usr/bin/kdialog", "--title", "Choose OneTagger CLI",
                                   "--getopenfilename", "/home/dj/Downloads"])
        self.assertEqual(options["env"]["LD_LIBRARY_PATH"], "/host")
        self.assertFalse(options["shell"])

    def test_zenity_fallback_uses_a_distinct_cancel_status_and_clears_bundled_libraries(self):
        with (
            patch.object(picker.sys, "platform", "linux"),
            patch.object(picker.sys, "frozen", True, create=True),
            patch.dict(os.environ, {"DISPLAY": ":0", "XDG_CURRENT_DESKTOP": "KDE",
                                    "LD_LIBRARY_PATH": "/bundled", "ZENITY_CANCEL": "8"}, clear=True),
            patch.object(picker, "_installed", side_effect=lambda path: path == "/usr/bin/zenity"),
            patch.object(picker, "_linux_start_directory", return_value="/home/dj/Downloads"),
            patch.object(subprocess, "run", return_value=Mock(returncode=73, stdout=b"")) as run,
        ):
            self.assertIsNone(picker.choose_executable())
            self.assertEqual(os.environ["LD_LIBRARY_PATH"], "/bundled")
            self.assertEqual(os.environ["ZENITY_CANCEL"], "8")
            run.return_value = Mock(returncode=1, stdout=b"")
            with self.assertRaises(OSError):
                picker.choose_executable()
        args, options = run.call_args
        self.assertEqual(args[0], ["/usr/bin/zenity", "--file-selection", "--title",
                                   "Choose OneTagger CLI", "--filename=/home/dj/Downloads/"])
        self.assertNotIn("LD_LIBRARY_PATH", options["env"])
        self.assertEqual(options["env"]["ZENITY_CANCEL"], "73")
        self.assertEqual(options["env"]["ZENITY_ESC"], "73")

    def test_no_linux_display_or_installed_helper_leaves_manual_entry_available(self):
        for environment, installed in [({"PATH": "/tmp/user-supplied"}, True), ({"DISPLAY": ":0"}, False)]:
            with (
                self.subTest(environment=environment),
                patch.object(picker.sys, "platform", "linux"),
                patch.dict(os.environ, environment, clear=True),
                patch.object(picker, "_installed", return_value=installed),
                patch.object(subprocess, "run") as run,
            ):
                self.assertFalse(picker.available())
                with self.assertRaisesRegex(OSError, "path manually"):
                    picker.choose_executable()
            run.assert_not_called()

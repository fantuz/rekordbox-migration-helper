"""Exercise the Windows dialog contract without opening a desktop window."""

import ctypes
from unittest import TestCase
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
            patch.object(picker, "available", return_value=True),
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
            patch.object(picker.sys, "platform", "linux"),
            patch.object(ctypes, "WinDLL", create=True) as load,
        ):
            self.assertFalse(picker.available())
            with self.assertRaises(OSError):
                picker.choose_executable()
        load.assert_not_called()

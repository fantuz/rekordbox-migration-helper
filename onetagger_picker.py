"""Windows file chooser for selecting an installed OneTagger CLI."""

import ctypes
from functools import partial
from pathlib import PureWindowsPath
import sys
from uuid import UUID


_HRESULT = ctypes.c_int32
_DWORD = ctypes.c_uint32
_POINTER = ctypes.c_void_p
_OUT_POINTER = ctypes.POINTER(_POINTER)
_SYSTEM32 = 0x00000800  # LOAD_LIBRARY_SEARCH_SYSTEM32
_CANCELLED = 0x800704C7  # HRESULT_FROM_WIN32(ERROR_CANCELLED)
_FILESYSTEM_PATH = 0x80058000  # SIGDN_FILESYSPATH
_FLAGS = (
    0x00000008  # FOS_NOCHANGEDIR
    | 0x00000040  # FOS_FORCEFILESYSTEM
    | 0x00000800  # FOS_PATHMUSTEXIST
    | 0x00001000  # FOS_FILEMUSTEXIST
    | 0x00100000  # FOS_NODEREFERENCELINKS
    | 0x02000000  # FOS_DONTADDTORECENT
)


class _Guid(ctypes.Structure):
    _fields_ = [
        ("data1", _DWORD),
        ("data2", ctypes.c_uint16),
        ("data3", ctypes.c_uint16),
        ("data4", ctypes.c_ubyte * 8),
    ]


class _Filter(ctypes.Structure):
    _fields_ = [("label", ctypes.c_wchar_p), ("pattern", ctypes.c_wchar_p)]


def _guid(value):
    return _Guid.from_buffer_copy(UUID(value).bytes_le)


_FILE_OPEN_DIALOG = _guid("DC1C5A9C-E88A-4DDE-A5A1-60F82A20AEF7")
_I_FILE_OPEN_DIALOG = _guid("D57C7288-D4AD-4768-BE02-9D969532D960")
_I_SHELL_ITEM = _guid("43826D1E-E718-42EE-BC55-A1E261C37BFE")
_DOWNLOADS = _guid("374DE290-123F-4565-9164-39C4925E467B")
_GUID_POINTER = ctypes.POINTER(_Guid)

# COM slot order from IUnknown, IModalWindow, IFileDialog and IShellItem.
_RELEASE = 2
_SHOW = 3
_SET_FILE_TYPES = 4
_GET_DISPLAY_NAME = 5
_SET_OPTIONS = 9
_GET_OPTIONS = 10
_SET_DEFAULT_FOLDER = 11
_SET_TITLE = 17
_GET_RESULT = 20


def available():
    return sys.platform == "win32" and hasattr(ctypes, "WinDLL")


def _bind(function, result, *arguments):
    function.argtypes = arguments
    function.restype = result
    return function


def _method(instance, slot, result, *arguments):
    vtable = ctypes.cast(instance, ctypes.POINTER(ctypes.POINTER(_POINTER))).contents
    function = ctypes.WINFUNCTYPE(result, _POINTER, *arguments)(vtable[slot])
    return partial(function, instance)


def _check(result):
    if result < 0:
        raise OSError(f"The Windows file chooser failed (0x{result & 0xFFFFFFFF:08X}).")


def _release(instance):
    if instance:
        _method(instance, _RELEASE, _DWORD)()


def _start_in_downloads(dialog):
    shell = ctypes.WinDLL("shell32.dll", winmode=_SYSTEM32)
    get_folder = _bind(shell.SHGetKnownFolderItem, _HRESULT,
                       _GUID_POINTER, _DWORD, _POINTER, _GUID_POINTER, _OUT_POINTER)
    folder = _POINTER()
    try:
        result = get_folder(ctypes.byref(_DOWNLOADS), 0, None, ctypes.byref(_I_SHELL_ITEM), ctypes.byref(folder))
        if result >= 0 and folder:
            _method(dialog, _SET_DEFAULT_FOLDER, _HRESULT, _POINTER)(folder)
    finally:
        _release(folder)


def _choose(dialog, free):
    options = _DWORD()
    _check(_method(dialog, _GET_OPTIONS, _HRESULT, ctypes.POINTER(_DWORD))(ctypes.byref(options)))
    _check(_method(dialog, _SET_OPTIONS, _HRESULT, _DWORD)(options.value | _FLAGS))
    filters = (_Filter * 1)(_Filter("Executable files (*.exe)", "*.exe"))
    _check(_method(dialog, _SET_FILE_TYPES, _HRESULT, _DWORD, ctypes.POINTER(_Filter))(len(filters), filters))
    _check(_method(dialog, _SET_TITLE, _HRESULT, ctypes.c_wchar_p)("Choose OneTagger CLI"))
    _start_in_downloads(dialog)

    result = _method(dialog, _SHOW, _HRESULT, _POINTER)(None)
    if (result & 0xFFFFFFFF) == _CANCELLED:
        return None
    _check(result)

    item, path = _POINTER(), _POINTER()
    try:
        _check(_method(dialog, _GET_RESULT, _HRESULT, _OUT_POINTER)(ctypes.byref(item)))
        if not item:
            raise OSError("The Windows file chooser did not return a file.")
        display_name = _method(item, _GET_DISPLAY_NAME, _HRESULT, _DWORD, _OUT_POINTER)
        _check(display_name(_FILESYSTEM_PATH, ctypes.byref(path)))
        selected = ctypes.wstring_at(path) if path else ""
        if not PureWindowsPath(selected).is_absolute():
            raise OSError("The Windows file chooser did not return an absolute path.")
        return selected
    finally:
        if path:
            free(path)
        _release(item)


def choose_executable():
    """Return the chosen absolute path, or None if the user cancelled."""
    if not available():
        raise OSError("The native executable chooser is available on Windows.")

    ole = ctypes.WinDLL("ole32.dll", winmode=_SYSTEM32)
    initialize = _bind(ole.CoInitializeEx, _HRESULT, _POINTER, _DWORD)
    uninitialize = _bind(ole.CoUninitialize, None)
    create = _bind(ole.CoCreateInstance, _HRESULT,
                   _GUID_POINTER, _POINTER, _DWORD, _GUID_POINTER, _OUT_POINTER)
    free = _bind(ole.CoTaskMemFree, None, _POINTER)
    _check(initialize(None, 0x6))  # COINIT_APARTMENTTHREADED | COINIT_DISABLE_OLE1DDE
    dialog = _POINTER()
    try:
        _check(create(ctypes.byref(_FILE_OPEN_DIALOG), None, 1,  # CLSCTX_INPROC_SERVER
                      ctypes.byref(_I_FILE_OPEN_DIALOG), ctypes.byref(dialog)))
        if not dialog:
            raise OSError("The Windows file chooser could not be created.")
        return _choose(dialog, free)
    finally:
        _release(dialog)
        uninitialize()

"""Native file choosers for selecting an installed OneTagger CLI."""

import ctypes
from functools import partial
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import subprocess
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


def _choose_windows():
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

_MAC_CHOOSER = "/usr/bin/osascript"
_ZENITY = "/usr/bin/zenity"
_KDIALOG = "/usr/bin/kdialog"
_ZENITY_CANCELLED = 73
_TITLE = "Choose OneTagger CLI"
_MAC_SCRIPT = '''
try
    set startFolder to path to downloads folder without folder creation
on error
    set startFolder to path to home folder without folder creation
end try

try
    set cliFile to choose file with prompt "Choose OneTagger CLI" default location startFolder invisibles false showing package contents true
    return POSIX path of cliFile
on error number -128
    return ""
end try
'''.strip()


def _installed(program):
    return Path(program).is_file() and os.access(program, os.X_OK)


def _linux_chooser():
    if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        return None
    desktop = os.environ.get("XDG_CURRENT_DESKTOP", "").casefold().split(":")
    programs = (_KDIALOG, _ZENITY) if "kde" in desktop or "plasma" in desktop else (_ZENITY, _KDIALOG)
    return next((program for program in programs if _installed(program)), None)


def _linux_start_directory():
    try:
        home = Path.home()
        downloads = home / "Downloads"
        if home.is_absolute():
            return str(downloads if downloads.is_dir() else home)
    except (OSError, RuntimeError):
        pass
    return "/"


def _linux_environment(chooser):
    env = os.environ.copy()
    if getattr(sys, "frozen", False):
        original = env.get("LD_LIBRARY_PATH_ORIG")
        if original:
            env["LD_LIBRARY_PATH"] = original
        else:
            env.pop("LD_LIBRARY_PATH", None)
    if chooser == _ZENITY:
        # A dedicated cancel code distinguishes a closed dialog from GTK
        # startup failures that also use exit code 1.
        env.update(ZENITY_OK="0", ZENITY_CANCEL=str(_ZENITY_CANCELLED),
                   ZENITY_ESC=str(_ZENITY_CANCELLED), ZENITY_ERROR="2")
    return env


def _choose_posix(command, *, env=None, cancel_status=None, empty_is_cancel=False):
    try:
        result = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, shell=False, check=False, env=env)
    except OSError:
        raise OSError("The native file chooser could not open.") from None
    if result.returncode == cancel_status:
        return None
    if result.returncode:
        raise OSError("The native file chooser could not open.")

    output = result.stdout.removesuffix(b"\n")
    if not output and empty_is_cancel:
        return None
    try:
        selected = output.decode("utf-8")
    except UnicodeDecodeError:
        raise OSError("The native file chooser did not return a valid path.") from None
    if (len(selected) > 4096 or not PurePosixPath(selected).is_absolute()
            or selected.startswith("//") or any(ord(char) < 32 for char in selected)):
        raise OSError("The native file chooser did not return an absolute local path.")
    return selected


def _choose_linux(chooser):
    env = _linux_environment(chooser)
    folder = _linux_start_directory()
    if chooser == _KDIALOG:
        return _choose_posix([chooser, "--title", _TITLE, "--getopenfilename", folder],
                             env=env, cancel_status=1)
    return _choose_posix([chooser, "--file-selection", "--title", _TITLE,
                          "--filename=" + folder.rstrip("/") + "/"],
                         env=env, cancel_status=_ZENITY_CANCELLED)


def available():
    if sys.platform == "win32":
        return hasattr(ctypes, "WinDLL")
    if sys.platform == "darwin":
        return _installed(_MAC_CHOOSER)
    return sys.platform == "linux" and _linux_chooser() is not None


def choose_executable():
    """Return the chosen absolute path, or None if the user cancelled."""
    if sys.platform == "win32" and available():
        return _choose_windows()
    if sys.platform == "darwin" and available():
        return _choose_posix([_MAC_CHOOSER, "-e", _MAC_SCRIPT], empty_is_cancel=True)
    if sys.platform == "linux":
        chooser = _linux_chooser()
        if chooser:
            return _choose_linux(chooser)
    raise OSError("A native file chooser is unavailable. Enter the OneTagger CLI path manually.")

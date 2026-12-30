"""Device format and read-only cue-sidecar evidence for the USB checker."""

from contextlib import contextmanager
import os
from pathlib import PureWindowsPath
import re
import stat
from time import monotonic

from asset_formats import PROBE_LIMIT, inspect_format
from cleanup_paths import _open_for_hash
from native_grid import pair_mirror

# AlphaTheta's 7.3.0 notice and OneLibrary FAQ, checked 2026-12-10; the original XDJ-1000 predates that notice
# and comes from Pioneer DJ's 2014 announcement. Keep exact model names and the status vocabulary aligned with
# Recordbox: test_usb_deck_fixture.py checks these lists against test_fixtures/usb-deck-compatibility.json (#246).
CLASSIC_MODELS = ('CDJ-3000', 'CDJ-2000NXS2', 'CDJ-2000NXS', 'CDJ-2000',
                  'XDJ-1000MK2', 'XDJ-1000', 'XDJ-700', 'XDJ-XZ', 'XDJ-RX3', 'XDJ-RR')
ONE_LIBRARY_MODELS = ('CDJ-3000X', 'CDJ-1500X', 'OPUS-QUAD', 'OMNIS-DUO', 'XDJ-AZ', 'XDJ-AN')
COMPATIBILITY_SOURCE = (
    'https://alphatheta.com/en/information/'
    'important-notice-rekordbox-ver-7-3-0-automatically-sync-the-libraries-on-your-usb-storage-devices/'
)
CUE_FILENAME = re.compile(r'ANLZ[0-9A-F]{4}\.(?:DAT|EXT|2EX)', re.ASCII | re.IGNORECASE)
MAX_ENTRIES = 20_000  # Includes unrelated files and folders, not just recognized sidecars.
MAX_DEPTH = 6
MAX_READ = 64 * 1024 * 1024
MAX_SECONDS = 10


def one_library_read_failed(findings):
    return any(item['code'] in ('one_library_unreadable', 'one_library_not_accessible') for item in findings)


def deck_compatibility(report):
    fmt = report['format']
    if one_library_read_failed(report['findings']):
        one_status = 'inspection_failed'
    elif report.get('one_library_inspected'):
        one_status = 'inspected'
    else:
        one_status = 'present_unchecked' if report['one_library_detected'] else 'absent'
    return {
        'classic': {
            'status': 'inspected' if report['classic_inspected'] else
                      'inspection_failed' if fmt in ('classic', 'both') else 'absent',
            'models': list(CLASSIC_MODELS),
        },
        'one_library': {
            'status': one_status,
            'models': list(ONE_LIBRARY_MODELS),
        },
        'source': COMPATIBILITY_SOURCE,
        'hardware_playback_verified': False,
    }


def classic_audio(report):
    problems = len({item['track_id'] for item in report['findings']
                    if item['code'] in ('audio_missing', 'audio_empty', 'audio_unsafe_path', 'audio_unreadable')
                    and 'track_id' in item})
    if not report['classic_inspected']:
        outcome = 'not_checked'
    elif problems:
        outcome = 'problems_found'
    elif report['counts']['omitted_findings'] or report['counts']['errors']:
        outcome = 'inconclusive'
    elif not report['tracks']:
        outcome = 'no_tracks'
    else:
        outcome = 'no_problems_reported'
    return {'status': outcome, 'tracks_listed': report['tracks'],
            'reported_tracks_with_problems': problems,
            'findings_truncated': bool(report['counts']['omitted_findings']),
            'audio_decoded': False}


def _link(info):
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, 'st_file_attributes', 0) & 0x400)


def _directory(path):
    info = path.lstat()
    if _link(info) or not stat.S_ISDIR(info.st_mode):
        raise OSError('Not a regular directory')


@contextmanager
def _entries(path, device):
    if os.name == 'nt':
        _directory(path)
        if path.resolve(strict=True) != path or path.stat().st_dev != device:
            raise OSError('Directory is not on this export')
        with os.scandir(path) as entries:
            yield entries
        return
    # Pin each directory before resolving its child, and don't enumerate via
    # a string path that could have been replaced with a symlink.
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    directory = os.open(path.anchor, flags)
    try:
        for part in path.parts[1:]:
            child = os.open(part, flags, dir_fd=directory)
            os.close(directory)
            directory = child
        if os.fstat(directory).st_dev != device:
            raise OSError('Directory is not on this export')
        with os.scandir(directory) as entries:
            yield entries
    finally:
        os.close(directory)


def _windows_final_matches(expected, final):
    # Only normal local drive-letter paths from GetFinalPathNameByHandleW
    # qualify. Do not accept UNC, device or ambiguous volume paths.
    if (
        not final.startswith('\\\\?\\')
        or not re.match(r'^[A-Za-z]:\\', final[4:])
    ):
        return False
    return PureWindowsPath(expected) == PureWindowsPath(final[4:])


def _check_windows_handle(source, path):
    import ctypes
    from ctypes import wintypes
    import msvcrt

    get_final = ctypes.WinDLL('kernel32', use_last_error=True).GetFinalPathNameByHandleW
    get_final.argtypes = (wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD)
    get_final.restype = wintypes.DWORD
    result = ctypes.create_unicode_buffer(32768)
    handle = msvcrt.get_osfhandle(source.fileno())
    size = get_final(handle, result, len(result), 0)  # normalized DOS path
    if not 0 < size < len(result) or not _windows_final_matches(path, result.value):
        raise OSError('Opened sidecar is not on this export')


def _read_file(path, initial):
    # The existing safe-open policy pins parents on POSIX and uses
    # OPEN_REPARSE_POINT | OPEN_NO_RECALL on Windows.
    if os.name == 'nt' and path.resolve(strict=True) != path:
        raise OSError('Sidecar is not on this export')
    with os.fdopen(_open_for_hash(path), 'rb') as source:
        state = os.fstat(source.fileno())
        if _link(state) or not stat.S_ISREG(state.st_mode) or not os.path.samestat(state, initial):
            raise OSError('Sidecar changed since discovery')
        if os.name == 'nt':
            _check_windows_handle(source, path)
        data = source.read(initial.st_size + 1)
        state = os.fstat(source.fileno())
    if len(data) != initial.st_size or state.st_size != initial.st_size or state.st_mtime_ns != initial.st_mtime_ns:
        raise OSError('Sidecar changed while reading')
    return data


def cue_sidecars(root, *, requested):
    """Inspect USBANLZ independently; never infer which catalog owns a sidecar."""
    result = {'status': 'not_checked', 'scope': 'unlinked_usb_analysis_files',
              'files_with_verified_entries': 0, 'files_without_recognized_entries': 0,
              'files_invalid_or_unreadable': 0, 'files_not_checked': 0, 'scan_limited': False,
              'grid_tables_matching': 0, 'grid_tables_cleared': 0, 'grid_tables_mismatched': 0}
    if not requested:
        return result
    # Deliberately use the standard layout only; no search of a desktop library,
    # other content directories, mounts, or arbitrary roots from the helper.
    try:
        _directory(root)
        root = root.resolve(strict=True)
        device = root.stat().st_dev
    except (OSError, RuntimeError):
        result.update(status='unknown', scan_limited=True)
        return result
    try:
        pioneer = root / 'PIONEER'
        _directory(pioneer)
        directory = pioneer / 'USBANLZ'
        _directory(directory)
    except FileNotFoundError:
        result['status'] = 'no_sidecars_found'
        return result
    except OSError:
        result.update(status='unknown', scan_limited=True)
        return result

    started = monotonic()
    entries = 0
    remaining = MAX_READ
    # A DAT and its EXT in one folder: is the EXT's sub-millisecond table current (#292)?
    grid_files = {}

    def scan(path, depth):
        nonlocal remaining, entries
        if depth > MAX_DEPTH:
            result['scan_limited'] = True
            return
        try:
            with _entries(path, device) as directory_entries:
                for entry in directory_entries:
                    if entries >= MAX_ENTRIES or monotonic() - started >= MAX_SECONDS:
                        result['scan_limited'] = True
                        return
                    entries += 1
                    child = path / entry.name
                    candidate = CUE_FILENAME.fullmatch(entry.name)
                    try:
                        info = entry.stat(follow_symlinks=False)
                        # Windows DirEntry.stat() supplies zeros for both
                        # device and inode. Get a fresh, non-following identity
                        # for sidecars before checking the volume or opening.
                        if candidate and not info.st_dev and not info.st_ino and not _link(info):
                            info = child.lstat()
                        if _link(info):
                            result['scan_limited'] = True
                            if candidate:
                                result['files_not_checked'] += 1
                            continue
                        if stat.S_ISDIR(info.st_mode):
                            scan(child, depth + 1)
                            continue
                        if not candidate:
                            continue
                        if info.st_dev != device or not stat.S_ISREG(info.st_mode):
                            result['files_invalid_or_unreadable'] += 1
                            continue
                        charged = info.st_size + 1
                        if info.st_size > PROBE_LIMIT or charged > remaining:
                            result['files_not_checked'] += 1
                            result['scan_limited'] = True
                            continue
                        remaining -= charged
                        data = _read_file(child, info)
                    except OSError:
                        if candidate:
                            result['files_invalid_or_unreadable'] += 1
                        else:
                            result['scan_limited'] = True
                        continue
                    suffix = entry.name[-3:].upper()
                    if suffix in ('DAT', 'EXT'):
                        grid_files.setdefault(str(child)[:-3].casefold(), {})[suffix] = data
                    probe = inspect_format(entry.name, data, len(data))
                    groups = probe.get('cue_groups', ())
                    if probe['validation'] == 'corrupt':
                        result['files_invalid_or_unreadable'] += 1
                    elif probe['validation'] != 'recognized':
                        result['files_not_checked'] += 1
                    elif any(g['entry_validation'] == 'recognized' and g['entries'] for g in groups):
                        result['files_with_verified_entries'] += 1
                        if any(g['entry_validation'] != 'recognized' for g in groups):
                            result['scan_limited'] = True
                    elif any(g['entry_validation'] != 'recognized' for g in groups):
                        result['files_not_checked'] += 1
                    else:
                        result['files_without_recognized_entries'] += 1
        except OSError:
            result['scan_limited'] = True

    # Use the export, not the discovered subtree, as the device boundary.
    scan(directory, 0)
    for pair in grid_files.values():
        if 'DAT' in pair and 'EXT' in pair:
            state = pair_mirror(pair['DAT'], pair['EXT'])['state']
            key = {'populated': 'grid_tables_matching', 'cleared': 'grid_tables_cleared',
                   'mismatch': 'grid_tables_mismatched'}.get(state)
            if key:
                result[key] += 1
    if result['files_with_verified_entries']:
        result['status'] = 'entries_found'
    elif result['scan_limited'] or result['files_invalid_or_unreadable'] or result['files_not_checked']:
        result['status'] = 'unknown'
    elif result['files_without_recognized_entries']:
        result['status'] = 'no_entries_found'
    else:
        result['status'] = 'no_sidecars_found'
    return result

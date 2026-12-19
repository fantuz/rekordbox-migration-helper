"""#252: the on-disk proof behind collection cleanup, on a synthetic Music folder.

Cleanup offers to remove a reference only when the file is proved missing from an always-local Music
folder. These tests run the probe on POSIX with the host treated as macOS, and the Windows and Darwin
system calls against fakes, so the decisions are checked on every CI system.
"""

import ctypes
import errno
import hashlib
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

import cleanup_paths
from cleanup_paths import PathInspector, _os_path


@unittest.skipIf(os.name == 'nt', 'Simulates a macOS host with POSIX paths')
class ProbeTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.music = self.root / 'Music'
        self.music.mkdir()
        devices = {self.root.stat().st_dev, Path(self.root.anchor).stat().st_dev}
        self.inspector = PathInspector('macOS', _os_path(self.music), '', devices)
        self.audio = self.music / 'sample.wav'

    def probe(self, path=None, inspector=None):
        result = dict(os='macOS', volume='/', status='unclassified', size=None, identity=None, stamp=None)
        (inspector or self.inspector)._probe(path or self.audio, result)
        return result

    def local(self):
        """Treat the temporary folder as the macOS startup volume, so inspect() reaches the probe."""
        return patch('cleanup_paths._origin', return_value=('macOS', '/', None))

    def test_inspect_proves_presence_and_absence_end_to_end(self):
        with self.local():
            missing = self.inspector.inspect(self.audio.as_uri())
            self.assertEqual(missing['status'], 'missing')
            self.assertEqual(missing['stamp'], cleanup_paths._stamp(self.music.lstat()))
            self.audio.write_bytes(b'synthetic audio')
            present = self.inspector.inspect(str(self.audio))
            self.assertEqual(present['status'], 'present')
            self.assertEqual(present['size'], 15)
            self.assertEqual(present['identity'], [self.audio.stat().st_dev, self.audio.stat().st_ino])
            self.assertEqual(
                self.inspector.digest(str(self.audio), present, 15),
                (hashlib.sha256(b'synthetic audio').hexdigest(), 15),
            )
            # Never proved on disk: hidden folders, non-audio files and files outside the Music folder.
            for path, status in (
                (self.music / '.hidden' / 'one.wav', 'unclassified'),
                (self.music / 'notes.txt', 'unclassified'),
                (self.root / 'Elsewhere' / 'one.wav', 'outside'),
            ):
                with self.subTest(path=path):
                    self.assertEqual(self.inspector.inspect(str(path))['status'], status)

    def test_an_empty_file_is_neither_present_nor_missing(self):
        self.audio.write_bytes(b'')
        self.assertEqual(self.probe()['status'], 'unavailable')

    def test_a_cloud_placeholder_file_or_folder_is_cloud_not_missing(self):
        self.audio.write_bytes(b'placeholder bytes')
        ino = self.audio.stat().st_ino
        with patch('cleanup_paths.cloud_placeholder', side_effect=lambda info: info.st_ino == ino):
            self.assertEqual(self.probe()['status'], 'cloud')
        folder = self.music / 'Synced'
        folder.mkdir()
        inside = folder / 'away.wav'
        with patch('cleanup_paths.cloud_placeholder', side_effect=lambda info: info.st_ino == folder.stat().st_ino):
            self.assertEqual(self.probe(inside)['status'], 'cloud')

    def test_a_file_under_a_provider_root_is_cloud_even_when_spelled_differently(self):
        synced = self.music / 'Archive'
        synced.mkdir()
        inspector = PathInspector('macOS', _os_path(self.music), '', self.inspector.devices, [_os_path(synced)])
        self.assertEqual(self.probe(synced / 'track.wav', inspector)['status'], 'cloud')

    def test_a_path_whose_real_folder_is_outside_the_music_folder_is_not_probed(self):
        other = self.root / 'Other'
        other.mkdir()
        (other / 'track.wav').write_bytes(b'x')
        self.assertEqual(self.probe(other / 'track.wav')['status'], 'unavailable')

    def test_a_folder_that_changes_during_the_check_proves_nothing(self):
        real = self.inspector._parents
        calls = []

        def parents(path):
            calls.append(path)
            if len(calls) == 2:
                (self.music / 'arrived.wav').write_bytes(b'new file')  # Changes the folder's times.
                os.utime(self.music, ns=(1, 1))
            return real(path)

        with patch.object(self.inspector, '_parents', side_effect=parents):
            result = self.probe()
        self.assertEqual(len(calls), 2)
        self.assertEqual(result['status'], 'unavailable')
        self.assertIsNone(result['stamp'])

    def test_a_finder_alias_is_not_counted_as_the_audio_file(self):
        self.audio.write_bytes(b'alias bytes')
        with (
            patch.object(cleanup_paths.sys, 'platform', 'darwin'),
            patch('cleanup_paths._finder_alias', return_value=True) as alias,
        ):
            self.assertEqual(self.probe()['status'], 'unavailable')
        alias.assert_called_once_with(self.audio)

    def test_digest_refuses_a_file_changed_after_inspection_or_that_cannot_be_opened(self):
        payload = b'review-test' * 100
        self.audio.write_bytes(payload)
        seen = self.probe()
        self.assertEqual(seen['status'], 'present')
        with patch.object(self.inspector, 'inspect', return_value=seen):
            with patch('cleanup_paths._open_for_hash', side_effect=PermissionError(errno.EACCES, 'Synthetic')):
                self.assertEqual(self.inspector.digest(str(self.audio), seen, len(payload)), (None, 0))
            # Same size and identity, a new write time: the evidence no longer describes this file.
            os.utime(self.audio, ns=(1, 1))
            self.assertEqual(self.inspector.digest(str(self.audio), seen, len(payload)), (None, 0))

    def test_digest_needs_room_in_the_byte_allowance_and_a_present_file(self):
        self.audio.write_bytes(b'12345')
        seen = self.probe()
        with (
            patch.object(self.inspector, 'inspect', return_value=seen),
            patch('cleanup_paths._open_for_hash', side_effect=AssertionError('must not open')),
        ):
            self.assertEqual(self.inspector.digest(str(self.audio), seen, 4), (None, 0))
            self.assertEqual(self.inspector.digest(str(self.audio), {**seen, 'status': 'missing'}, 10), (None, 0))


class DarwinFinderInfoTests(unittest.TestCase):
    """_finder_alias reads com.apple.FinderInfo with Darwin's six-argument getxattr."""

    def finder(self, size, flags=b'\x00\x00', code=0):
        def getxattr(path, name, buffer, length, position, options):
            self.assertEqual(name, b'com.apple.FinderInfo')
            self.assertEqual((position, options), (0, 1))  # XATTR_NOFOLLOW: never the link's target.
            if size >= 0:
                ctypes.memmove(buffer, b'\x00' * 8 + flags + b'\x00' * 22, min(size, 32))
            return size

        with (
            patch('cleanup_paths._darwin_getxattr', return_value=getxattr),
            patch.object(ctypes, 'get_errno', return_value=code),
        ):
            return cleanup_paths._finder_alias(Path('/Users/example/Music/track.wav'))

    def test_the_alias_flag_and_short_records_count_as_aliases(self):
        self.assertTrue(self.finder(32, b'\x80\x00'))
        self.assertFalse(self.finder(32, b'\x00\x00'))
        self.assertTrue(self.finder(4))

    def test_a_file_without_finder_information_is_not_an_alias_and_other_errors_are_raised(self):
        self.assertFalse(self.finder(-1, code=getattr(errno, 'ENOATTR', 93)))
        with self.assertRaises(OSError) as raised:
            self.finder(-1, code=errno.EACCES)
        self.assertEqual(raised.exception.errno, errno.EACCES)


class WindowsVolumeTests(unittest.TestCase):
    def kernel(self, directory, drive_type):
        def windows_directory(buffer, size):
            buffer.value = directory
            return len(directory)

        return SimpleNamespace(
            GetSystemWindowsDirectoryW=windows_directory, GetDriveTypeW=MagicMock(return_value=drive_type)
        )

    def test_the_startup_drive_is_local_or_unknown(self):
        for directory, drive_type, expected in (
            ('c:\\Windows', 3, 'C:'),
            ('C:\\Windows', 4, ''),
            ('\\\\server\\share\\Windows', 3, ''),
            ('', 3, ''),
        ):
            with self.subTest(directory=directory, drive_type=drive_type):
                kernel = self.kernel(directory, drive_type)
                with patch.object(ctypes, 'windll', SimpleNamespace(kernel32=kernel), create=True):
                    self.assertEqual(cleanup_paths._windows_volume(), expected)

    def test_the_music_folder_is_read_without_verification_and_freed(self):
        text = ctypes.create_unicode_buffer('C:\\Users\\example\\Music')
        freed = []

        def known_folder(identity, flags, token, pointer):
            self.assertEqual(flags, 0x4000)  # KF_FLAG_DONT_VERIFY: never opens a redirected share.
            pointer._obj.value = ctypes.addressof(text)
            return 0

        shell = SimpleNamespace(SHGetKnownFolderPath=known_folder)
        ole32 = SimpleNamespace(CoTaskMemFree=lambda pointer: freed.append(pointer.value))
        with (
            patch.object(ctypes, 'WinDLL', return_value=shell, create=True),
            patch.object(ctypes, 'windll', SimpleNamespace(ole32=ole32), create=True),
        ):
            self.assertEqual(cleanup_paths._windows_music(), 'C:\\Users\\example\\Music')
        self.assertEqual(freed, [ctypes.addressof(text)])

    def test_a_music_folder_windows_will_not_name_makes_cleanup_review_only(self):
        shell = SimpleNamespace(SHGetKnownFolderPath=lambda *args: 0x80070002)
        with (
            patch.object(ctypes, 'WinDLL', return_value=shell, create=True),
            patch.object(ctypes, 'windll', SimpleNamespace(ole32=MagicMock()), create=True),
        ):
            with self.assertRaisesRegex(ValueError, 'could not be verified'):
                cleanup_paths._windows_music()


class CurrentHostTests(unittest.TestCase):
    @unittest.skipIf(os.name == 'nt', 'Simulates a Windows host on POSIX')
    def test_a_redirected_or_off_drive_windows_profile_cannot_apply(self):
        with tempfile.TemporaryDirectory() as folder:
            home = Path(folder)
            for music, drive in (('D:/Redirected/Music', 'C:'), (str(home / 'Music'), '')):
                with (
                    self.subTest(music=music, drive=drive),
                    patch.object(cleanup_paths.sys, 'platform', 'win32'),
                    patch.object(Path, 'home', return_value=home),
                    patch('cleanup_paths._windows_volume', return_value=drive),
                    patch('cleanup_paths._windows_music', return_value=music),
                    patch('cleanup_paths._registered_roots', side_effect=AssertionError('not reached')),
                ):
                    inspector = PathInspector.current()
                    self.assertEqual(inspector.host, 'Windows')
                    self.assertFalse(inspector.roots_known)
                    self.assertFalse(inspector.can_apply)

    def test_extra_cloud_roots_apply_on_hosts_that_only_review(self):
        with patch.object(cleanup_paths.sys, 'platform', 'linux'):
            inspector = PathInspector.current(extra_cloud_roots=['/srv/Team Share', ''])
        self.assertEqual(inspector.cloud_roots, ('/srv/team share',))
        self.assertEqual(inspector.inspect('/srv/Team Share/set/one.wav')['status'], 'cloud')


if __name__ == '__main__':
    unittest.main()

"""Which folders the clean-up treats as cloud folders: Dropbox configuration and Windows sync roots (#252)."""

import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
import unittest

import cleanup_paths


@unittest.skipIf(sys.platform == 'win32', 'Simulates a macOS host with POSIX paths')
class MacProviderRootsTests(unittest.TestCase):
    def inspect(self, config):
        with TemporaryDirectory() as temporary:
            # Resolved: on macOS the temporary folder is reached through the /var link, which the rule refuses.
            home = Path(temporary).resolve()
            (home / 'Music').mkdir()
            if config is not None:
                (home / '.dropbox').mkdir()
                (home / '.dropbox' / 'info.json').write_text(json.dumps(config), encoding='utf-8')
            with (
                patch.object(cleanup_paths.sys, 'platform', 'darwin'),
                patch.object(cleanup_paths.Path, 'home', lambda: home),
            ):
                return cleanup_paths.PathInspector.current(), home

    def test_dropbox_accounts_become_cloud_roots(self):
        inspector, home = self.inspect(
            {'personal': {'path': '/Users/dj/Dropbox'}, 'business': {'path': '/Users/dj/Team Dropbox'}}
        )
        self.assertTrue(inspector.roots_known)
        self.assertEqual(inspector.host, 'macOS')
        self.assertTrue(inspector._cloud('/Users/dj/Team Dropbox/Music/track.mp3'))
        self.assertFalse(inspector._cloud('/Users/dj/Music/track.mp3'))

    def test_without_a_dropbox_configuration_the_roots_are_still_known(self):
        inspector, _home = self.inspect(None)
        self.assertTrue(inspector.roots_known)

    def test_an_incomplete_dropbox_configuration_makes_the_roots_unknown(self):
        for config in ({'personal': {'host': 1}}, ['not', 'an', 'object'], {'personal': {'path': 'relative/Dropbox'}}):
            with self.subTest(config=config):
                inspector, _home = self.inspect(config)
                self.assertFalse(inspector.roots_known)
                self.assertFalse(inspector.can_apply)


class FakeKey:
    def __init__(self, children=None, values=None):
        self.children, self.values = children or {}, values or []

    def __enter__(self):
        return self

    def __exit__(self, *_exception):
        return False


class WindowsSyncRootTests(unittest.TestCase):
    def registry(self, user_roots):
        manager = FakeKey({'OneDrive!S-1': FakeKey({'UserSyncRoots': FakeKey(values=user_roots)}), 'Empty': FakeKey()})

        def open_key(parent, name):
            if parent in ('HKCU', 'HKLM'):
                if parent == 'HKLM':
                    raise FileNotFoundError(name)
                return manager
            for part in name.split('\\'):
                parent = parent.children.get(part)
                if parent is None:
                    raise FileNotFoundError(name)
            return parent

        return SimpleNamespace(
            HKEY_CURRENT_USER='HKCU',
            HKEY_LOCAL_MACHINE='HKLM',
            REG_SZ=1,
            REG_EXPAND_SZ=2,
            OpenKey=open_key,
            QueryInfoKey=lambda key: (len(key.children), len(key.values)),
            EnumKey=lambda key, index: list(key.children)[index],
            EnumValue=lambda key, index: key.values[index],
            ExpandEnvironmentStrings=lambda value: value.replace('%USERPROFILE%', 'C:\\Users\\dj'),
        )

    def test_registered_sync_roots_are_read_and_expanded(self):
        fake = self.registry([('S-1', 'D:\\Cloud\\Drive', 1), ('S-2', '%USERPROFILE%\\OneDrive', 2)])
        with patch.dict(sys.modules, {'winreg': fake}):
            self.assertEqual(cleanup_paths._registered_roots(), ['D:\\Cloud\\Drive', 'C:\\Users\\dj\\OneDrive'])

    def test_an_unreadable_registration_is_refused(self):
        fake = self.registry([('S-1', b'binary', 3)])
        with patch.dict(sys.modules, {'winreg': fake}):
            with self.assertRaises(ValueError):
                cleanup_paths._registered_roots()


if __name__ == '__main__':
    unittest.main()

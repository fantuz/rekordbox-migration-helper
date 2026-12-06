"""Portable applications must not inject bundled libraries into a system browser."""
import importlib.util
import os
from pathlib import Path
import runpy
import sys
import tempfile
import unittest
from unittest.mock import patch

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
                desktop_launcher.main()
            serve.assert_not_called()
            self.assertIn("was written by Library Workbench 9.0.0", alert.call_args.args[0])
            self.assertIn("Update Library Workbench to open it", alert.call_args.args[0])


if __name__=='__main__':unittest.main()

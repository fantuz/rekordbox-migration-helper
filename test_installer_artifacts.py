"""An installer is publishable only with matching native evidence and portable bytes."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

with patch.object(sys, 'path', [str(Path(__file__).parent / 'packaging'), *sys.path]):
    from installer_artifacts import digest, record_validation, setup_name, verify_and_collect
    from release_tools import archive_name, release_notes


class InstallerArtifactsTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.build = root / 'installer artifacts'
        self.release = root / 'release assets'
        self.build.mkdir()
        self.release.mkdir()
        self.version = '1.3.5-rc.1'
        self.commit = 'a' * 40
        self.setup = self.build / setup_name(self.version, 'windows-x64')
        self.setup.write_bytes(b'tested setup fixture')
        self.portable = self.release / archive_name(self.version, 'windows-x64')
        self.portable.write_bytes(b'tested portable fixture')
        self.report = self.build / 'windows-x64-installer.json'
        self.report.write_text(json.dumps({'status': 'passed', 'version': self.version}), encoding='utf-8')
        self.sums = self.release / 'SHA256SUMS'
        self.sums.write_text(f'{digest(self.portable)}  {self.portable.name}\n', encoding='utf-8')
        record_validation(self.setup, self.portable, self.report, self.commit)

    def collect(self, commit=None):
        return verify_and_collect(self.build, self.release, self.version, commit or self.commit)

    def test_publishes_the_tested_setup_and_keeps_the_portable_download(self):
        downloads = self.collect()
        self.assertEqual((self.release / self.setup.name).read_bytes(), self.setup.read_bytes())
        self.assertEqual(self.sums.read_text(encoding='utf-8').splitlines(),
                         [f'{digest(self.portable)}  {self.portable.name}', f'{digest(self.setup)}  {self.setup.name}'])
        notes = release_notes(self.version, self.commit, f'## {self.version} — 2026-11-29\n\nInstaller test.',
                              installer_downloads=downloads)
        self.assertIn(self.setup.name, notes)
        self.assertIn(self.portable.name, notes)

    def test_rejects_evidence_for_another_commit_or_replaced_bytes(self):
        with self.assertRaisesRegex(ValueError, 'Installer evidence'):
            self.collect('b' * 40)
        for artifact in (self.setup, self.portable):
            with self.subTest(artifact=artifact.name):
                original = artifact.read_bytes()
                artifact.write_bytes(b'replaced')
                with self.assertRaisesRegex(ValueError, 'Installer evidence'):
                    self.collect()
                artifact.write_bytes(original)
        self.assertFalse((self.release / self.setup.name).exists())

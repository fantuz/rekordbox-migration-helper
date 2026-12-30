"""#216, #217: one pinned CPython per package, and the native versions measured inside each package."""

from contextlib import redirect_stdout
from hashlib import sha256
from io import BytesIO, StringIO
import json
from pathlib import Path
import platform
import sqlite3
import ssl
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch
import re
import zipfile

ROOT = Path(__file__).resolve().parent
with patch.object(sys, 'path', [str(ROOT / 'packaging'), *sys.path]):
    import audit_release
    import build_linux_python
    import build_macos
    import build_windows
    import check_python_release
    import native_dependencies
    import runtime_versions
import desktop_launcher

VALID = {
    'windows-x64': {
        'python': '3.14.11',
        'implementation': 'CPython',
        'architecture': 'AMD64',
        'openssl': 'OpenSSL 3.5.10 1 Dec 2026',
        'sqlite': '3.50.4',
        'sqlcipher': '4.22.0 community',
        'sqlcipher_sqlite': '3.55.0',
        'sqlcipher_openssl': 'OpenSSL 3.5.10 1 Dec 2026',
    },
    'macos-arm64': {
        'python': '3.14.11',
        'implementation': 'CPython',
        'architecture': 'arm64',
        'openssl': 'OpenSSL 3.5.10 1 Dec 2026',
        'sqlite': '3.50.4',
        'sqlcipher': '4.22.0 community',
        'sqlcipher_sqlite': '3.55.0',
        'sqlcipher_openssl': 'OpenSSL 3.5.10 1 Dec 2026',
    },
    'macos-x86_64': {
        'python': '3.14.11',
        'implementation': 'CPython',
        'architecture': 'x86_64',
        'openssl': 'OpenSSL 3.5.10 1 Dec 2026',
        'sqlite': '3.50.4',
        'sqlcipher': '4.22.0 community',
        'sqlcipher_sqlite': '3.55.0',
        'sqlcipher_openssl': 'OpenSSL 3.5.10 1 Dec 2026',
    },
    'linux-x86_64': {
        'python': '3.14.11',
        'implementation': 'CPython',
        'architecture': 'x86_64',
        'openssl': 'OpenSSL 3.5.10 1 Dec 2026',
        'sqlite': '3.54.1',
        'sqlcipher': '4.22.0 community',
        'sqlcipher_sqlite': '3.55.0',
        'sqlcipher_openssl': 'OpenSSL 3.5.10 1 Dec 2026',
    },
}


def manifest_for(target, versions):
    """A manifest shaped like the one each native job writes."""
    if target == 'windows-x64':
        return {'platform': 'windows-x86_64', 'windows_validation': {'status': 'passed', 'runtime_versions': versions}}
    return {'platform': target.replace('-x64', '-x86_64'), 'runtime_validation': {'runtime_versions': versions}}


class MeasuredInsidePackageTests(unittest.TestCase):
    def test_the_smoke_test_reports_the_runtime_it_actually_loaded(self):
        output = StringIO()
        with redirect_stdout(output):
            desktop_launcher.smoke_test()
        report = json.loads(output.getvalue())
        measured = report['runtime_versions']
        from sqlcipher3 import dbapi2 as cipher

        self.assertEqual(measured['python'], platform.python_version())
        self.assertEqual(measured['implementation'], platform.python_implementation())
        self.assertEqual(measured['architecture'], platform.machine())
        self.assertEqual(measured['openssl'], ssl.OPENSSL_VERSION)
        self.assertEqual(measured['sqlite'], sqlite3.sqlite_version)
        self.assertEqual(measured['sqlcipher_sqlite'], cipher.sqlite_version)
        self.assertRegex(measured['sqlcipher'], r'^[0-9]+\.[0-9]+\.[0-9]+')
        self.assertTrue(measured['sqlcipher_openssl'])
        # Every field a release requires is recorded. The version floors apply to the
        # packaged runtimes, not to the Python that runs this source test (CI's Ubuntu
        # has SQLite 3.45); ReleaseCheckTests covers them with recorded values.
        for field in runtime_versions.REQUIRED:
            self.assertTrue(measured[field].strip(), field)


class PinnedPythonTests(unittest.TestCase):
    def setUp(self):
        self.pins = runtime_versions.python_pins()

    def test_every_package_has_an_exact_version_in_one_series(self):
        self.assertEqual(set(self.pins['platforms']), set(runtime_versions.PLATFORMS))
        for target, version in self.pins['platforms'].items():
            with self.subTest(target=target):
                self.assertRegex(version, r'^[0-9]+\.[0-9]+\.[0-9]+$')
                self.assertEqual(version.rsplit('.', 1)[0], self.pins['series'])

    def test_a_pin_file_with_a_missing_platform_or_another_series_is_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'pins.json'
            for broken in (
                {
                    'series': '3.13',
                    'platforms': {k: v for k, v in self.pins['platforms'].items() if k != 'macos-arm64'},
                },
                {'series': '3.13', 'platforms': {**self.pins['platforms'], 'macos-arm64': '3.14.2'}},
                {'series': '3.13', 'platforms': {**self.pins['platforms'], 'macos-arm64': '3.13'}},
            ):
                path.write_text(json.dumps(broken), encoding='utf-8')
                with self.subTest(broken=broken), self.assertRaises(ValueError):
                    runtime_versions.python_pins(path)

    def test_even_a_same_series_patch_mismatch_blocks_the_package_set(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'pins.json'
            different = self.pins['series'] + '.0'
            platforms = {**self.pins['platforms'], 'macos-arm64': different}
            path.write_text(json.dumps({**self.pins, 'platforms': platforms}), encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'same CPython patch release'):
                runtime_versions.python_pins(path)

    def test_the_build_scripts_read_the_pins(self):
        platforms = self.pins['platforms']
        self.assertEqual(build_windows.default_python_version(), platforms['windows-x64'])
        self.assertEqual(build_linux_python.VERSION, platforms['linux-x86_64'])
        self.assertIn(build_linux_python.VERSION, build_linux_python.SOURCE_SHA256S)
        self.assertEqual(build_macos.INTEL_PYTHON, platforms['macos-x86_64'])
        self.assertIn(platforms['windows-x64'], build_windows.PINNED_RUNTIMES)

    def test_the_macos_matrix_installs_the_pinned_versions(self):
        path = ROOT / '.github/workflows/check-and-package.yml'
        if not path.exists():
            self.skipTest('the source archive does not include the GitHub workflows')
        workflow = path.read_text(encoding='utf-8')
        job = workflow[workflow.index('\n  macos-app:\n') :]
        job = job[: job.index('\n    steps:\n')]
        # Each matrix row names its architecture, then the exact setup-python version.
        rows = dict(re.findall(r"\n            arch: (\S+)\n(?:            #.*\n)*            python: '([^']+)'", job))
        self.assertEqual(
            rows,
            {'arm64': self.pins['platforms']['macos-arm64'], 'x86_64': self.pins['platforms']['macos-x86_64']},
        )


class NativeProviderTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.wheel('pyrekordbox', '0.5.0', 'sqlcipher3-wheels')
        self.wheel('sqlcipher3-wheels', '0.5.7')
        provider = self.wheel('sqlcipher3', '0.7.0')
        self.digest = sha256(provider.read_bytes()).hexdigest()

    def wheel(self, name, version, requirement=None):
        filename = self.folder / f"{name}-{version}-cp314-cp314-win_amd64.whl"
        contents = f"Name: {name}\nVersion: {version}\n"
        if requirement:
            contents += f"Requires-Dist: {requirement}\n"
        with zipfile.ZipFile(filename, 'w') as archive:
            archive.writestr(f'{name}.dist-info/METADATA', contents)
            if name.startswith('sqlcipher3'):
                archive.writestr('sqlcipher3/dbapi2.py', '')
        return filename

    def test_only_one_provider_survives_native_resolution(self):
        with patch.dict(native_dependencies.WHEEL_DIGESTS, {'win_amd64': self.digest}):
            selected = native_dependencies.native_wheels(self.folder, 'win_amd64')
            self.assertEqual({p.name.split('-')[0] for p in selected}, {'sqlcipher3', 'pyrekordbox'})
            self.assertEqual(len(selected), 2)

    def test_use_the_distribution_metadata_not_vendored_wheel_records(self):
        # setuptools 84.2.1 ships 12 nested METADATA files alongside its own.
        wheel = self.wheel('setuptools', '84.2.1')
        with zipfile.ZipFile(wheel, 'a') as archive:
            for index in range(12):
                archive.writestr(
                    f'setuptools/_vendor/tool{index}.dist-info/METADATA',
                    'Name: nested\nVersion: 1\nRequires-Dist: sqlcipher3-wheels\n',
                )
        with patch.dict(native_dependencies.WHEEL_DIGESTS, {'win_amd64': self.digest}):
            self.assertIn(wheel, native_dependencies.native_wheels(self.folder, 'win_amd64'))
            with zipfile.ZipFile(wheel, 'a') as archive:
                archive.writestr('other.dist-info/METADATA', 'Name: other\nVersion: 1\n')
            with self.assertRaisesRegex(ValueError, 'top-level'):
                native_dependencies.native_wheels(self.folder, 'win_amd64')
            with zipfile.ZipFile(wheel, 'w') as archive:
                archive.writestr('lib/vendor.dist-info/METADATA', 'Name: nested\nVersion: 1\n')
            with self.assertRaisesRegex(ValueError, 'top-level'):
                native_dependencies.native_wheels(self.folder, 'win_amd64')

    def test_wrong_hash_target_and_unreviewed_consumer_fail_closed(self):
        for target in ('win_amd64', 'macosx_11_0_arm64'):
            with self.assertRaisesRegex(ValueError, 'Unverified'):
                native_dependencies.native_wheels(self.folder, target)
        self.wheel('new-consumer', '1.0', 'sqlcipher3-wheels>=0.5')
        with self.assertRaisesRegex(ValueError, 'Recheck pyrekordbox'):
            native_dependencies.native_wheels(self.folder, 'win_amd64')

    def test_all_targets_have_pins_and_the_native_requirement_agrees(self):
        self.assertEqual(len(native_dependencies.WHEEL_DIGESTS), 5)
        for digest in native_dependencies.WHEEL_DIGESTS.values():
            self.assertRegex(digest, '^[0-9a-f]{64}$')
        lines = native_dependencies.NATIVE_REQUIREMENTS.read_text(encoding='utf-8').splitlines()
        self.assertIn(native_dependencies.REPLACEMENT['bundled'], lines)
        self.assertIn(
            native_dependencies.REPLACEMENT['requested'],
            (ROOT / 'requirements.txt').read_text(encoding='utf-8').splitlines(),
        )


class WeeklyReleaseTests(unittest.TestCase):
    pins = {"series": "3.14", "platforms": {"windows-x64": "3.14.11"}}
    stable = {"name": "Python 3.14.11", "is_published": True, "pre_release": False}

    def test_only_stable_releases_in_the_pinned_series_count(self):
        feed = [
            self.stable,
            dict(self.stable, name="Python 3.14.9"),
            dict(self.stable, name="Python 3.15.0"),
            dict(self.stable, name="Python 3.14.12rc1", pre_release=True),
            dict(self.stable, name="Python 3.14.12", is_published=False),
        ]
        urls = []
        self.assertEqual(check_python_release.check_release(self.pins, feed, urls.append), "3.14.11")
        self.assertEqual(
            urls,
            [
                "https://www.python.org/ftp/python/3.14.11/python-3.14.11-embed-amd64.zip",
                "https://www.python.org/ftp/python/3.14.11/Python-3.14.11.tar.xz",
            ],
        )

    def test_new_patch_unknown_pin_and_missing_windows_zip_fail(self):
        with self.assertRaisesRegex(RuntimeError, "3.14.12 is available"):
            feed = [self.stable, dict(self.stable, name="Python 3.14.12")]
            check_python_release.check_release(self.pins, feed, self.fail)
        with self.assertRaisesRegex(RuntimeError, "Cannot confirm"):
            check_python_release.check_release(self.pins, [], self.fail)
        with patch.object(check_python_release, "urlopen", side_effect=OSError("missing ZIP")) as request:
            with self.assertRaisesRegex(OSError, "missing ZIP"):
                check_python_release.check_release(self.pins, [self.stable], check_python_release.require_artifact)
        self.assertTrue(request.call_args.args[0].full_url.endswith("embed-amd64.zip"))


class ReleaseCheckTests(unittest.TestCase):
    def check(self, target, **changes):
        versions = {**VALID[target], **changes}
        return runtime_versions.check_manifest(manifest_for(target, versions), target)

    def test_current_packages_pass(self):
        for target in runtime_versions.PLATFORMS:
            with self.subTest(target=target):
                self.assertEqual(self.check(target), VALID[target])

    def test_a_package_without_measured_versions_is_refused(self):
        for target in runtime_versions.PLATFORMS:
            manifest = manifest_for(target, VALID[target])
            for key in ('windows_validation', 'runtime_validation'):
                manifest.get(key, {}).pop('runtime_versions', None)
            with self.subTest(target=target), self.assertRaisesRegex(ValueError, 'did not record'):
                runtime_versions.check_manifest(manifest, target)
        for field in ('python', 'openssl', 'sqlite', 'sqlcipher_sqlite'):
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, field):
                self.check('macos-arm64', **{field: None})

    def test_a_python_other_than_the_pin_is_refused(self):
        with self.assertRaisesRegex(ValueError, 'CPython 3.13.15.*pinned 3.14.11'):
            self.check('macos-arm64', python='3.13.15')
        with self.assertRaisesRegex(ValueError, 'CPython'):
            self.check('linux-x86_64', implementation='PyPy')

    def test_sqlite_below_the_floor_is_refused(self):
        with self.assertRaisesRegex(ValueError, 'SQLite 3.50.3'):
            self.check('windows-x64', sqlite='3.50.3')
        with self.assertRaisesRegex(ValueError, 'SQLCipher.*SQLite 3.51.0'):
            self.check('macos-x86_64', sqlcipher_sqlite='3.51.0')
        self.check('windows-x64', sqlite='3.54.1', sqlcipher_sqlite='3.55.0')

    def test_bundled_openssl_must_be_the_maintained_lts_line(self):
        # #216: macOS Intel once shipped OpenSSL 3.0.21, past its end of support.
        for target in runtime_versions.PLATFORMS:
            for value in (
                'OpenSSL 3.0.21 1 Aug 2026',
                'OpenSSL 3.5.8 25 Aug 2026',
                'OpenSSL 3.5.9-dev',
                'LibreSSL 3.3.6',
            ):
                with self.subTest(target=target, value=value), self.assertRaisesRegex(ValueError, 'OpenSSL'):
                    self.check(target, openssl=value)
            self.check(target, openssl='OpenSSL 3.5.10 1 Dec 2026')

    def test_both_providers_must_report_supported_versions_on_every_target(self):
        for target in runtime_versions.PLATFORMS:
            for field in ('openssl', 'sqlcipher_openssl'):
                for value in ('OpenSSL 1.1.1k  FIPS 25 Mar 2021', 'OpenSSL 3.6.0 1 Oct 2025', None):
                    with self.subTest(target=target, field=field, value=value), self.assertRaises(ValueError):
                        self.check(target, **{field: value})
            manifest = manifest_for(target, VALID[target])
            manifest['dependencies'] = [{'name': 'sqlcipher3_wheels', 'version': '0.5.7'}]
            with self.assertRaisesRegex(ValueError, 'superseded'):
                runtime_versions.check_manifest(manifest, target)


def archive_bytes(target, manifest):
    data = json.dumps(manifest).encode()
    buffer = BytesIO()
    if target == 'linux-x86_64':
        with tarfile.open(fileobj=buffer, mode='w:gz') as archive:
            member = tarfile.TarInfo('Library Workbench/BUILD-MANIFEST.json')
            member.size = len(data)
            archive.addfile(member, BytesIO(data))
    else:
        member = (
            'Library Workbench.app/Contents/Resources/BUILD-MANIFEST.json'
            if target.startswith('macos')
            else 'Library Workbench/BUILD-MANIFEST.json'
        )
        with zipfile.ZipFile(buffer, 'w') as archive:
            archive.writestr(member, data)
    return buffer.getvalue()


class PublishedReleaseAuditTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.assets = self.root / 'assets'
        self.assets.mkdir()
        self.output = self.root / 'lists'
        self.version = '1.10.0'

    def publish(self, versions=True, tamper=None):
        sums = []
        for target in runtime_versions.PLATFORMS:
            manifest = manifest_for(target, VALID[target]) if versions else {'platform': target}
            manifest['dependencies'] = [
                {'name': 'Flask', 'version': '3.1.3'},
                {'name': 'jaraco.classes', 'version': '3.4.0'},
            ]
            if target == 'windows-x64':
                manifest['dependencies'].append({'name': 'pywin32-ctypes', 'version': '0.2.3'})
            suffix = '.tar.gz' if target == 'linux-x86_64' else '.zip'
            path = self.assets / f'Library-Workbench-{self.version}-{target}{suffix}'
            path.write_bytes(archive_bytes(target, manifest))
            sums.append(f'{sha256(path.read_bytes()).hexdigest()}  {path.name}')
        (self.assets / 'SHA256SUMS').write_text('\n'.join(sums) + '\n', encoding='utf-8')
        if tamper:
            tamper.write_bytes(tamper.read_bytes() + b'\0')

    def test_writes_one_pinned_list_per_platform_and_checks_native_versions(self):
        self.publish()
        report = audit_release.audit(self.assets, self.output)
        self.assertEqual(report['version'], self.version)
        windows = (self.output / 'windows-x64.txt').read_text(encoding='utf-8').splitlines()
        self.assertEqual(windows, ['flask==3.1.3', 'jaraco-classes==3.4.0', 'pywin32-ctypes==0.2.3'])
        self.assertNotIn('pywin32-ctypes==0.2.3', (self.output / 'linux-x86_64.txt').read_text(encoding='utf-8'))
        self.assertEqual(report['platforms']['macos-arm64']['runtime_versions'], VALID['macos-arm64'])

    def test_a_release_without_measured_versions_is_listed_with_a_warning(self):
        self.publish(versions=False)
        report = audit_release.audit(self.assets, self.output)
        self.assertTrue((self.output / 'linux-x86_64.txt').is_file())
        self.assertIn('did not record', report['platforms']['linux-x86_64']['warning'])

    def test_an_archive_that_differs_from_the_published_checksum_is_refused(self):
        self.publish()
        self.publish(tamper=self.assets / f'Library-Workbench-{self.version}-macos-arm64.zip')
        with self.assertRaisesRegex(ValueError, 'checksum'):
            audit_release.audit(self.assets, self.output)

    def test_a_published_package_below_the_floor_fails_the_audit(self):
        VALID_BACKUP = VALID['windows-x64']
        VALID['windows-x64'] = {**VALID_BACKUP, 'sqlite': '3.49.0'}
        try:
            self.publish()
        finally:
            VALID['windows-x64'] = VALID_BACKUP
        with self.assertRaisesRegex(ValueError, 'SQLite 3.49.0'):
            audit_release.audit(self.assets, self.output)
        # Every list is still written, so the per-platform dependency audits run as well.
        for target in runtime_versions.PLATFORMS:
            self.assertTrue((self.output / f'{target}.txt').is_file())


if __name__ == '__main__':
    unittest.main()

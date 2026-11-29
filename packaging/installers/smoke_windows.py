"""Qualify the Windows setup executable using a disposable runner workspace."""
import argparse
from contextlib import contextmanager
import ctypes
from ctypes import wintypes
from hashlib import file_digest
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch
import urllib.request
from urllib.parse import urlencode, urlsplit


sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from smoke_desktop import FIXTURE


APP_NAME = 'Library Workbench'
APP_ID = 'LibraryWorkbench.Windows.x64'
APP_MUTEX = r'Local\LibraryWorkbenchInstaller'
UNINSTALL_KEY = r'Software\Microsoft\Windows\CurrentVersion\Uninstall' + '\\' + APP_ID + '_is1'
SILENT = ('/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART')
VERSION = re.compile(r'[0-9]+\.[0-9]+\.[0-9]+(?:-(?:alpha|beta|rc)\.[0-9]+)?')
TRACK_ID = 'synthetic-1'
COMMENT = 'Installer upgrade saved comment — 日本 é'


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def registration():
    import winreg

    entries = set()
    for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
        try:
            key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY, 0, winreg.KEY_READ | view)
        except FileNotFoundError:
            continue
        with key:
            entries.add(tuple(winreg.QueryValueEx(key, name)[0] for name in (
                'InstallLocation', 'DisplayVersion', 'UninstallString')))
    require(len(entries) <= 1, 'Found conflicting per-user uninstall registrations')
    return next(iter(entries), None)


def shortcut_files():
    programs = Path(os.environ['APPDATA']) / 'Microsoft/Windows/Start Menu/Programs'
    return list(programs.rglob(APP_NAME + '.lnk'))


def running_executable(pid):
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                                ctypes.POINTER(wintypes.DWORD)]
    kernel.QueryFullProcessImageNameW.restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        buffer = ctypes.create_unicode_buffer(32768)
        length = wintypes.DWORD(len(buffer))
        if not kernel.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(length)):
            raise ctypes.WinError(ctypes.get_last_error())
        return Path(buffer.value)
    finally:
        kernel.CloseHandle(handle)


def install(setup, root, version, log):
    subprocess.run([str(setup), *SILENT, '/SP-', '/NOCLOSEAPPLICATIONS', '/NORESTARTAPPLICATIONS',
                    '/RESTARTEXITCODE=42', '/DIR=' + str(root), '/LOG=' + str(log)],
                   timeout=120, check=True)
    entry = registration()
    require(bool(entry) and Path(entry[0]).resolve() == root and entry[1] == version,
            'Unexpected install location or version in the per-user registration')
    installed = root / 'versions' / version
    require((installed / 'VERSION').read_text(encoding='utf-8').strip() == version,
            'Installed VERSION does not match installer metadata')
    return installed


def uninstall(root, log):
    entry = registration()
    require(bool(entry) and Path(entry[0]).resolve() == root,
            'Missing test registration or uninstall points outside the test folder')
    uninstaller = Path(entry[2].strip('"')).resolve()
    require(uninstaller.parent == root and re.fullmatch(r'unins[0-9]{3}\.exe', uninstaller.name),
            'Unexpected registered uninstall executable')
    subprocess.run([str(uninstaller), *SILENT, '/LOG=' + str(log)], timeout=120, check=True)
    # Inno removes the uninstall launcher after its process has exited.
    deadline = time.monotonic() + 15
    while (uninstaller.exists() or registration() is not None or shortcut_files()) and time.monotonic() < deadline:
        time.sleep(.2)
    # Earlier portable runtimes may have generated new Python bytecode after
    # Setup recorded the files it owns. The installer does not own those files.
    leftovers = inventory(root, allow_generated_cache=True)
    require(not leftovers and registration() is None and not shortcut_files(),
            f'Uninstall left program files or registration: {list(leftovers)[:5]}')


def inventory(folder, *, allow_generated_cache=False):
    result = {}
    for path in folder.rglob('*'):
        require(not path.is_symlink() and not path.is_junction(), 'Installer payload contains a linked path')
        if path.is_file():
            relative = path.relative_to(folder)
            if allow_generated_cache and path.suffix == '.pyc' and path.parent.name == '__pycache__':
                continue
            with path.open('rb') as source:
                result[relative] = file_digest(source, 'sha256').hexdigest()
    return result


def verify_payload(installed, expected, *, after_repair=False):
    if after_repair:
        # The embedded Python can refresh caches after the first launch.
        expected = {name: digest for name, digest in expected.items()
                    if name.suffix != '.pyc' or name.parent.name != '__pycache__'}
    require(inventory(installed, allow_generated_cache=after_repair) == expected,
            'Installed files differ from validated portable payload')


def installer_mutex_exists():
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.OpenMutexW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
    kernel.OpenMutexW.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel.OpenMutexW(0x00100000, False, APP_MUTEX)  # SYNCHRONIZE
    if handle:
        kernel.CloseHandle(handle)
        return True
    error = ctypes.get_last_error()
    if error != 2:  # ERROR_FILE_NOT_FOUND
        raise ctypes.WinError(error)
    return False


def application_environment(data):
    env = dict(os.environ)
    for name in ('PYTHONHOME', 'PYTHONPATH', 'VIRTUAL_ENV', '__PYVENV_LAUNCHER__'):
        env.pop(name, None)
    # Use the case-insensitive Windows environment mapping before copying it.
    root = Path(os.environ['SystemRoot'])
    env.update(PATH=os.pathsep.join((str(root / 'System32'), str(root))),
               LIBRARY_WORKBENCH_DATA_DIR=str(data), LIBRARY_WORKBENCH_NO_BROWSER='1',
               LIBRARY_WORKBENCH_DISABLE_MUSICBRAINZ='1')
    return env


@contextmanager
def application(installed, data, expect_mutex):
    environment = application_environment(data)
    instance = data / 'instance.json'
    require(not instance.exists(), 'The isolated Workbench workspace is already active')
    shortcuts = shortcut_files()
    require(len(shortcuts) == 1, 'Expected exactly one Workbench Start menu shortcut')
    # Exercise the shell link directly. Legacy readers can lose characters
    # from its target in paths outside the runner's ANSI code page.
    with patch.dict(os.environ, environment, clear=True):
        os.startfile(str(shortcuts[0]), 'open', cwd=str(installed))
    # The Windows GUI launcher starts the bundled Python process and exits.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    base = token = None

    def request(path, body=None):
        payload = None if body is None else json.dumps(body).encode('utf-8')
        headers = {'Content-Type': 'application/json'}
        if token:
            headers['X-Workbench-Token'] = token
        with opener.open(urllib.request.Request(base + path, data=payload, headers=headers), timeout=5) as response:
            return json.load(response)

    try:
        deadline = time.monotonic() + 45
        while time.monotonic() < deadline:
            try:
                info = json.loads(instance.read_text(encoding='utf-8'))
                base = info['url']
                url = urlsplit(base)
                require(url.scheme == 'http' and url.netloc == f'127.0.0.1:{url.port}'
                        and not (url.path or url.query or url.fragment), 'Expected an isolated loopback app')
                status = request('/api/status')
                require(status['app_id'] == 'library-workbench', 'Unexpected response from installed launcher')
                token = status['token']
                break
            except (OSError, ValueError, KeyError):
                time.sleep(.2)
        require(token, 'Installed Workbench did not start; inspect its application log')
        image = running_executable(info['pid'])
        require((installed / 'runtime/pythonw.exe').samefile(image),
                f'Start menu shortcut launched {str(image)!r} instead of the installed version')
        require(Path(request('/api/workspace')['root']).resolve() == data, 'App opened a different workspace')
        if expect_mutex:
            require(installer_mutex_exists(), 'Running Workbench did not hold the installer mutex')
        yield request, environment
    finally:
        if token:
            request('/api/desktop/stop', {'acknowledged': True})
            deadline = time.monotonic() + 20
            while (instance.exists() or installer_mutex_exists()) and time.monotonic() < deadline:
                time.sleep(.2)
            require(not instance.exists() and not installer_mutex_exists(), 'Installed app did not stop cleanly')


def wait_for_job(request, job):
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        detail = request('/api/tasks/' + job)
        if detail['status'] == 'complete':
            return detail['result']
        require(detail['status'] not in ('error', 'cancelled'), 'Synthetic library job failed: ' + str(detail))
        time.sleep(.2)
    raise RuntimeError('Synthetic library job did not finish')


def seed_workspace(request, environment, installed, source):
    source.mkdir()
    database = source / 'master.db'
    subprocess.run([str(installed / 'runtime/python.exe'), '-c', FIXTURE, str(database)],
                   cwd=installed / 'app', env=environment, timeout=30, check=True)
    scan = request('/api/analyzer', {'path': str(source), 'version': '7.0.0'})
    captured = wait_for_job(request, scan['job'])
    require(captured['read_status'] == 'checked' and not captured['source_writes'],
            'Could not read the synthetic library without writing to it')
    saved = request('/api/lab/snapshots', {'source': captured['id'], 'label': 'Installer CI library'})
    snapshot = wait_for_job(request, saved['job'])['id']
    contents = request('/api/lab/tracks?' + urlencode({'snapshot': snapshot}))
    request('/api/lab/overrides', {'snapshot': snapshot, 'track_id': TRACK_ID, 'field': 'comment',
                                  'value': COMMENT, 'edit_revision': contents['edit_revision']})
    return snapshot


def check_workspace(request, snapshot):
    query = urlencode({'snapshot': snapshot, 'track_id': TRACK_ID})
    found = request('/api/lab/track?' + query)
    require(found['overrides']['comment']['value'] == COMMENT, 'Saved track comment changed or was lost')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--installer', required=True, type=Path)
    parser.add_argument('--payload', required=True, type=Path, help='Extracted, validated Windows portable folder')
    parser.add_argument('--report', required=True, type=Path)
    parser.add_argument('--previous-installer', type=Path)
    parser.add_argument('--previous-version')
    args = parser.parse_args()
    if bool(args.previous_installer) != bool(args.previous_version):
        parser.error('--previous-installer and --previous-version must be supplied together')
    require(os.name == 'nt' and os.environ.get('GITHUB_ACTIONS') == 'true',
            'This installer smoke test requires a disposable Windows GitHub Actions runner')
    require(registration() is None and not shortcut_files() and not installer_mutex_exists(),
            'Refusing to use a runner with a pre-existing Workbench installation or session')
    version = (args.payload / 'VERSION').read_text(encoding='utf-8').strip()
    require(VERSION.fullmatch(version) and (args.previous_version is None or
            (VERSION.fullmatch(args.previous_version) and args.previous_version != version)),
            'Invalid current or previous application version')
    manifest = json.loads((args.payload / 'BUILD-MANIFEST.json').read_text(encoding='utf-8'))
    require(manifest['version'] == version and manifest['windows_runtime_test'] == 'passed',
            'Setup qualification requires a validated portable payload')
    expected = inventory(args.payload)
    logs = args.report.resolve().parent / 'installer-logs'
    logs.mkdir(parents=True, exist_ok=True)
    setup = args.installer.resolve(strict=True)
    current_at_first_install = args.previous_installer is None
    first_setup = setup if current_at_first_install else args.previous_installer.resolve(strict=True)
    first_version = version if current_at_first_install else args.previous_version

    with tempfile.TemporaryDirectory(prefix='Workbench 日本 é ', dir=os.environ['RUNNER_TEMP']) as temporary:
        work = Path(temporary).resolve()
        root, data = work / 'Install root', work / 'Workspace data'
        try:
            previous = install(first_setup, root, first_version, logs / 'first-install.log')
            if current_at_first_install:
                verify_payload(previous, expected)
            with application(previous, data, current_at_first_install) as (request, environment):
                snapshot = seed_workspace(request, environment, previous, work / 'Synthetic library')
                check_workspace(request, snapshot)

            installed = install(setup, root, version, logs / 'upgrade-or-repair.log')
            verify_payload(installed, expected, after_repair=current_at_first_install)
            with application(installed, data, True) as (request, _):
                check_workspace(request, snapshot)

            uninstall(root, logs / 'uninstall.log')
            require((data / 'workbench-sidecar.sqlite3').is_file(), 'Uninstall removed the isolated workspace')
            installed = install(setup, root, version, logs / 'fresh-reinstall.log')
            verify_payload(installed, expected)
            with application(installed, data, True) as (request, _):
                check_workspace(request, snapshot)
            uninstall(root, logs / 'final-uninstall.log')
            require((data / 'workbench-sidecar.sqlite3').is_file(), 'Final uninstall removed the isolated workspace')
        finally:
            app_log = data / 'application.log'
            if app_log.is_file():
                (logs / 'application.log').write_bytes(app_log.read_bytes())
            if registration() is not None and not (data / 'instance.json').exists():
                uninstall(root, logs / 'cleanup-uninstall.log')

    args.report.write_text(json.dumps({
        'status': 'passed', 'version': version, 'previous_version': args.previous_version,
        'installed_payload_files': len(expected), 'installed_payload_matches_portable': True,
        'per_user_registration_and_shortcut': True, 'installed_launcher': True,
        'installer_mutex': True, 'workspace_preserved_after_upgrade_and_reinstall': True,
        'uninstall_removed_program_files': True,
    }, indent=2) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()

"""Compile Windows Setup from a native-tested Workbench portable archive."""
import argparse
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from installer_artifacts import setup_name
from release_tools import normalized_version, reject_library_payloads


def extract_payload(archive_path, directory):
    with ZipFile(archive_path) as archive:
        names = set()
        for item in archive.infolist():
            path = PurePosixPath(item.filename)
            if (not path.parts or path.parts[0] != 'Library Workbench' or
                    '..' in path.parts or '\\' in item.filename or ':' in item.filename or
                    path.as_posix().casefold() in names or stat.S_ISLNK(item.external_attr >> 16)):
                raise ValueError('Unexpected Windows portable archive entry')
            names.add(path.as_posix().casefold())
        reject_library_payloads(archive.namelist())
        manifest = json.loads(archive.read('Library Workbench/BUILD-MANIFEST.json'))
        version = normalized_version(manifest['version'])
        if (manifest.get('windows_runtime_test') != 'passed' or
                not re.fullmatch(r'[0-9a-f]{40}', manifest.get('windows_validation', {}).get('commit') or '')):
            raise ValueError('Use a portable archive that passed native Windows validation')
        if archive.read('Library Workbench/VERSION').decode('utf-8').strip() != version:
            raise ValueError('Portable version and manifest do not agree')
        archive.extractall(directory)
    return directory / 'Library Workbench', version


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--portable', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--compiler', type=Path)
    args = parser.parse_args()
    compiler = args.compiler or shutil.which('ISCC.exe')
    if not compiler:
        compiler = Path(os.environ.get('ProgramFiles(x86)', r'C:\Program Files (x86)')) / 'Inno Setup 6/ISCC.exe'
    if not Path(compiler).is_file():
        raise RuntimeError('Inno Setup 6 compiler was not found. Supply --compiler.')
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='Workbench installer ') as temporary:
        payload, version = extract_payload(args.portable, Path(temporary))
        name = setup_name(version, 'windows-x64')
        numeric = version.split('-', 1)[0] + '.0'
        subprocess.run([str(compiler), '/Qp', '/O' + str(output),
                        '/DPayloadDir=' + str(payload), '/DReleaseVersion=' + version,
                        '/DNumericVersion=' + numeric, '/DSetupName=' + Path(name).stem,
                        str(Path(__file__).with_name('windows.iss'))], check=True, timeout=300)
    if not (output / name).is_file():
        raise RuntimeError('Inno Setup did not produce the expected executable')
    print(output / name)


if __name__ == '__main__':
    main()

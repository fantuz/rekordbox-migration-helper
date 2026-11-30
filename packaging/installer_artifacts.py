"""Name and verify platform installer artifacts separately from portable archives."""
import argparse
from hashlib import file_digest
import json
from pathlib import Path
import shutil

from release_tools import archive_name, normalized_version


# The portable archives remain the source-of-truth packages. Each installer
# carries evidence binding its tested executable to its validated portable input.
INSTALLER_SUFFIXES = {'windows-x64': '-setup.exe'}
INSTALLER_ARTIFACTS = frozenset(platform + '-installer' for platform in INSTALLER_SUFFIXES)
INSTALLER_DOWNLOAD_INFO = {
    'windows-x64': ('Windows x64 installer', 'Run Setup for this Windows account'),
}


def setup_name(version, platform):
    return f'Library-Workbench-{normalized_version(version)}-{platform}{INSTALLER_SUFFIXES[platform]}'


def digest(path):
    with path.open('rb') as stream:
        return file_digest(stream, 'sha256').hexdigest()


def record_validation(installer, portable, report, commit):
    installer, portable, report = map(Path, (installer, portable, report))
    evidence = json.loads(report.read_text(encoding='utf-8'))
    if evidence.get('status') != 'passed':
        raise ValueError('Native installer validation did not pass')
    evidence.update(commit=commit, setup_sha256=digest(installer), portable_sha256=digest(portable))
    report.write_text(json.dumps(evidence, indent=2) + '\n', encoding='utf-8')


def verify_and_collect(staging, destination, version, commit):
    staging, destination = Path(staging), Path(destination)
    packages = []
    for platform in INSTALLER_SUFFIXES:
        name = setup_name(version, platform)
        installer = unique_artifact(staging, name)
        report = unique_artifact(staging, platform + '-installer.json')
        evidence = json.loads(report.read_text(encoding='utf-8'))
        portable = destination / archive_name(version, platform)
        setup_digest = digest(installer)
        if (evidence.get('status') != 'passed' or evidence.get('version') != version or
                evidence.get('commit') != commit or evidence.get('setup_sha256') != setup_digest or
                evidence.get('portable_sha256') != digest(portable)):
            raise ValueError('Installer evidence does not match the tested release assets: ' + name)
        packages.append((platform, installer, setup_digest))
    checksums = destination / 'SHA256SUMS'
    with checksums.open('a', encoding='utf-8') as stream:
        for _, installer, setup_digest in packages:
            shutil.copyfile(installer, destination / installer.name)
            stream.write(setup_digest + '  ' + installer.name + '\n')
    return [(INSTALLER_DOWNLOAD_INFO[platform][0], installer.name, INSTALLER_DOWNLOAD_INFO[platform][1])
            for platform, installer, _ in packages]


def unique_artifact(staging, name):
    matches = list(staging.rglob(name))
    if len(matches) != 1 or not matches[0].is_file() or matches[0].is_symlink():
        raise ValueError('Missing or ambiguous installer artifact: ' + name)
    return matches[0]


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Bind a successful native installer test to the tested bytes')
    parser.add_argument('--installer', required=True)
    parser.add_argument('--portable', required=True)
    parser.add_argument('--report', required=True)
    parser.add_argument('--commit', required=True)
    args = parser.parse_args()
    record_validation(args.installer, args.portable, args.report, args.commit)

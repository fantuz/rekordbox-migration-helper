"""Select a fully validated default-branch build of this exact release source."""
import os
from pathlib import Path
import re
from urllib.parse import urlencode
import urllib.error

from installer_artifacts import INSTALLER_ARTIFACTS
from prepare_release import github_reader
from release_tools import ROOT, normalized_version

REQUIRED_ARTIFACTS = {
    'windows-x64-portable', 'macos-arm64-portable', 'macos-x86_64-portable',
    'linux-x86_64-portable', 'linux-source', 'release-set-validation',
} | INSTALLER_ARTIFACTS


def is_validated_package_run(run, repository, branch):
    return (
        run.get('event') == 'push'
        and run.get('head_branch') == branch
        and (run.get('head_repository') or {}).get('full_name') == repository
        and run.get('path') == '.github/workflows/check-and-package.yml'
        and run.get('status') == 'completed'
        and run.get('conclusion') == 'success'
    )


def has_release_artifacts(read, run_id):
    artifacts = read(f'actions/runs/{run_id}/artifacts?per_page=100').get('artifacts', [])
    available = {row['name'] for row in artifacts if not row.get('expired', True)}
    return REQUIRED_ARTIFACTS <= available


def select_build(read, commit, version, source_version, repository, branch='main', pinned_run_id=''):
    # Native builds embed VERSION. A manual version override requires fresh packages.
    if normalized_version(version) != normalized_version(source_version):
        if pinned_run_id:
            raise ValueError('The requested release version must match VERSION to reuse a pinned build')
        return None

    if pinned_run_id:
        if not re.fullmatch(r'[1-9][0-9]*', pinned_run_id):
            raise ValueError('The pinned package run ID must be a positive integer')
        run_id = int(pinned_run_id)
        run = read(f'actions/runs/{run_id}')
        if (run.get('id') != run_id or run.get('head_sha') != commit
                or not is_validated_package_run(run, repository, branch)):
            raise ValueError('The pinned run must be a successful package build for the exact source commit')
        if not has_release_artifacts(read, run_id):
            raise ValueError('The pinned package run is missing one or more validated release artifacts')
        return run_id

    query = urlencode({'event': 'push', 'branch': branch, 'head_sha': commit,
                       'status': 'success', 'per_page': 20})
    runs = read('actions/workflows/check-and-package.yml/runs?' + query).get('workflow_runs', [])
    for run in runs:
        if run.get('head_sha') == commit and is_validated_package_run(run, repository, branch):
            run_id = int(run['id'])
            if has_release_artifacts(read, run_id):
                return run_id
    return None


def main():
    repo = os.environ['GITHUB_REPOSITORY']
    pinned_run_id = os.environ.get('PINNED_PACKAGE_RUN_ID', '')
    require_validated = os.environ.get('REQUIRE_VALIDATED_BUILD') == 'true'
    run = None
    try:
        run = select_build(github_reader(repo), os.environ['GITHUB_SHA'],
                           os.environ['REQUESTED_RELEASE_VERSION'],
                           (ROOT / 'VERSION').read_text(encoding='utf-8'), repo,
                           os.environ.get('RELEASE_DEFAULT_BRANCH') or 'main', pinned_run_id)
    except (urllib.error.URLError, ValueError, KeyError) as error:
        if pinned_run_id or require_validated:
            raise
        print(f'No reusable build could be selected ({type(error).__name__}).')
    if require_validated and run is None:
        raise ValueError('Automatic publication requires an available exact-source validated main build')
    with Path(os.environ['GITHUB_OUTPUT']).open('a', encoding='utf-8') as output:
        output.write(f"reuse_run_id={run if run is not None else ''}\n")
    print(f'Reusing validated main build {run}' if run else 'Building fresh native packages')


if __name__ == '__main__':
    main()

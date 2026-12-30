"""Release planning and artifact verification, also used by the web-run workflow."""
from datetime import date
from hashlib import file_digest, sha256
from html import escape
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tarfile
import zipfile

from runtime_versions import check_manifest as check_runtime_versions

ROOT = Path(__file__).resolve().parents[1]
RELEASE_BODY_MAX_BYTES = 120_000
VERSION_PATTERN = re.compile(r"(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)(?:-(?:alpha|beta|rc)\.(?:0|[1-9]\d*))?")
PACKAGE_FORMATS = {'windows-x64': '.zip', 'macos-x86_64': '.zip', 'macos-arm64': '.zip', 'linux-x86_64': '.tar.gz', 'linux-source': '.tar.gz'}


def normalized_version(value):
    value = str(value).strip().removeprefix("v")
    if not VERSION_PATTERN.fullmatch(value):
        raise ValueError("Use a version such as 0.4.0 or 0.4.0-rc.1")
    return value


def build_version():
    return normalized_version(os.environ.get("LIBRARY_WORKBENCH_VERSION") or (ROOT/"VERSION").read_text(encoding="utf-8"))


def release_is_preview(version, requested=False):
    return bool(requested) or '-' in normalized_version(version)


def archive_name(version, platform):
    return 'Library-Workbench-'+normalized_version(version)+'-'+platform+PACKAGE_FORMATS[platform]


def archive_names(version):
    return [archive_name(version, platform) for platform in PACKAGE_FORMATS]


def release_plan(requested, ref, default_branch="main"):
    if ref.startswith("refs/tags/"):
        tag=ref.removeprefix("refs/tags/")
        version=normalized_version(tag)
        if tag!="v"+version:
            raise ValueError("Release tags must use the canonical v<version> form")
        if requested and normalized_version(requested)!=version:
            raise ValueError("Requested version does not match the release tag")
    elif ref == "refs/heads/"+default_branch:
        version = normalized_version(requested or (ROOT/"VERSION").read_text(encoding="utf-8"))
    else:
        raise ValueError("Start releases from the default branch or its version tags; merge the reviewed changes first")
    return {"version": version, "tag": "v"+version}


def commit_history(commit, root=ROOT):
    """Read every reachable commit, including merged branches and full messages."""
    if not re.fullmatch(r'[0-9a-f]{40}',commit):raise ValueError('Use the checked release commit SHA')
    def git(*args):
        return subprocess.run(['git',*args],cwd=root,check=True,capture_output=True,
                              text=True,encoding='utf-8',timeout=30).stdout
    if git('rev-parse','--is-shallow-repository').strip()!='false':
        raise ValueError('Full commit history requires a complete checkout')
    values=git('log','--reverse','--topo-order','-z','--format=%H%x00%aI%x00%an%x00%B',commit,'--').split('\0')
    if values[-1]!='' or (len(values)-1)%4:raise ValueError('Incomplete release commit history')
    records=[dict(zip(('sha','date','author','message'),values[i:i+4])) for i in range(0,len(values)-1,4)]
    if not records or records[-1]['sha']!=commit:raise ValueError('Commit history does not end at the release source')
    return records


def full_commit_log(version,commit,history):
    header='Library Workbench '+normalized_version(version)+' — full commit log\nSource commit: '+commit+'\nCommits: '+str(len(history))+'\nOrder: oldest to newest, including merges and full messages.\n\n'
    return header+'\n'.join('commit '+r['sha']+'\nAuthor: '+r['author']+'\nDate: '+r['date']+'\n\n'+r['message'] for r in history)


def changelog_notes(version, changelog):
    """Return the reviewed notes for one dated version section."""
    version=normalized_version(version)
    headings = list(re.finditer(r"(?m)^## " + re.escape(version) + r"(?:[ \t].*)?$", changelog))
    if len(headings) != 1:
        raise ValueError(f"Add exactly one dated changelog section for {version}: ## {version} — YYYY-MM-DD")
    heading = headings[0]
    dated = re.fullmatch(r"## " + re.escape(version) + r" — ([0-9]{4}-[0-9]{2}-[0-9]{2})[ \t]*", heading.group())
    if dated is None:
        raise ValueError(f"Use a dated changelog heading: ## {version} — YYYY-MM-DD")
    try:
        date.fromisoformat(dated.group(1))
    except ValueError as error:
        raise ValueError(f"Use a valid changelog date for {version}") from error
    notes = re.split(r"(?m)^## ", changelog[heading.end():], maxsplit=1)[0].strip()
    if not notes:
        raise ValueError(f"The release notes for {version} must not be empty")
    if re.search(r"(?im)^###[ \t]+(?:Downloads|Full commit log)[ \t]*#*[ \t]*$", notes):
        raise ValueError("The release template adds the Downloads and Full commit log sections")
    return notes


def release_notes(version, commit, changelog, history=None, previous_tag=None, installer_downloads=(),
                  macos_release_metadata=False, *, developer_id=False):
    version=normalized_version(version)
    intro=changelog_notes(version, changelog)
    repository=os.environ.get('GITHUB_REPOSITORY','fantuz/rekordbox-migration-helper')
    base='https://github.com/'+repository
    asset=base+'/releases/download/v'+version+'/'
    downloads='| Platform / file | Direct download | Start here |\n| --- | --- | --- |\n'+''.join(
        '| '+label+' | [Download now]('+asset+archive_name(version,platform)+') | '+instruction+' |\n'
        for platform,label,instruction in (
            ('windows-x64','Windows x64','Extract ZIP; open **Library Workbench.exe**'),
            ('macos-x86_64','Mac Intel','Extract ZIP; open **Library Workbench.app**'),
            ('macos-arm64','Mac Apple Silicon / ARM64','Extract ZIP; open **Library Workbench.app**'),
            ('linux-x86_64','Linux x86-64 portable','Extract TAR.GZ; open **Library Workbench** (Python included)'),
            ('linux-source','Linux source','Extract TAR.GZ; run **start.sh** with Python 3.13+')))
    for label, name, instruction in installer_downloads:
        downloads += f'| {label} | [Download now]({asset}{name}) | {instruction} |\n'
    downloads += '| Checksums | [SHA256SUMS](' + asset + 'SHA256SUMS) | Verify the release packages |\n'
    if macos_release_metadata:
        downloads += '| macOS bundle identities | [MACOS-CODE-SIGNATURES.json](' + asset + 'MACOS-CODE-SIGNATURES.json) | Compare signed executable identities by architecture |\n'
        downloads += '| Homebrew cask definition | [library-workbench.rb](' + asset + 'library-workbench.rb) | Update the tap pin for this release |\n'
    if history is not None:
        downloads+='| Complete commit history | [COMMIT-LOG.txt]('+asset+'COMMIT-LOG.txt) | All '+str(len(history))+' commits and full messages |\n'
    macos_signing = (
        "Both apps carry a Developer ID Application signature and a stapled Apple notarization ticket."
        if developer_id else "Both apps use ad-hoc signatures and ship without Apple notarization."
    )
    notes = ("Library Workbench "+version+"\n\n"+intro+"\n\n"
            "### Downloads\n\n"+downloads+"\n"
            "- Windows x64: extract the complete ZIP and open Library Workbench.exe. Python and dependencies are bundled.\n"
            "- On macOS, choose arm64 (Apple Silicon) or x86_64 (Intel), extract and open Library Workbench.app. "
            f"{macos_signing}\n"
            "- Linux x86-64: extract the complete portable TAR.GZ and open Library Workbench. Requires glibc 2.28+ and a browser; Python is bundled. Tested on Ubuntu 22.04. ARM and Alpine/musl need the source version.\n"
            "- Linux source: extract the source archive and run start.sh with Python 3.13 or newer.\n\n"
            "All packages passed their native CI runtime checks and share the release source. SHA256SUMS lists the release packages.\n\n"
            "Keep an untouched rekordbox Backup Library backup before transformation. Native ZIP restore inside rekordbox remains experimental; validate in an isolated library first.\n\n"
            "Source commit: [`"+commit[:7]+"`]("+base+"/commit/"+commit+")\n")

    if history is not None:
        total = len(history)
        notes += (f'\n### Full commit log\n\nThe attached [COMMIT-LOG.txt]({asset}COMMIT-LOG.txt) '
                  f'includes all {total} reachable commits, oldest first, with authors, dates and full messages.\n\n')
        if previous_tag:
            from urllib.parse import quote
            notes += f'[Changes since {escape(previous_tag)}]({base}/compare/{quote(previous_tag, safe="")}...v{version})\n\n'
    budget = RELEASE_BODY_MAX_BYTES - len(notes.encode('utf-8'))
    if budget < 0:
        raise ValueError('Release notes exceed the release body size budget; shorten the changelog section')
    if not history:
        return notes

    def opening(label):
        return f'<details>\n<summary>{label}</summary>\n\n'

    closing = '\n</details>\n'
    # Reserve enough space for either label and keep the newest contiguous rows.
    budget -= len(opening(f'Show the latest {total} of {total} commits')) + len(closing)
    rows = []
    for record in reversed(history):
        subject = escape(record['message'].split('\n', 1)[0], quote=False).replace('@', '&#64;')
        subject = re.sub(r'([\\\[\]_*`])',r'\\\1', subject)
        sha = record['sha']
        row = f'- [`{sha[:7]}`]({base}/commit/{sha}) {subject}\n'
        size = len(row.encode('utf-8'))
        if size > budget:
            break
        rows.append(row)
        budget -= size
    if not rows:
        return notes
    label = f'Show all {total} commits' if len(rows) == total else f'Show the latest {len(rows)} of {total} commits'
    return notes + opening(label) + ''.join(reversed(rows)) + closing


def reject_library_payloads(names):
    """Release packages contain software and documentation, never music or library databases."""
    audio=('.mp3','.flac','.wav','.wave','.aif','.aiff','.aac','.m4a','.ogg','.opus','.wma','.alac')
    databases={'master.db','datafile.edb','extdata.edb','database v2'}
    for name in names:
        normalized=name.replace('\\','/').lower()
        if normalized.endswith(audio) or normalized.rsplit('/',1)[-1] in databases:
            raise ValueError('Music or library data is not a release input: '+name)


MACOS_IDENTITY_MEMBER = 'MACOS-BUNDLE-IDENTITY.json'
MACOS_EXECUTABLE_MEMBER = 'Library Workbench.app/Contents/MacOS/Library Workbench'
MACOS_STAPLED_TICKET = 'Library Workbench.app/Contents/CodeResources'
MACOS_SEAL = 'Library Workbench.app/Contents/_CodeSignature/CodeResources'
MACOS_BUNDLE_IDENTIFIER = 'org.fantuz.rekordbox-migration-helper'
MACOS_SIGNATURES_FILE = 'MACOS-CODE-SIGNATURES.json'
DEVELOPER_TEAM_ID = 'Z5RR42UDV5'
CERTIFICATE_SHA256 = '63416fcdcf2fa177aa346a85ddf8e0ca7b1090569eee332d472c4ec0e5dfd633'


def macos_identity(archive, manifest, name, version, commit, *, developer_id=False):
    """Check the native job's evidence against the requested policy and the packaged executable."""
    architecture = 'arm64' if name.endswith('-macos-arm64.zip') else 'x86_64'
    executable = MACOS_EXECUTABLE_MEMBER
    if (archive.namelist().count(MACOS_IDENTITY_MEMBER) != 1
            or archive.namelist().count(executable) != 1):
        raise ValueError('Missing or ambiguous macOS bundle identity: ' + name)
    if archive.getinfo(MACOS_IDENTITY_MEMBER).file_size > 8192:
        raise ValueError('Oversized macOS bundle identity: ' + name)
    identity = json.loads(archive.read(MACOS_IDENTITY_MEMBER))
    if not isinstance(identity, dict):
        raise ValueError('Invalid macOS bundle identity: ' + name)
    expected = {
        'schema': 2 if developer_id else 1, 'bundle_identifier': MACOS_BUNDLE_IDENTIFIER,
        'executable': executable, 'architecture': architecture,
        'version': version, 'commit': commit, 'signature': 'developer-id' if developer_id else 'ad-hoc',
        'macos_version': manifest.get('macos_build'),
    }
    if developer_id:
        # Stapling adds a ticket outside the resource seal. The final ZIP must
        # retain both files after the native job validates them on macOS.
        for member in (MACOS_STAPLED_TICKET, MACOS_SEAL):
            entries = [entry for entry in archive.infolist() if entry.filename == member]
            if (len(entries) != 1 or not entries[0].file_size
                    or stat.S_IFMT(entries[0].external_attr >> 16) not in (0, stat.S_IFREG)):
                raise ValueError(f'Expected one nonempty macOS signature file {member} in {name}')
        submission = identity.get('notarization_id')
        if (manifest.get('signing') != 'Developer ID Application'
                or not isinstance(submission, str)
                or submission == '00000000-0000-0000-0000-000000000000'
                or not re.fullmatch(r'[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}', submission)):
            raise ValueError('Invalid macOS Developer ID signing or notarization record: ' + name)
        expected.update(team_id=DEVELOPER_TEAM_ID, certificate_sha256=CERTIFICATE_SHA256,
                        notarization_id=submission, notarization_status='Accepted', stapled=True, gatekeeper=True)
    elif manifest.get('signing') == 'Developer ID Application':
        raise ValueError('Unexpected macOS Developer ID signing record: ' + name)
    if (manifest.get('platform') != 'macos-' + architecture
            or not isinstance(expected['macos_version'], str)
            or not re.fullmatch(r'[0-9]+(?:\.[0-9]+){1,2}', expected['macos_version'])
            # JSON numbers (including 1) cannot stand in for verified boolean results.
            or any(type(identity.get(key)) is not type(value) or identity[key] != value
                   for key, value in expected.items())
            or not isinstance(identity.get('cdhash'), str)
            or not re.fullmatch(r'[a-f0-9]{40}', identity['cdhash'])):
        raise ValueError('macOS bundle identity does not match the release: ' + name)
    with archive.open(executable) as stream:
        digest = file_digest(stream, 'sha256').hexdigest()
    if identity.get('executable_sha256') != digest:
        raise ValueError('macOS signed executable checksum mismatch: ' + name)
    return dict(expected, cdhash=identity['cdhash'], executable_sha256=digest)


LICENSE_INDEXES = {
    'windows-x64': 'Library Workbench/licenses/INDEX.json',
    'macos-arm64': 'Library Workbench.app/Contents/Resources/licenses/INDEX.json',
    'macos-x86_64': 'Library Workbench.app/Contents/Resources/licenses/INDEX.json',
    'linux-x86_64': 'Library Workbench/licenses/INDEX.json',
}


def check_license_index(read, names, target, manifest):
    """#218: the licence index lists the native components and, on Linux and macOS, every recorded
    distribution, and each text it lists is in the package unchanged."""
    index_name = LICENSE_INDEXES[target]
    if index_name not in names:
        raise ValueError('Package has no licence index: ' + target)
    index = json.loads(read(index_name))
    base = index_name.rsplit('/', 1)[0] + '/'
    native = index.get('native_components') or []
    if not {'sqlcipher', 'openssl-3'} <= {row.get('component') for row in native}:
        raise ValueError('The licence index does not list SQLCipher and OpenSSL: ' + target)
    if any(row.get('component') == 'openssl-1.1.1' for row in native):
        raise ValueError('Unexpected legacy OpenSSL library in the ' + target + ' package')
    notices = [notice for row in native for notice in row.get('notices', [])]
    if target != 'windows-x64':
        # Windows unpacks whole wheels, so each dist-info carries its own licence files.
        notices.append(index.get('cpython_license') or {})
        canonical = lambda name: re.sub(r'[-_.]+', '-', name).lower()
        listed = {canonical(row['name']): row for row in index.get('distributions', [])}
        for dependency in manifest.get('dependencies', []):
            entry = listed.get(canonical(dependency['name']))
            if not entry or entry.get('version') != dependency['version'] or not entry.get('notices'):
                raise ValueError(f"No licence text for {dependency['name']} {dependency['version']} in the {target} package")
            notices.extend(entry['notices'])
    for notice in notices:
        member = base + str(notice.get('path'))
        if member not in names or sha256(read(member)).hexdigest() != notice.get('sha256'):
            raise ValueError('Licence text missing or changed in the ' + target + ' package: ' + member)


def verify_assets(directory, version, commit, *, developer_id=False):
    directory=Path(directory)
    version=normalized_version(version)
    # Native source digests must be established before the Linux archive is checked.
    names=archive_names(version)
    sources={}
    checksums=[]
    macos_signatures = []
    present={p.name for p in directory.glob("Library-Workbench-*") if p.name.endswith((".zip",".tar.gz"))}
    if present!=set(names):raise ValueError("The release must contain exactly the five expected archives")
    def validate_manifest(manifest, runtime_key, target):
        built_commit=manifest.get('commit') or manifest.get('windows_validation',{}).get('commit')
        if manifest.get('version')!=version or manifest.get(runtime_key)!='passed' or built_commit!=commit:
            raise ValueError('Package version, commit or runtime validation does not match this release')
        # #216, #217: the CPython pinned for this package, and native versions measured inside it, above the floors.
        check_runtime_versions(manifest, target)
        if not manifest.get('application_sources'):raise ValueError('Package has no source digests')
        for source,digest_value in manifest['application_sources'].items():
            if source in sources and sources[source]!=digest_value:raise ValueError('Package source mismatch: '+source)
            sources[source]=digest_value
    for name in names:
        path=directory/name
        if not path.is_file() or path.is_symlink():raise ValueError("Missing release artifact: "+name)
        digest=sha256(path.read_bytes()).hexdigest()
        checksum=path.with_suffix(".sha256") if name.endswith(".zip") else path.with_suffix(".gz.sha256")
        if checksum.read_text(encoding="utf-8").strip()!=digest+"  "+name:
            raise ValueError("Release checksum mismatch: "+name)
        checksums.append(digest+"  "+name)
        if name.endswith(".zip"):
            with zipfile.ZipFile(path) as archive:
                reject_library_payloads(archive.namelist())
                if archive.testzip() is not None:raise ValueError("Corrupt package: "+name)
                manifest_names=[n for n in archive.namelist() if n.endswith("/BUILD-MANIFEST.json")]
                if len(manifest_names)!=1:raise ValueError("Missing or ambiguous build manifest")
                manifest=json.loads(archive.read(manifest_names[0]))
                target = 'windows-x64' if name.endswith('-windows-x64.zip') else 'macos-arm64' if name.endswith('-macos-arm64.zip') else 'macos-x86_64'
                check_license_index(archive.read, set(archive.namelist()), target, manifest)
                if name.endswith('-windows-x64.zip'):
                    validate_manifest(manifest, 'windows_runtime_test', 'windows-x64')
                    runtime=manifest.get('python') or {}
                    # #217: the embedded Python matched its publisher's digest or one pinned in build_windows.py.
                    if not (runtime.get('publisher_digest_checked') is True or runtime.get('pinned_digest_checked') is True):
                        raise ValueError('Windows runtime digest was not checked against the publisher or a pinned digest')
                else:
                    validate_manifest(manifest, 'macos_runtime_test', 'macos-arm64' if name.endswith('-macos-arm64.zip') else 'macos-x86_64')
                    identity = macos_identity(archive, manifest, name, version, commit, developer_id=developer_id)
                    macos_signatures.append(dict(identity, archive=name, archive_sha256=digest))
        elif name.endswith('-linux-x86_64.tar.gz'):
            with tarfile.open(path) as archive:
                reject_library_payloads(archive.getnames())
                manifests=[m for m in archive.getmembers() if m.name.endswith('/BUILD-MANIFEST.json')]
                if len(manifests)!=1 or not manifests[0].isfile():raise ValueError('Missing or ambiguous build manifest')
                manifest=json.load(archive.extractfile(manifests[0]))
                if manifest.get('platform')!='linux-x86_64':raise ValueError('Unexpected Linux package platform')
                files={m.name for m in archive.getmembers() if m.isfile()}
                check_license_index(lambda member: archive.extractfile(member).read(), files, 'linux-x86_64', manifest)
                validate_manifest(manifest,'linux_runtime_test','linux-x86_64')
        else:
            with tarfile.open(path) as archive:
                reject_library_payloads(archive.getnames())
                available={}
                for member in archive.getmembers():
                    parts=Path(member.name).parts
                    relative="/".join(parts[1:])
                    hidden=any(p.startswith(".") for p in parts[1:]) and relative!=".gitattributes"
                    if not member.isfile() or not parts or parts[0]!="library-workbench" or ".." in parts or hidden:
                        raise ValueError("Unexpected source archive entry: "+member.name)
                    if relative.endswith((".db",".sqlite3",".xml",".zip")):
                        raise ValueError("Private library data is not a release input")
                    available[relative]=archive.extractfile(member).read()
                if available.get("VERSION",b"").decode().strip()!=version:raise ValueError("Source archive version mismatch")
                for source,digest_value in sources.items():
                    if source not in available or sha256(available[source]).hexdigest()!=digest_value:
                        raise ValueError("Source archive differs from packaged application: "+source)
    # The two protected native jobs submit separate, architecture-specific apps.
    if developer_id and len({row['notarization_id'] for row in macos_signatures}) != 2:
        raise ValueError('Expected separate macOS notarization submissions for Intel and Apple Silicon')
    signatures = directory / MACOS_SIGNATURES_FILE
    report = {'schema': 2 if developer_id else 1, 'bundles': macos_signatures}
    signatures.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    (directory/"SHA256SUMS").write_text("\n".join(checksums)+"\n",encoding="utf-8")
    return names

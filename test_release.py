from hashlib import sha256
import importlib.util
from io import BytesIO
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tarfile
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import urllib.error
import warnings
import zipfile


spec=importlib.util.spec_from_file_location('workbench_release_tools',Path(__file__).parent/'packaging/release_tools.py')
release=importlib.util.module_from_spec(spec)
with patch.object(sys,'path',[str(Path(__file__).parent/'packaging'),*sys.path]):
    spec.loader.exec_module(release)
    import prepare_release
    from prepare_release import validate_release_target
RUNNER=Path(__file__).parent/'packaging/run_unit_suite.py'


class ReleaseTests(unittest.TestCase):
    def test_plain_versions_publish_stable_unless_preview_is_requested(self):
        self.assertFalse(release.release_is_preview('0.4.5'))
        self.assertTrue(release.release_is_preview('0.4.5',requested=True))
        for suffix in ('alpha.1','beta.2','rc.1'):
            self.assertTrue(release.release_is_preview('0.4.6-'+suffix))
        with self.assertRaises(ValueError):release.release_is_preview('not-a-version')

    def test_native_artifact_layouts_are_collected_without_private_or_unexpected_files(self):
        import sys
        with patch.object(sys,'path',[str(Path(__file__).parent/'packaging'),*sys.path]):
            from collect_release_assets import collect
            self.packages();destination=self.root/'flat';windows=next(self.root.glob('*windows*.zip'))
            nested=self.root/'releases';nested.mkdir();windows.rename(nested/windows.name)
            (self.root/'private.db').write_bytes(b'never a release input')
            names=collect(self.root,destination,self.version)
            self.assertEqual(len(names),10);self.assertFalse((destination/'private.db').exists())
            self.assertEqual(len(release.verify_assets(destination,self.version,self.commit)),5)
    def setUp(self):
        temporary=tempfile.TemporaryDirectory();self.addCleanup(temporary.cleanup);self.root=Path(temporary.name)
        self.commit='a'*40;self.version='0.4.0';self.source=b'# synthetic source\n'

    def runtime_versions(self,platform,**changes):
        # #216, #217: what the packaged smoke test measured inside each package.
        pins=json.loads((Path(__file__).parent/'packaging/python-runtimes.json').read_text(encoding='utf-8'))['platforms']
        return {'python':pins[platform],'implementation':'CPython','architecture':'x86_64',
                'openssl':'OpenSSL 3.5.10 1 Dec 2026',
                'sqlite':'3.50.4','sqlcipher':'4.22.0 community','sqlcipher_sqlite':'3.55.0',
                'sqlcipher_openssl':'OpenSSL 3.5.10 1 Dec 2026',**changes}

    def licence_files(self,platform,manifest,drop=None):
        # #218: the licence index and the texts it lists, as license_inventory.py writes them.
        base={'windows-x64':'Library Workbench/licenses/','linux-x86_64':'Library Workbench/licenses/'}.get(
            platform,'Library Workbench.app/Contents/Resources/licenses/')
        texts={'native/sqlcipher/SQLCipher-LICENSE.md':b'SQLCipher notice','native/openssl-3/OpenSSL-3-LICENSE.txt':b'Apache notice'}
        entry=lambda path:{'path':path,'sha256':sha256(texts[path]).hexdigest()}
        index={'schema':1,'native_components':[{'component':'sqlcipher','notices':[entry('native/sqlcipher/SQLCipher-LICENSE.md')]},
                                               {'component':'openssl-3','notices':[entry('native/openssl-3/OpenSSL-3-LICENSE.txt')]}]}
        if platform!='windows-x64':
            texts['cpython/LICENSE.txt']=b'PSF notice'
            index['cpython_license']=entry('cpython/LICENSE.txt')
            index['distributions']=[]
            for dependency in manifest.get('dependencies',[]):
                path='python-packages/'+dependency['name']+'/LICENSE';texts[path]=b'notice for '+dependency['name'].encode()
                index['distributions'].append({'name':dependency['name'],'version':dependency['version'],'notices':[entry(path)]})
        files={base+path:data for path,data in texts.items() if path!=drop}
        if drop!='INDEX.json':files[base+'INDEX.json']=json.dumps(index).encode()
        return files

    def packages(self,wrong_commit=False,private_source=False,invalid_mac_identity=False,unchecked_runtime=False,runtime_changes=None,
                 licence_drop=None,dependencies=(),developer_id=False,identity_changes=None,signing='Developer ID Application'):
        runtime_changes=runtime_changes or {}
        for platform in ('windows-x64','macos-arm64','macos-x86_64'):
            manifest={'version':self.version,'application_sources':{'app.py':sha256(self.source).hexdigest()}}
            measured={'runtime_versions':self.runtime_versions(platform,**runtime_changes.get(platform,{}))}
            if platform.startswith('windows'):
                manifest.update(windows_runtime_test='passed',windows_validation={'commit':'b'*40 if wrong_commit else self.commit,**measured},
                                python={'version':measured['runtime_versions']['python'],'publisher_digest_checked':not unchecked_runtime,'pinned_digest_checked':False})
                path='Library Workbench/BUILD-MANIFEST.json'
            else:
                manifest.update(macos_runtime_test='passed',commit=self.commit,platform=platform,macos_build='15.7',
                                runtime_validation=measured)
                if developer_id:
                    manifest['signing'] = signing
                path='Library Workbench.app/Contents/Resources/BUILD-MANIFEST.json'
            manifest['dependencies']=list(dependencies)
            file=self.root/('Library-Workbench-'+self.version+'-'+platform+'.zip')
            with zipfile.ZipFile(file,'w') as archive:
                archive.writestr(path,json.dumps(manifest))
                for member,data in self.licence_files(platform,manifest,(licence_drop or {}).get(platform)).items():
                    archive.writestr(member,data)
                if platform.startswith('macos'):
                    executable = (platform + ' synthetic signed executable').encode()
                    identity = {
                        'schema': 1, 'bundle_identifier': release.MACOS_BUNDLE_IDENTIFIER,
                        'executable': release.MACOS_EXECUTABLE_MEMBER,
                        'executable_sha256': 'a'*64 if invalid_mac_identity else sha256(executable).hexdigest(),
                        'cdhash': 'b'*40, 'architecture': platform.removeprefix('macos-'),
                        'version': self.version, 'commit': self.commit,
                        'signature': 'ad-hoc', 'macos_version': '15.7',
                    }
                    if developer_id:
                        archive.writestr('Library Workbench.app/Contents/CodeResources', b'stapled ticket')
                        archive.writestr('Library Workbench.app/Contents/_CodeSignature/CodeResources', b'code seal')
                        identity.update(
                            schema=2, signature='developer-id', team_id='Z5RR42UDV5',
                            certificate_sha256='63416fcdcf2fa177aa346a85ddf8e0ca7b1090569eee332d472c4ec0e5dfd633',
                            notarization_id='57ebcc34-c917-4bfb-aa23-d1dea8703e0' + ('1' if platform.endswith('arm64') else '2'),
                            notarization_status='Accepted', stapled=True, gatekeeper=True,
                        )
                    if identity_changes and platform == 'macos-arm64':
                        identity.update(identity_changes)
                    archive.writestr(release.MACOS_EXECUTABLE_MEMBER, executable)
                    archive.writestr(release.MACOS_IDENTITY_MEMBER, json.dumps(identity))
        file=self.root/('Library-Workbench-'+self.version+'-linux-x86_64.tar.gz')
        manifest={'version':self.version,'platform':'linux-x86_64','linux_runtime_test':'passed',
                  'commit':self.commit,'application_sources':{'app.py':sha256(self.source).hexdigest()},
                  'runtime_validation':{'runtime_versions':self.runtime_versions('linux-x86_64',**runtime_changes.get('linux-x86_64',{}))},
                  'dependencies':list(dependencies)}
        with tarfile.open(file,'w:gz') as archive:
            content=json.dumps(manifest).encode()
            member=tarfile.TarInfo('Library Workbench/BUILD-MANIFEST.json');member.size=len(content)
            archive.addfile(member,BytesIO(content))
            for name,data in self.licence_files('linux-x86_64',manifest,(licence_drop or {}).get('linux-x86_64')).items():
                member=tarfile.TarInfo(name);member.size=len(data);archive.addfile(member,BytesIO(data))
            link=tarfile.TarInfo('Library Workbench/libpython.so');link.type=tarfile.SYMTYPE;link.linkname='_internal/libpython.so'
            archive.addfile(link)
        file=self.root/('Library-Workbench-'+self.version+'-linux-source.tar.gz')
        with tarfile.open(file,'w:gz') as archive:
            for name,content in [('app.py',self.source),('.gitattributes',b'static/vendor.js -text\n'),('VERSION',(self.version+'\n').encode()),*([('.data/private.db',b'private')] if private_source else [])]:
                member=tarfile.TarInfo('library-workbench/'+name);member.size=len(content);archive.addfile(member,BytesIO(content))
        for file in self.root.iterdir():
            if file.name.endswith(('.zip','.tar.gz')):
                checksum=file.with_suffix('.sha256') if file.suffix=='.zip' else file.with_suffix('.gz.sha256')
                checksum.write_text(sha256(file.read_bytes()).hexdigest()+'  '+file.name+'\n',encoding='utf-8')

    def test_a_windows_package_whose_runtime_digest_was_not_checked_is_refused(self):
        # #217: the embedded Python must match its publisher's digest or a digest pinned in the build script.
        self.packages(unchecked_runtime=True)
        with self.assertRaisesRegex(ValueError,'Windows runtime digest'):
            release.verify_assets(self.root,self.version,self.commit)

    def test_a_package_without_measured_runtime_versions_or_off_its_pin_is_refused(self):
        # #216, #217: each package records the CPython and native libraries it loaded, and runs the pinned CPython.
        for platform,changes,message in (('linux-x86_64',{'sqlite':None},'did not record sqlite'),
                                         ('macos-arm64',{'python':'3.13.15'},'CPython 3.13.15'),
                                         ('windows-x64',{'openssl':'OpenSSL 3.0.21 1 Aug 2026'},'3.5 LTS'),
                                         ('linux-x86_64',{'openssl':'OpenSSL 1.1.1k'},'3.5 LTS'),
                                         ('macos-arm64',{'sqlcipher_openssl':'OpenSSL 3.6.0 1 Oct 2025'},'SQLCipher'),
                                         ('windows-x64',{'sqlcipher_openssl':None},'did not record sqlcipher_openssl'),
                                         ('macos-x86_64',{'sqlcipher_sqlite':'3.50.0'},'below the minimum')):
            with self.subTest(platform=platform):
                for file in self.root.iterdir():file.unlink()
                self.packages(runtime_changes={platform:changes})
                with self.assertRaisesRegex(ValueError,message):
                    release.verify_assets(self.root,self.version,self.commit)

    def test_every_package_carries_the_licence_texts_its_index_lists(self):
        # #218: native notices on every platform; on Linux and macOS a text for each recorded distribution.
        self.packages(dependencies=[{'name':'jaraco.classes','version':'3.4.0'}])
        release.verify_assets(self.root,self.version,self.commit)
        for platform,drop in (('windows-x64','native/sqlcipher/SQLCipher-LICENSE.md'),('linux-x86_64','cpython/LICENSE.txt'),
                              ('macos-arm64','python-packages/jaraco.classes/LICENSE'),('macos-x86_64','INDEX.json')):
            with self.subTest(platform=platform):
                for file in self.root.iterdir():file.unlink()
                self.packages(dependencies=[{'name':'jaraco.classes','version':'3.4.0'}],licence_drop={platform:drop})
                with self.assertRaisesRegex(ValueError,'[Ll]icence'):
                    release.verify_assets(self.root,self.version,self.commit)

    def test_verified_release_publishes_both_macos_executable_identities(self):
        self.packages()
        release.verify_assets(self.root, self.version, self.commit)
        result = json.loads((self.root / release.MACOS_SIGNATURES_FILE).read_text(encoding='utf-8'))
        self.assertEqual(result['schema'], 1)
        self.assertEqual({row['architecture'] for row in result['bundles']}, {'arm64', 'x86_64'})
        for row in result['bundles']:
            self.assertEqual(row['cdhash'], 'b'*40)
            self.assertEqual(row['commit'], self.commit)
            self.assertEqual(sha256((self.root/row['archive']).read_bytes()).hexdigest(), row['archive_sha256'])

    def test_release_rejects_a_mismatched_signed_executable_digest(self):
        self.packages(invalid_mac_identity=True)
        with self.assertRaisesRegex(ValueError, 'signed executable checksum mismatch'):
            release.verify_assets(self.root, self.version, self.commit)

    def test_developer_id_checks_both_architectures_and_refuses_downgrades(self):
        self.packages()
        with self.assertRaisesRegex(ValueError, 'macOS'):
            release.verify_assets(self.root, self.version, self.commit, developer_id=True)
        self.packages(developer_id=True)
        with self.assertRaisesRegex(ValueError, 'macOS'):
            release.verify_assets(self.root, self.version, self.commit)
        release.verify_assets(self.root, self.version, self.commit, developer_id=True)
        result = json.loads((self.root / release.MACOS_SIGNATURES_FILE).read_text(encoding='utf-8'))
        self.assertEqual(result['schema'], 2)
        self.assertEqual({row['architecture'] for row in result['bundles']}, {'arm64', 'x86_64'})
        for row in result['bundles']:
            self.assertEqual(row['signature'], 'developer-id')
            self.assertEqual(row['team_id'], release.DEVELOPER_TEAM_ID)
            self.assertEqual(row['certificate_sha256'], release.CERTIFICATE_SHA256)
            self.assertEqual(row['notarization_status'], 'Accepted')
            self.assertIs(row['stapled'], True)
            self.assertIs(row['gatekeeper'], True)
            self.assertEqual(row['archive_sha256'], sha256((self.root / row['archive']).read_bytes()).hexdigest())

    def test_developer_id_rejects_inconsistent_evidence_even_with_matching_zip_checksums(self):
        for change in (
            {'schema': 1, 'signature': 'ad-hoc'}, {'schema': 2.0}, {'team_id': 'ABCDEFGHIJ'},
            {'certificate_sha256': 'a' * 64}, {'notarization_status': 'Invalid'},
            {'notarization_id': None}, {'notarization_id': '57EBCC34-C917-4BFB-AA23-D1DEA8703E01'},
            {'notarization_id': '00000000-0000-0000-0000-000000000000'},
            {'notarization_id': '57ebcc34-c917-4bfb-aa23-d1dea8703e02'},
            {'stapled': 1}, {'stapled': False}, {'gatekeeper': 'true'}, {'gatekeeper': False},
            {'architecture': 'x86_64'}, {'commit': 'b' * 40}, {'executable_sha256': 'c' * 64},
        ):
            with self.subTest(change=change):
                self.packages(developer_id=True, identity_changes=change)
                with self.assertRaisesRegex(ValueError, 'macOS'):
                    release.verify_assets(self.root, self.version, self.commit, developer_id=True)
        self.packages(developer_id=True, signing='ad-hoc')
        with self.assertRaisesRegex(ValueError, 'macOS'):
            release.verify_assets(self.root, self.version, self.commit, developer_id=True)

    def test_signed_archives_require_one_nonempty_stapled_ticket_and_resource_seal(self):
        self.packages(developer_id=True)
        path = self.root / release.archive_name(self.version, 'macos-arm64')
        with zipfile.ZipFile(path) as archive:
            original = {name: archive.read(name) for name in archive.namelist()}
        for member in ('Library Workbench.app/Contents/CodeResources',
                       'Library Workbench.app/Contents/_CodeSignature/CodeResources'):
            for fault in ('missing', 'empty', 'duplicate', 'symlink'):
                with self.subTest(member=member, fault=fault):
                    with zipfile.ZipFile(path, 'w') as archive:
                        for name, data in original.items():
                            if name != member:
                                archive.writestr(name, data)
                        if fault == 'empty':
                            archive.writestr(member, b'')
                        elif fault == 'duplicate':
                            with warnings.catch_warnings():
                                warnings.filterwarnings('ignore', 'Duplicate name:', UserWarning)
                                archive.writestr(member, original[member])
                                archive.writestr(member, original[member])
                        elif fault == 'symlink':
                            link = zipfile.ZipInfo(member)
                            link.create_system = 3
                            link.external_attr = 0o120777 << 16
                            archive.writestr(link, b'Info.plist')
                    checksum = sha256(path.read_bytes()).hexdigest()
                    path.with_suffix('.sha256').write_text(checksum + '  ' + path.name + '\n', encoding='utf-8')
                    with self.assertRaisesRegex(ValueError, 'CodeResources'):
                        release.verify_assets(self.root, self.version, self.commit, developer_id=True)

    def test_publication_requires_the_requested_mode_and_describes_verified_archives(self):
        (self.root / 'CHANGELOG.md').write_text('## 0.4.0 — 2026-11-01\n\n- Example.\n', encoding='utf-8')
        env = {'GITHUB_REPOSITORY': 'example/workbench', 'GITHUB_SHA': self.commit,
               'GITHUB_REF': 'refs/heads/main', 'REQUESTED_RELEASE_VERSION': self.version}
        with (
            patch.object(prepare_release, 'os', SimpleNamespace(environ=env)),
            patch.object(sys, 'argv', ['prepare_release.py', '--assets', str(self.root)]),
            patch.object(sys, 'path', [str(Path(__file__).parent / 'packaging'), *sys.path]),
            patch.object(prepare_release, 'ROOT', self.root),
            patch.object(prepare_release, 'github_reader', return_value=lambda path: {'tag_name': 'v0.3.0'}),
            patch.object(prepare_release, 'validate_release_target', return_value=False),
            patch.object(prepare_release, 'commit_history', return_value=[]),
        ):
            self.packages()
            for bad in ('true', 'typo'):
                env['WORKBENCH_MACOS_DEVELOPER_ID'] = bad
                with self.assertRaises(ValueError):
                    prepare_release.main()
                self.assertFalse((self.root / 'RELEASE-NOTES.md').exists())
            for setting in (None, 'false', 'true'):
                with self.subTest(setting=setting):
                    if setting is None:
                        env.pop('WORKBENCH_MACOS_DEVELOPER_ID')
                    else:
                        env['WORKBENCH_MACOS_DEVELOPER_ID'] = setting
                    signed = setting == 'true'
                    self.packages(developer_id=signed)
                    prepare_release.main()
                    notes = (self.root / 'RELEASE-NOTES.md').read_text(encoding='utf-8')
                    cask = (self.root / 'library-workbench.rb').read_text(encoding='utf-8')
                    self.assertEqual('Developer ID' in notes, signed)
                    self.assertEqual('ad-hoc' in notes, not signed)
                    self.assertEqual('# Notarized Developer ID' in cask, signed)
                    self.assertEqual('ad-hoc' in cask, not signed)
                    sums = (self.root / 'SHA256SUMS').read_text(encoding='utf-8').splitlines()
                    for name in (release.MACOS_SIGNATURES_FILE, 'library-workbench.rb'):
                        self.assertIn(sha256((self.root / name).read_bytes()).hexdigest() + '  ' + name, sums)

    def test_release_versions_are_validated_without_shell_interpretation(self):
        self.assertEqual(release.release_plan('v0.4.1-rc.1','refs/heads/main'),{'version':'0.4.1-rc.1','tag':'v0.4.1-rc.1'})
        for value in ('0.4.0;touch /tmp/example','$(echo bad)','0.4','01.2.3','0.4.0\ntag=other'):
            with self.assertRaises(ValueError):release.normalized_version(value)
        with self.assertRaisesRegex(ValueError,'default branch'):release.release_plan('0.4.0','refs/heads/unreviewed')

    def test_tag_version_is_canonical_and_cannot_be_overridden(self):
        self.assertEqual(release.release_plan('','refs/tags/v0.4.5'),{'version':'0.4.5','tag':'v0.4.5'})
        self.assertEqual(release.release_plan('','refs/tags/v0.4.6-rc.1')['version'],'0.4.6-rc.1')
        for ref in ('refs/tags/0.4.5','refs/tags/v0.4.5-unreviewed','refs/tags/v0.4.5/extra'):
            with self.assertRaises(ValueError):release.release_plan('',ref)
        with self.assertRaisesRegex(ValueError,'does not match'):release.release_plan('0.4.6','refs/tags/v0.4.5')

    def github_state(self, target=None, merged=True, existing_release=False):
        def read(path):
            if path.startswith('releases/tags/'):
                if existing_release:return {'id':123}
            elif path.startswith('git/ref/tags/'):
                if target is not None:return {'object':target}
            elif path.startswith('git/tags/'):
                return {'object':{'type':'commit','sha':self.commit}}
            elif path.startswith('compare/'):
                return {'status':'ahead' if merged else 'diverged','merge_base_commit':{'sha':self.commit if merged else 'c'*40}}
            raise urllib.error.HTTPError('https://api.github.test/'+path,404,'Not found',{},None)
        return read

    def test_manual_release_can_resume_with_the_same_tag_and_no_release(self):
        ref = 'refs/heads/main'
        plan = release.release_plan(self.version, ref)
        target = {'type': 'commit', 'sha': self.commit}
        self.assertFalse(validate_release_target(plan, ref, self.commit, self.github_state()))
        self.assertTrue(validate_release_target(plan, ref, self.commit, self.github_state(target)))
        with self.assertRaisesRegex(ValueError, 'checked commit'):
            validate_release_target(plan, ref, self.commit, self.github_state({'type': 'commit', 'sha': 'b'*40}))
        with self.assertRaisesRegex(ValueError, 'merged into the default branch'):
            validate_release_target(plan, ref, self.commit, self.github_state(target, merged=False))
        with self.assertRaisesRegex(ValueError, 'release already exists'):
            validate_release_target(plan, ref, self.commit, self.github_state(target, existing_release=True))

    def test_lightweight_and_annotated_tags_must_match_the_checked_main_commit(self):
        ref='refs/tags/v'+self.version;plan=release.release_plan('',ref)
        for target in ({'type':'commit','sha':self.commit},{'type':'tag','sha':'d'*40}):
            validate_release_target(plan,ref,self.commit,self.github_state(target))
        for target,message in ((None,'no longer exists'),({'type':'commit','sha':'b'*40},'checked commit'),({'type':'tree','sha':self.commit},'checked commit')):
            with self.assertRaisesRegex(ValueError,message):
                validate_release_target(plan,ref,self.commit,self.github_state(target))
        with self.assertRaisesRegex(ValueError,'merged into the default branch'):
            validate_release_target(plan,ref,self.commit,self.github_state({'type':'commit','sha':self.commit},merged=False))

    def test_api_failures_and_cyclic_annotated_tags_fail_closed(self):
        ref='refs/tags/v'+self.version;plan=release.release_plan('',ref)
        def denied(path):raise urllib.error.HTTPError('https://api.github.test/'+path,403,'Denied',{},None)
        with self.assertRaises(urllib.error.HTTPError):validate_release_target(plan,ref,self.commit,denied)
        read=self.github_state({'type':'tag','sha':'d'*40})
        def cyclic(path):
            if path.startswith('git/tags/'):return {'object':{'type':'tag','sha':'d'*40}}
            return read(path)
        with self.assertRaisesRegex(ValueError,'tag chain'):validate_release_target(plan,ref,self.commit,cyclic)

    def test_release_notes_include_only_the_requested_changelog_and_installation_limits(self):
        changelog='# Changelog\n\n## 0.4.6 — future\n\nUnreleased feature.\n\n## 0.4.5 — 2026-11-13\n\nColour cloud and insights.\n\n### Details\n\nStaged comments.\n\n## 0.4.0 — old\n\nOld feature.\n'
        notes=release.release_notes('0.4.5',self.commit,changelog)
        for value in ('Colour cloud','Staged comments','### Details','Library Workbench.exe','Apple Silicon','SHA256SUMS','experimental',self.commit):self.assertIn(value,notes)
        for value in ('Unreleased feature','Old feature'):self.assertNotIn(value,notes)
        with self.assertRaisesRegex(ValueError,'dated changelog section'):
            release.release_notes('0.4.7',self.commit,changelog)

    def test_release_notes_require_one_dated_section_without_template_headings(self):
        valid = '## 1.3.2 — 2026-11-27\n\n- Update NumPy.\n'
        for changelog, error in (
            (valid + '\n' + valid, 'exactly one'),
            (valid.replace('2026-11-27', '2026-02-30'), 'valid changelog date'),
            (valid.replace(' — 2026-11-27', ''), 'dated changelog heading'),
            (valid.split('\n', 1)[0] + '\n\n## 1.3.1 — 2026-11-26\n\nOlder notes.', 'must not be empty'),
            (valid + '\n### Downloads\n\nPlaceholder link.', 'release template'),
            (valid + '\n### Full commit log\n\nPlaceholder log.', 'release template'),
        ):
            with self.subTest(error=error, changelog=changelog):
                with self.assertRaisesRegex(ValueError,error):
                    release.release_notes('1.3.2',self.commit,changelog)

    def test_real_source_packager_allows_gitattributes_but_excludes_private_workspaces(self):
        import sys
        with patch.object(sys,'path',[str(Path(__file__).parent/'packaging'),*sys.path]):
            import build_source
        self.packages()
        source=self.root/'checkout';source.mkdir()
        (source/'app.py').write_bytes(self.source)
        (source/'.gitattributes').write_text('static/vendor.js -text\n',encoding='utf-8')
        (source/'CHANGELOG.md').write_text('# Public release notes\n',encoding='utf-8')
        (source/'.data').mkdir();(source/'.data'/'private.db').write_bytes(b'private input')
        fixtures=source/'test_fixtures';fixtures.mkdir()
        for item in ('usb-deck-compatibility.json','recordbox_readiness.rs','unpublished.json'):
            (fixtures/item).write_bytes(item.encode('ascii'))
        docs=Path(__file__).resolve().parent/'docs'
        guides='\n'.join(guide.read_text(encoding='utf-8') for guide in [docs.parent/'README.md',*docs.glob('*.md')])
        documented={image.name for image in (docs/'screenshots').iterdir()
                    if image.suffix in {'.png','.webp'} and image.name in guides}
        screenshots=source/'docs'/'screenshots';screenshots.mkdir(parents=True)
        for name in documented:(screenshots/name).write_bytes(name.encode('utf-8'))
        (screenshots/'unpublished-capture.png').write_bytes(b'private example')
        with patch.object(build_source,'ROOT',source),patch.object(build_source,'VERSION',self.version):build_source.main()
        archive=next((source/'releases').glob('*.tar.gz'))
        with tarfile.open(archive) as packed:
            self.assertIn('library-workbench/.gitattributes',packed.getnames())
            self.assertIn('library-workbench/CHANGELOG.md',packed.getnames())
            self.assertNotIn('library-workbench/.data/private.db',packed.getnames())
            self.assertEqual({Path(name).name for name in packed.getnames()
                              if name.startswith('library-workbench/test_fixtures/')},
                             {'usb-deck-compatibility.json','recordbox_readiness.rs'})
            self.assertEqual({Path(name).name for name in packed.getnames()
                              if name.startswith('library-workbench/docs/screenshots/')},documented)
        for output in (source/'releases').iterdir():
            (self.root/output.name).write_bytes(output.read_bytes())
        self.assertEqual(len(release.verify_assets(self.root,self.version,self.commit)),5)

    def test_download_table_links_exact_versioned_assets_without_preview_suffixes(self):
        names=release.archive_names('0.4.6-rc.1')
        self.assertEqual(names,[
            'Library-Workbench-0.4.6-rc.1-windows-x64.zip',
            'Library-Workbench-0.4.6-rc.1-macos-x86_64.zip',
            'Library-Workbench-0.4.6-rc.1-macos-arm64.zip',
            'Library-Workbench-0.4.6-rc.1-linux-x86_64.tar.gz',
            'Library-Workbench-0.4.6-rc.1-linux-source.tar.gz'])
        changelog = '## 0.4.6-rc.1 — 2026-11-13\n\nPreview notes.\n'
        with patch.dict('os.environ',{'GITHUB_REPOSITORY':'example/workbench'}):
            notes=release.release_notes('0.4.6-rc.1',self.commit,changelog)
        self.assertEqual(notes.count('[Download now]('),5)
        for name in names:self.assertIn('https://github.com/example/workbench/releases/download/v0.4.6-rc.1/'+name,notes)
        self.assertNotIn('-preview.zip',notes)
        self.assertTrue(release.release_is_preview('0.4.6-rc.1'))

    def test_stale_preview_archives_are_not_published_as_current_output(self):
        self.packages()
        windows=self.root/('Library-Workbench-'+self.version+'-windows-x64.zip')
        windows.rename(windows.with_name(windows.stem+'-preview.zip'))
        with self.assertRaisesRegex(ValueError,'exactly the five'):release.verify_assets(self.root,self.version,self.commit)

    def test_full_history_includes_merged_features_and_complete_unicode_messages(self):
        repo=self.root/'history';repo.mkdir()
        def git(*args):
            return subprocess.run(['git',*args],cwd=repo,check=True,capture_output=True,text=True,encoding='utf-8').stdout.strip()
        git('init','--initial-branch=main');git('config','user.name','Release fixture');git('config','user.email','fixture@example.invalid')
        (repo/'base.txt').write_text('base',encoding='utf-8');git('add','base.txt');git('commit','-m','Initial feature')
        first=git('rev-parse','HEAD');git('checkout','-b','feature')
        (repo/'feature.txt').write_text('colour',encoding='utf-8');git('add','feature.txt')
        message='Colour [links] <tag> @mention\n\nFull details: Ελληνικά · Łódź · 日本語 🎧\nSecond body line.'
        git('commit','-m',message);feature=git('rev-parse','HEAD')
        git('checkout','main');(repo/'main.txt').write_text('metadata',encoding='utf-8')
        git('add','main.txt');git('commit','-m','Main metadata');git('merge','--no-ff','feature','-m','Merge colour feature')
        head=git('rev-parse','HEAD');history=release.commit_history(head,repo)
        self.assertEqual(len(history),4);self.assertEqual(history[0]['sha'],first);self.assertEqual(history[-1]['sha'],head)
        self.assertEqual(next(r['message'].rstrip('\n') for r in history if r['sha']==feature),message)
        text=release.full_commit_log('1.0.0',head,history)
        self.assertIn(message,text)
        for record in history:
            for key in ('sha','author','date','message'):self.assertIn(record[key],text)
        changelog = '## 1.0.0 — 2026-11-13\n\nStable release notes.\n'
        with patch.dict('os.environ',{'GITHUB_REPOSITORY':'example/workbench'}):
            notes=release.release_notes('1.0.0',head,changelog,history,'v0.4.5')
        for record in history:self.assertIn('/commit/'+record['sha'],notes)
        self.assertIn('Full commit log',notes);self.assertIn('Show all 4 commits',notes)
        self.assertIn('/compare/v0.4.5...v1.0.0',notes)
        self.assertIn('/releases/download/v1.0.0/COMMIT-LOG.txt',notes)
        self.assertIn('/releases/download/v1.0.0/SHA256SUMS',notes)
        self.assertIn('&#64;mention',notes);self.assertIn('&lt;tag&gt;',notes);self.assertIn(r'\[links\]',notes)

    def test_large_inline_history_keeps_newest_commits_and_full_attachment(self):
        version = '1.0.0'
        changelog = '## 1.0.0 — 2026-11-29\n\nRelease highlights.\n'
        history = [
            {'sha': f'{index:040x}', 'author': 'Fixture author', 'date': '2026-11-29',
             'message': f'Commit {index} ' + '🎧' * 10_000 + '\nFull message body.\n'}
            for index in range(1, 5)
        ]
        notes = release.release_notes(version, self.commit, changelog, history, 'v0.9.0')
        self.assertLessEqual(len(notes.encode('utf-8')), release.RELEASE_BODY_MAX_BYTES)
        self.assertIn('Show the latest 2 of 4 commits', notes)
        self.assertIn('Release highlights.', notes)
        self.assertIn('SHA256SUMS', notes)
        self.assertIn('COMMIT-LOG.txt', notes)
        self.assertIn('/compare/v0.9.0...v1.0.0', notes)
        self.assertNotIn('/commit/' + history[0]['sha'], notes)
        self.assertLess(notes.index('/commit/' + history[2]['sha']), notes.index('/commit/' + history[3]['sha']))
        attachment = release.full_commit_log(version, self.commit, history)
        for record in history:
            self.assertIn(record['sha'], attachment)
            self.assertIn(record['message'], attachment)

    def test_oversized_authored_notes_fail_before_publication(self):
        changelog = '## 1.0.0 — 2026-11-29\n\n' + '🎧' * 31_000
        with self.assertRaisesRegex(ValueError, 'shorten the changelog section'):
            release.release_notes('1.0.0', self.commit, changelog)

    def test_partial_history_and_unchecked_refs_cannot_be_published_as_full(self):
        with patch.object(release.subprocess,'run',return_value=SimpleNamespace(stdout='true\n')):
            with self.assertRaisesRegex(ValueError,'complete checkout'):release.commit_history(self.commit,self.root)
        for ref in ('--all','main','a'*40+'\nextra'):
            with self.assertRaisesRegex(ValueError,'checked release commit'):release.commit_history(ref,self.root)

    def test_five_validated_archives_must_share_release_source(self):
        self.packages()
        self.assertEqual(len(release.verify_assets(self.root,self.version,self.commit)),5)
        self.assertEqual(len((self.root/'SHA256SUMS').read_text().splitlines()),5)

    def test_existing_checksum_does_not_excuse_a_different_build_commit(self):
        self.packages(wrong_commit=True)
        with self.assertRaisesRegex(ValueError,'commit'):release.verify_assets(self.root,self.version,self.commit)

    def test_linux_bundle_without_successful_native_evidence_cannot_be_released(self):
        for field,value,message in (('linux_runtime_test','pending','runtime validation'),
                                    ('platform','linux-aarch64','platform'),
                                    ('commit','b'*40,'commit'),
                                    ('application_sources',{'app.py':'0'*64},'source mismatch')):
            with self.subTest(field=field):
                self.packages()
                file=self.root/release.archive_name(self.version,'linux-x86_64')
                with tarfile.open(file) as archive:
                    members=[(m,archive.extractfile(m).read() if m.isfile() else None) for m in archive.getmembers()]
                with tarfile.open(file,'w:gz') as archive:
                    for member,content in members:
                        if member.name.endswith('/BUILD-MANIFEST.json'):
                            manifest=json.loads(content);manifest[field]=value;content=json.dumps(manifest).encode();member.size=len(content)
                        archive.addfile(member,BytesIO(content) if content is not None else None)
                file.with_suffix('.gz.sha256').write_text(sha256(file.read_bytes()).hexdigest()+'  '+file.name+'\n',encoding='utf-8')
                with self.assertRaisesRegex(ValueError,message):release.verify_assets(self.root,self.version,self.commit)

    def test_private_source_inputs_and_extra_archives_are_rejected(self):
        self.packages(private_source=True)
        with self.assertRaisesRegex(ValueError,'Unexpected source'):release.verify_assets(self.root,self.version,self.commit)
        extra=self.root/'Library-Workbench-9.9.9-surprise.zip';extra.write_bytes(b'not validated')
        with self.assertRaisesRegex(ValueError,'exactly the five'):release.verify_assets(self.root,self.version,self.commit)

    def test_native_download_rejects_audio_and_library_databases_even_with_valid_checksums(self):
        for unwanted in ('Music/Track.MP3','Music/Track.wav','Music/Track.FLAC','Data/master.db',
                         'Data/datafile.edb','Data/ExtData.edb','_Serato_/database V2'):
            with self.subTest(unwanted=unwanted):
                self.packages()
                file=self.root/release.archive_name(self.version,'windows-x64')
                with zipfile.ZipFile(file,'a') as archive:archive.writestr('Library Workbench/'+unwanted,b'synthetic forbidden payload')
                file.with_suffix('.sha256').write_text(sha256(file.read_bytes()).hexdigest()+'  '+file.name+'\n',encoding='utf-8')
                with self.assertRaisesRegex(ValueError,'Music or library data'):
                    release.verify_assets(self.root,self.version,self.commit)

    def test_corrupt_or_replaced_download_is_rejected(self):
        self.packages()
        next(self.root.glob('*.zip')).write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError,'checksum'):release.verify_assets(self.root,self.version,self.commit)


class UnitSuiteRunnerTests(unittest.TestCase):
    """The CI runner behaves like `python -m unittest` but prints every stack when a test hangs."""
    def setUp(self):
        directory=tempfile.TemporaryDirectory();self.addCleanup(directory.cleanup);self.root=Path(directory.name)

    def write(self,name,body):(self.root/name).write_text('import threading\nimport time\nimport unittest\n'+body,encoding='utf-8')

    def run_suite(self,*args,timeout='',module=False):
        env={**os.environ,'LIBRARY_WORKBENCH_TEST_TIMEOUT':str(timeout)}
        command=[sys.executable,'-m','unittest'] if module else [sys.executable,str(RUNNER)]
        return subprocess.run([*command,*args],cwd=self.root,env=env,capture_output=True,text=True,encoding='utf-8',timeout=90)

    def test_a_hanging_test_dumps_every_thread_and_fails_instead_of_waiting(self):
        self.write('test_hang.py','def waits_in_helper(event):event.wait()\n'
                   'class Hang(unittest.TestCase):\n'
                   '    def test_waits_forever(self):\n'
                   '        event=threading.Event();threading.Thread(target=waits_in_helper,args=(event,),daemon=True).start()\n'
                   '        event.wait()\n')
        started=time.monotonic();result=self.run_suite('-v',timeout=1)
        self.assertLess(time.monotonic()-started,60)
        self.assertEqual(result.returncode,1,result.stderr)
        self.assertIn('test_waits_forever (test_hang.Hang',result.stderr)
        self.assertIn('Timeout (0:00:01)!',result.stderr)
        # Both the test's thread and the helper it waits for are shown, so a deadlock can be read.
        self.assertGreaterEqual(result.stderr.count('Thread 0x'),2,result.stderr)
        self.assertIn('in test_waits_forever',result.stderr);self.assertIn('in waits_in_helper',result.stderr)

    def test_a_thread_that_keeps_the_process_from_exiting_is_dumped(self):
        # A non-daemon thread blocks the interpreter's exit after the report says OK.
        self.write('test_leak.py','def left_running(event):event.wait()\n'
                   'class Leak(unittest.TestCase):\n'
                   '    def test_leaves_a_thread(self):\n'
                   '        threading.Thread(target=left_running,args=(threading.Event(),)).start()\n')
        started=time.monotonic();result=self.run_suite('-v',timeout=2)
        self.assertLess(time.monotonic()-started,60)
        self.assertIn('Ran 1 test',result.stderr);self.assertIn('OK',result.stderr)
        self.assertEqual(result.returncode,1,result.stderr)
        self.assertIn('Timeout (0:00:02)!',result.stderr);self.assertIn('in left_running',result.stderr)

    def test_a_run_that_ends_normally_exits_at_once(self):
        self.write('test_quick.py','class Quick(unittest.TestCase):\n    def test_passes(self):pass\n')
        started=time.monotonic();result=self.run_suite('-v',timeout=30)
        self.assertLess(time.monotonic()-started,20)
        self.assertEqual(result.returncode,0,result.stderr);self.assertNotIn('Timeout',result.stderr)

    def test_the_limit_applies_to_each_test_not_to_the_whole_run(self):
        self.write('test_slow.py','class Slow(unittest.TestCase):\n'+''.join(f'    def test_{n}(self):time.sleep(0.5)\n' for n in range(5)))
        result=self.run_suite('-v',timeout=2)
        self.assertEqual(result.returncode,0,result.stderr);self.assertIn('Ran 5 tests',result.stderr)

    def test_output_and_exit_status_match_python_m_unittest(self):
        self.write('test_cases.py','class Cases(unittest.TestCase):\n'
                   '    def test_passes(self):pass\n'
                   '    def test_fails(self):self.fail("expected")\n')
        for args in (('-v',),('discover','-v'),('test_cases.Cases.test_passes',),('test_cases.Cases.test_fails',),('-k','nothing')):
            with self.subTest(args=args):
                runner,reference=self.run_suite(*args),self.run_suite(*args,module=True)
                self.assertEqual(runner.returncode,reference.returncode,runner.stderr)
                strip=lambda text:re.sub(r'Ran (\d+) tests? in [0-9.]+s','Ran \\1 tests',text)
                self.assertEqual(strip(runner.stderr),strip(reference.stderr))
        self.assertEqual(self.run_suite('-k','nothing').returncode,5)
        self.assertEqual(self.run_suite('-v').returncode,1)

    def test_the_limit_can_be_changed_or_turned_off_but_not_set_to_nonsense(self):
        spec=importlib.util.spec_from_file_location('workbench_run_unit_suite',RUNNER)
        runner=importlib.util.module_from_spec(spec);spec.loader.exec_module(runner)
        self.assertEqual(runner.watchdog_seconds({}),120)
        self.assertEqual(runner.watchdog_seconds({runner.TIMEOUT_VARIABLE:' 30 '}),30)
        self.assertEqual(runner.watchdog_seconds({runner.TIMEOUT_VARIABLE:'0'}),0)
        for value in ('soon','-1','nan','inf'):
            with self.subTest(value=value),self.assertRaises(SystemExit):runner.watchdog_seconds({runner.TIMEOUT_VARIABLE:value})

    def test_every_ci_unit_suite_step_uses_the_watchdog_and_a_step_time_limit(self):
        path=Path(__file__).parent/'.github/workflows/check-and-package.yml'
        if not path.exists():self.skipTest('the source archive does not include the GitHub workflows')
        workflow=path.read_text(encoding='utf-8')
        self.assertEqual(workflow.count('unittest discover'),0)
        steps=[step for step in re.split(r'\n      - ',workflow) if 'packaging/run_unit_suite.py' in step]
        self.assertEqual(len(steps),3)
        for step in steps:self.assertRegex(step,r'\n        timeout-minutes: \d+\n')


if __name__=='__main__':unittest.main()

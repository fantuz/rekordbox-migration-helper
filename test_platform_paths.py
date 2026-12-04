from pathlib import Path
import json
import re
import tempfile
import unittest
from unittest.mock import patch
from xml.etree.ElementTree import Element,SubElement,tostring

import os
import stat

from platform_paths import default_data_directory,discover_sources,configure_packaged_certificates,keep_private


class PlatformPathTests(unittest.TestCase):
    @unittest.skipUnless(os.name=='posix','POSIX permission bits')
    def test_an_existing_data_folder_becomes_private_and_its_contents_are_left_alone(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder=Path(temporary)/'workspace';folder.mkdir();os.chmod(folder,0o755)
            inside=folder/'workbench-sidecar.sqlite3';inside.write_bytes(b'x');os.chmod(inside,0o644)
            mode=lambda path:stat.S_IMODE(path.stat().st_mode)
            self.assertEqual(keep_private(folder),'tightened');self.assertEqual(mode(folder),0o700)
            self.assertEqual(keep_private(folder),'private');self.assertEqual(mode(inside),0o644)
            # An owner who removed their own write access keeps that choice.
            os.chmod(folder,0o550);self.assertEqual(keep_private(folder),'tightened');self.assertEqual(mode(folder),0o500)
            os.chmod(folder,0o700)
            self.assertEqual(keep_private(folder/'missing'),'open')
        # Windows keeps its own access rules; nothing is attempted there.
        with patch('platform_paths.os.name','nt'):self.assertEqual(keep_private(folder),'unchanged')

    def test_runtime_requirements_are_pinned_exactly(self):
        lines=[line.strip() for line in (Path(__file__).parent/'requirements.txt').read_text(encoding='utf-8').splitlines()]
        loose=[line for line in lines if line and not line.startswith('#') and not re.fullmatch(r'[A-Za-z0-9_.-]+==[0-9][A-Za-z0-9.]*',line)]
        self.assertEqual(loose,[])

    def test_platform_workspaces_are_separate_from_packaged_apps(self):
        home=Path('/users/example')
        self.assertEqual(default_data_directory(Path('/app'),'darwin',{},home),home/'Library/Application Support/LibraryWorkbench')
        self.assertEqual(default_data_directory(Path('/app'),'win32',{'LOCALAPPDATA':'/local'},home),Path('/local/LibraryWorkbench'))
        self.assertEqual(default_data_directory(Path('/app'),'linux',{},home),Path('/app/.data'))

    def test_windows_settings_discover_a_relocated_database_without_modification(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);appdata=root/'Roaming'
            folder=appdata/'Pioneer/rekordbox6';folder.mkdir(parents=True)
            library=root/'custom cloud library';library.mkdir();(library/'master.db').write_bytes(b'fixture')
            tree=Element('PROPERTIES');SubElement(tree,'VALUE',name='masterDbDirectory',val=str(library.resolve()))
            settings=folder/'rekordbox3.settings';settings.write_bytes(tostring(tree));before=settings.read_bytes()
            result=discover_sources('win32',{'APPDATA':str(appdata)},root)
            self.assertEqual(result['found'][0]['path'],str(library.resolve()))
            self.assertIn('saved',result['found'][0]['origin'])
            self.assertEqual(settings.read_bytes(),before)

    def test_mac_default_and_alternative_roots_are_detected(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary)
            for path in ('Library/Pioneer/rekordbox','Library/Application Support/Pioneer/rekordbox6'):
                folder=root/path;folder.mkdir(parents=True);(folder/'master.db').write_bytes(b'fixture')
            result=discover_sources('darwin',{},root)
            self.assertEqual(len(result['found']),2)

    def test_linux_keeps_manual_path_selection_without_assuming_live_installation(self):
        result=discover_sources('linux',{},Path('/home/example'))
        self.assertEqual(result['found'],[])
        self.assertEqual(result['standard_locations'],[])
        self.assertIn('enter the path',result['help'])

    def test_agent_pointer_precedes_old_default_and_keeps_unrelated_options_private(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);appdata=root/'Roaming';base=appdata/'Pioneer'
            old=base/'rekordbox';old.mkdir(parents=True);(old/'master.db').write_bytes(b'old database')
            current=root/'Cloud library';current.mkdir();(current/'master.db').write_bytes(b'current database')
            analysis=root/'Analysis assets';analysis.mkdir()
            options=base/'rekordboxAgent/storage/options.json';options.parent.mkdir(parents=True)
            options.write_text(json.dumps({'options':[['db-path',str(current/'master.db')],['analysis-data-root-path',str(analysis)],['dp','private-device-value']]}))
            before=options.read_bytes();result=discover_sources('win32',{'APPDATA':str(appdata)},root)
            self.assertEqual(result['found'][0]['path'],str(current.resolve()));self.assertEqual(len(result['found']),2)
            self.assertEqual(str(Path(result['analysis_locations'][0]['path']).resolve()),str(analysis.resolve()))
            self.assertNotIn('private-device-value',json.dumps(result));self.assertEqual(options.read_bytes(),before)

    def test_mac_agent_dictionary_and_nested_master_location(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);external=root/'External/PIONEER/Master';external.mkdir(parents=True)
            (external/'master.db').write_bytes(b'discovery does not open SQL')
            options=root/'Library/Application Support/Pioneer/rekordboxAgent/storage/options.json';options.parent.mkdir(parents=True)
            options.write_text(json.dumps({'options':{'db-path':str(external.parent.parent)}}))
            self.assertEqual(discover_sources('darwin',{},root)['found'][0]['path'],str(external.resolve()))

    def test_malformed_and_relative_agent_paths_do_not_break_other_candidates(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);base=root/'Pioneer';library=base/'rekordbox';library.mkdir(parents=True)
            (library/'master.db').write_bytes(b'fixture');options=base/'rekordboxAgent/storage/options.json';options.parent.mkdir(parents=True)
            for content in ('not JSON',json.dumps({'options':[['db-path','relative/master.db']]})):
                options.write_text(content)
                result=discover_sources('win32',{'APPDATA':str(root)},root)
                self.assertEqual(result['found'][0]['path'],str(library.resolve()))

    def test_linux_binary_data_uses_xdg_without_moving_source_workspace(self):
        with tempfile.TemporaryDirectory() as temporary:
            user=Path(temporary).resolve();data=user/'custom data'
            self.assertEqual(default_data_directory('/application','linux',{},user,True),user/'.local/share/LibraryWorkbench')
            self.assertEqual(default_data_directory('/application','linux',{'XDG_DATA_HOME':str(data)},user,True),data/'LibraryWorkbench')
            self.assertEqual(default_data_directory('/application','linux',{'XDG_DATA_HOME':'relative'},user,True),user/'.local/share/LibraryWorkbench')
            self.assertEqual(default_data_directory('/application','linux',{},user,False),Path('/application/.data'))

    def test_bundled_runtime_uses_os_certificates_and_honours_explicit_trust_settings(self):
        with tempfile.TemporaryDirectory() as temporary:
            path=Path(temporary)/'ca.pem';path.write_text('synthetic CA path only; never used for TLS')
            env={};configure_packaged_certificates('linux',env,True,[path])
            self.assertEqual(env,{'SSL_CERT_FILE':str(path)})
            for key in ('SSL_CERT_FILE','SSL_CERT_DIR'):
                env={key:'user-managed'};configure_packaged_certificates('darwin',env,True,[path])
                self.assertEqual(env,{key:'user-managed'})
            for platform,packaged in (('linux',False),('win32',True)):
                env={};configure_packaged_certificates(platform,env,packaged,[path]);self.assertEqual(env,{})



if __name__=='__main__':unittest.main()

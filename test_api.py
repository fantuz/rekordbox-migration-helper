from test_support import workspace_client
import json
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch

import app as application


class ExportProtectionTests(unittest.TestCase):
    def setUp(self):
        temporary=tempfile.TemporaryDirectory();self.addCleanup(temporary.cleanup)
        self.root=Path(temporary.name)
        metadata={"name":"Unicode 日本 library","version":"6.7.7"}
        self.session={"id":"a"*32,"name":metadata['name'],"metadata":metadata,"catalog":SimpleNamespace(metadata=metadata,counts={}),
                      "decisions":{},"relocations":{},"events":[],"policy":"newest","backup_acknowledged":None}
        for name,value in (("DATA",self.root),("sessions",{self.session['id']:self.session}),("active",self.session['id'])):
            patcher=patch.object(application,name,value);patcher.start();self.addCleanup(patcher.stop)
        self.client=workspace_client(application)
        self.headers={'X-Workbench-Token':application.TOKEN}

    def test_unexpected_error_returns_a_reference_without_internal_detail(self):
        failure=RuntimeError('unreadable /home/private-name/Music/library.db')
        with patch.object(application,'discover_locations',side_effect=failure),self.assertLogs(application.app.logger,'ERROR') as logged:
            response=self.client.get('/api/discovery?private-query=1')
        self.assertEqual(response.status_code,500)
        reference=response.json['reference']
        self.assertRegex(reference,'^[0-9a-f]{8}$');self.assertIn(reference,response.json['error'])
        self.assertNotIn('private-name',response.get_data(as_text=True))
        self.assertNotIn('overloaded',response.json['error'])
        self.assertIn(reference,logged.output[0]);self.assertIn('GET /api/discovery',logged.output[0])
        self.assertNotIn('private-query',logged.records[0].getMessage())
        # Planned failures keep their own status and wording.
        self.assertEqual(self.client.get('/api/missing-route').status_code,404)
        with patch.object(application,'discover_locations',side_effect=ValueError('Choose a folder')):
            planned=self.client.get('/api/discovery')
        self.assertEqual((planned.status_code,planned.json['error']),(400,'Choose a folder'))

    def test_every_response_forbids_framing_and_type_sniffing(self):
        expected={'Content-Security-Policy':application.CONTENT_SECURITY_POLICY,'X-Frame-Options':'DENY',
                  'X-Content-Type-Options':'nosniff','Referrer-Policy':'no-referrer'}
        requests=[('get','/'),('get','/static/app.js'),('get','/static/style.css'),('get','/api/i18n.js'),('get','/api/status'),
                  ('get','/api/missing-route'),('post','/api/export')]
        for method,path in requests:
            response=getattr(self.client,method)(path)
            self.assertEqual({name:response.headers.get(name) for name in expected},expected,(path,response.status_code))
            response.close()
        # Sniffing is forbidden, so scripts and styles must carry their own types on every host.
        for path,kind in (('/static/app.js','text/javascript'),('/static/style.css','text/css'),('/static/locales.json','application/json')):
            response=self.client.get(path);self.assertEqual(response.mimetype,kind,path);response.close()
        with patch.object(application,'discover_locations',side_effect=RuntimeError('x')),self.assertLogs(application.app.logger,'ERROR'):
            failed=self.client.get('/api/discovery')
        self.assertEqual((failed.status_code,failed.headers['X-Frame-Options']),(500,'DENY'))

    def test_pages_run_only_the_apps_own_scripts(self):
        response=self.client.get('/');policy=response.headers['Content-Security-Policy'];response.close()
        directives={part.split()[0]:part.split()[1:] for part in policy.split(';') if part.strip()}
        # No inline script or handler, no plugin, no other origin; a frame elsewhere is still refused.
        self.assertEqual(directives['script-src'],["'self'"]);self.assertEqual(directives['object-src'],["'none'"])
        self.assertEqual(directives['default-src'],["'self'"]);self.assertEqual(directives['base-uri'],["'none'"])
        self.assertEqual(directives['frame-ancestors'],["'none'"])
        # Audition plays blob: audio and the page draws data: and blob: images.
        self.assertIn('blob:',directives['media-src']);self.assertIn('blob:',directives['img-src']);self.assertIn('data:',directives['img-src'])
        # The served pages keep every script in a file, so the policy breaks nothing.
        for page in ('index.html','explorer.html'):
            text=(Path(application.ROOT)/'static'/page).read_text(encoding='utf-8')
            self.assertNotRegex(text,r'<script(?![^>]*\bsrc=)[^>]*>',page)
            self.assertNotRegex(text,r'\son[a-z]+\s*=',page);self.assertNotIn('javascript:',text,page)

    def test_only_a_token_protected_post_refreshes_cloud_locations(self):
        # Any web page can make the browser send a GET to the local app, so a GET must not change state.
        found={'found':[],'cloud_locations':{'locations':[]}}
        with patch('cloud_locations.clear_cache') as clear,patch.object(application,'discover_locations',return_value=found):
            for path in ('/api/discovery','/api/discovery?fresh=true'):
                response=self.client.get(path)
                self.assertEqual((response.status_code,response.json),(200,found),path)
            clear.assert_not_called()
            refused=self.client.post('/api/discovery/refresh')
            self.assertEqual(refused.status_code,403)
            clear.assert_not_called()
            refreshed=self.client.post('/api/discovery/refresh',headers=self.headers)
            self.assertEqual((refreshed.status_code,refreshed.json),(200,found))
            clear.assert_called_once_with()
            # The refresh is not a page: a GET to it is not served.
            self.assertEqual(self.client.get('/api/discovery/refresh').status_code,405)

    def test_native_export_from_a_backup_without_its_manifest_is_refused_at_once(self):
        from file_workflow import NO_CONTENTS
        self.session['backup_acknowledged']='2026-01-01T00:00:00+00:00'
        self.session['metadata'].update(version='7.0.1',backup_parts={'contents_xml':False,'analysis_files':0,'fingerprinted_tracks':0,'tracks':3})
        with patch.object(application,'launch',side_effect=AssertionError('an export job started')),\
             patch.object(application,'check_inputs',side_effect=AssertionError('inputs were read')):
            for kind in ('pair','zip'):
                response=self.client.post('/api/export',json={'format':kind},headers=self.headers)
                self.assertEqual((response.status_code,response.json['error']),(400,NO_CONTENTS))
        self.assertFalse((self.root/'exports').exists())

    def test_transform_export_requires_backup_acknowledgement(self):
        response=self.client.post('/api/export',json={'format':'pair'},headers=self.headers)
        self.assertEqual(response.status_code,400)
        self.assertIn('untouched',response.json['error'])
        self.assertFalse((self.root/'exports').exists())

    def test_backup_acknowledgement_persists_per_workspace_with_unicode(self):
        response=self.client.post('/api/backup/acknowledge',json={'confirmed':True},headers=self.headers)
        self.assertEqual(response.status_code,200)
        state=json.loads((self.root/self.session['id']/'state.json').read_text(encoding='utf-8'))
        self.assertTrue(state['backup_acknowledged'])
        self.assertEqual(state['name'],'Unicode 日本 library')
        response=self.client.post('/api/backup/acknowledge',json={'confirmed':False},headers=self.headers)
        self.assertIsNone(response.json['session']['backup_acknowledged'])

    def test_older_version_is_not_silently_allowed_to_create_native_backups(self):
        self.session['backup_acknowledged']='test acknowledgement'
        response=self.client.post('/api/export',json={'format':'zip'},headers=self.headers)
        self.assertEqual(response.status_code,400)
        self.assertIn('v7 inputs only',response.json['error'])

    def test_backup_acknowledgement_requires_local_action_token(self):
        response=self.client.post('/api/backup/acknowledge',json={'confirmed':True})
        self.assertEqual(response.status_code,403)
        self.assertIsNone(self.session['backup_acknowledged'])


if __name__=='__main__':unittest.main()

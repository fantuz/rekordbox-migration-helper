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

import copy
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import time
import unittest
from hashlib import sha256
from unittest.mock import patch

import prolink_integrity as integrity


def example(*, kind='both', checked=True, classic=True, severity='warning'):
    return {
        'schema_version': 1,
        'format': kind,
        'classic_inspected': classic,
        'one_library_detected': kind in ('both', 'one_library'),
        'analysis_validation_requested': checked,
        'analysis_validation_budget_exhausted': False,
        'tracks': 2 if classic else 0,
        'playlists': 1 if classic else 0,
        'counts': {**dict.fromkeys(integrity.SEVERITIES.values(), 0),
                   integrity.SEVERITIES[severity]: 1, 'omitted_findings': 0},
        'findings': [{
            'severity': severity, 'code': 'test_finding', 'message': 'Fixture only',
            **({'relative_path': 'Contents/café 日本.mp3', 'track_id': 42} if classic else {}),
        }],
    }


class ReportContractTests(unittest.TestCase):
    def decode(self, report, status=0, checked=True):
        return integrity.decode_report(json.dumps(report).encode('utf-8'), status, checked)

    def test_valid_both_and_one_library_without_inspecting_it(self):
        report = self.decode(example())
        self.assertEqual(report, example())
        self.assertTrue(report['one_library_detected'])
        self.assertEqual(report['findings'][0]['relative_path'], 'Contents/café 日本.mp3')
        only = self.decode(example(kind='one_library', classic=False, severity='error'), 1)
        self.assertFalse(only['classic_inspected'])
        self.assertTrue(only['one_library_detected'])

    def test_optional_one_library_inspection_keeps_counts_and_classic_exit_rule(self):
        for kind, inspected in (('classic', False), ('both', False), ('both', True), ('one_library', True)):
            classic = kind != 'one_library'
            report = example(kind=kind, classic=classic, severity='warning' if classic else 'error')
            report.update(one_library_inspected=inspected, one_library_tracks=7 if inspected else 0,
                          one_library_playlists=3 if inspected else 0)
            with self.subTest(kind=kind, inspected=inspected):
                self.assertEqual(self.decode(report, 0 if classic else 1), report)
                with self.assertRaises(ValueError):
                    self.decode(report, 1 if classic else 0)

    def test_reject_partial_or_inconsistent_one_library_counts(self):
        fields = dict(one_library_inspected=True, one_library_tracks=0, one_library_playlists=0)
        self.assertEqual(self.decode({**example(), **fields})['one_library_tracks'], 0)
        for missing in fields:
            with self.subTest(missing=missing), self.assertRaises(ValueError):
                self.decode({**example(), **{key: value for key, value in fields.items() if key != missing}})
        for invalid in ({'one_library_inspected': 1}, {'one_library_tracks': -1}, {'one_library_tracks': True},
                        {'one_library_playlists': 2**53}, {'one_library_tracks': 1.5},
                        {'one_library_inspected': False, 'one_library_playlists': 1},
                        {'format': 'classic', 'one_library_detected': False}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.decode({**example(), **fields, **invalid})
        for code in ('one_library_unreadable', 'one_library_not_accessible'):
            failed = {**example(), **fields}
            failed['findings'][0]['code'] = code
            with self.subTest(code=code), self.assertRaises(ValueError):
                self.decode(failed)

    def test_rejected_one_library_path_is_omitted_without_losing_the_warning(self):
        report = example()
        report.update(one_library_inspected=True, one_library_tracks=2, one_library_playlists=1)
        report['findings'][0]['code'] = 'one_library_track_missing'
        report['findings'].append(dict(severity='warning', code='one_library_unsafe_path', message='Rejected'))
        report['counts']['warnings'] += 1
        self.assertEqual(self.decode(report), report)
        legacy = copy.deepcopy(report)
        for path in ('../outside.mp3', '/abs', 'C:/abs', 'a\\b', 'Contents/CON.mp3'):
            with self.subTest(path=path):
                legacy['findings'][1]['relative_path'] = path
                self.assertEqual(self.decode(legacy), report)
        legacy['findings'][1]['code'] = 'one_library_track_missing'
        legacy['findings'][1]['relative_path'] = '../outside.mp3'
        with self.assertRaises(ValueError):
            self.decode(legacy)

    def test_reject_incompatible_status_and_schema(self):
        report = example()
        for change in ({'schema_version': True}, {'schema_version': 2}, {'format': 'bogus'},
                       {'one_library_detected': False}, {'classic_inspected': False},
                       {'counts': dict(errors=0, warnings=0, information=0, omitted_findings=1)},
                       {'analysis_validation_requested': False}, {'tracks': -1}):
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, 'supported integrity report'):
                self.decode({**report, **change})
        for status in (1, 2, -9):
            with self.subTest(status=status), self.assertRaisesRegex(ValueError, 'supported integrity report'):
                self.decode(report, status)

    def test_reject_malformed_duplicate_and_unsafe_paths(self):
        for raw in (b'not json', b'{"version":1,"version":1}', b'{"version":NaN}',
                    b'\xff', b'[' * 1100 + b']' * 1100):
            with self.subTest(raw=raw[:50]), self.assertRaisesRegex(ValueError, 'supported integrity report'):
                integrity.decode_report(raw, 0, True)
        for path in ('/abs', 'C:/abs', '../outside', 'a//b', 'a\\b'):
            changed = copy.deepcopy(example())
            changed['findings'][0]['relative_path'] = path
            with self.subTest(path=path), self.assertRaisesRegex(ValueError, 'supported integrity report'):
                self.decode(changed)


class RouteTests(unittest.TestCase):
    def setUp(self):
        import app
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        self.export = self.path / 'synthetic café USB'
        self.export.mkdir()
        self.catalog = self.export / 'sentinel.txt'
        self.catalog.write_bytes(b'original bytes')
        self.client = app.app.test_client()
        self.token = {'X-Workbench-Token': app.TOKEN}
        self.post_data = {'root': str(self.export), 'check_analysis': True}
        config = patch.dict(os.environ, {integrity.HELPER_SETTING: '', integrity.DIGEST_SETTING: ''})
        config.start()
        self.addCleanup(config.stop)

    def post(self, **kw):
        return self.client.post('/api/prolink-integrity', **dict(headers=self.token, json=self.post_data, **kw))

    def test_loopback_token_config_and_body_only(self):
        status = self.client.get('/api/prolink-integrity')
        self.assertFalse(status.json['configured'])
        self.assertEqual(status.headers['Cache-Control'], 'no-store')
        self.assertEqual(self.post().status_code, 400)
        self.assertEqual(self.client.post('/api/prolink-integrity', json=self.post_data).status_code, 403)
        with patch('prolink_integrity._helper_config', return_value=('local helper', 'digest')):
            self.assertTrue(self.client.get('/api/prolink-integrity').json['configured'])
            self.assertEqual(self.client.get('/api/prolink-integrity',
                                            environ_overrides={'REMOTE_ADDR': '1.2.3.4'}).status_code, 403)
            self.assertEqual(self.client.post('/api/prolink-integrity', json=self.post_data,
                                              headers={**self.token, 'Origin': 'https://example.invalid'}).status_code, 403)
            for bad in ({'helper': 'other.exe'}, {'check_analysis': 'true'}, {'root': '//server/media'}):
                response = self.client.post('/api/prolink-integrity', headers=self.token,
                                            json={**self.post_data, **bad})
                self.assertEqual(response.status_code, 400)

    @unittest.skipIf(os.name == 'nt', 'Fake helper uses an executable POSIX Python script')
    def test_background_job_and_repeat_are_read_only(self):
        report = example(kind='one_library', classic=False, severity='error')
        exe = self.path / 'prolink-offline'
        exe.write_text(f'#!{sys.executable}\nimport sys\n'
                       f'assert sys.argv[1:] == {["doctor", "--json", "--check-analysis", "--", str(self.export)]!r}\n'
                       f'print({json.dumps(report, ensure_ascii=False)!r})\nsys.exit(1)\n', encoding='utf-8')
        exe.chmod(0o700)
        checksum = sha256(exe.read_bytes()).hexdigest()
        with patch('prolink_integrity._helper_config', return_value=(str(exe), checksum)):
            for _ in range(2):
                started = self.post()
                self.assertEqual(started.status_code, 202, started.json)
                url = '/api/tasks/' + started.json['job']
                remote = self.client.get(url, environ_overrides={'REMOTE_ADDR': '1.2.3.4'})
                self.assertEqual(remote.status_code, 403)
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline:
                    response = self.client.get(url)
                    if response.json['status'] != 'running':
                        break
                    time.sleep(0.02)
                self.assertEqual(response.json['status'], 'complete', response.json)
                result = dict(response.json['result'])
                self.assertEqual(result.pop('deck_compatibility')['one_library']['status'], 'present_unchecked')
                evidence = result.pop('file_evidence')
                self.assertEqual(evidence['classic_audio']['status'], 'not_checked')
                self.assertEqual(evidence['cue_sidecars']['status'], 'no_sidecars_found')
                self.assertEqual(result, report)
        self.assertEqual(self.catalog.read_bytes(), b'original bytes')

    @unittest.skipIf(os.name == 'nt', 'Fake helper uses an executable POSIX Python script')
    def test_checksum_before_spawn_and_bounded_child(self):
        exe = self.path / 'prolink'
        exe.write_text(f'#!{sys.executable}\nimport time\nprint("x" * 20000, flush=True)\ntime.sleep(2)\n')
        exe.chmod(0o700)
        with patch.object(integrity.subprocess, 'Popen') as spawn, self.assertRaisesRegex(ValueError, 'expected SHA-256'):
            integrity.check_export(self.export, False, (str(exe), '0' * 64), lambda *_: None)
        spawn.assert_not_called()
        config = str(exe), sha256(exe.read_bytes()).hexdigest()
        with patch.object(integrity, 'MAX_REPORT_BYTES', 64), self.assertRaisesRegex(ValueError, 'report was too large'):
            integrity.check_export(self.export, False, config, lambda *_: None)
        with patch.object(integrity, 'TIMEOUT', .05), self.assertRaisesRegex(ValueError, 'time limit'):
            integrity.check_export(self.export, False, config, lambda *_: None)

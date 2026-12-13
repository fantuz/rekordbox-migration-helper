"""Whether each removed cloud entry's file is still in Dropbox (design 2026-12-13, "Dropbox state")."""

from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

import history_cloud
from workbench_store import Store


class FakeDropbox:
    """Metadata-only listing of /Music, as in test_cloud_connection_workflows."""

    def __init__(self, names):
        self.calls = []
        self.entries = [
            {
                '.tag': 'file',
                'id': 'id:' + name,
                'name': name,
                'path_display': '/Music/' + name,
                'path_lower': '/music/' + name.lower(),
                'rev': 'rev-' + name,
                'size': 10,
            }
            for name in names
        ]

    def status(self):
        return {'connected': True}

    def rpc(self, route, payload, **_kwargs):
        self.calls.append(route)
        if route == 'files/list_folder':
            return {'entries': list(self.entries), 'has_more': False, 'cursor': 'c'}
        raise AssertionError('Unexpected Dropbox operation: ' + route)


class DropboxStateTests(unittest.TestCase):
    def test_dropbox_state_present_gone_and_not_checked(self):
        with tempfile.TemporaryDirectory() as temporary:
            data = Path(temporary) / 'data'
            local = Path(temporary) / 'Dropbox' / 'Music'
            owner = SimpleNamespace(DATA=data)
            removed = [
                {'id': '1', 'service': 'dropbox', 'folder_path': str(local / 'kept.mp3')},
                {'id': '2', 'service': 'dropbox', 'folder_path': str(local / 'deleted.mp3')},
                {'id': '3', 'service': 'local', 'folder_path': 'C:/Music/local.mp3'},
            ]
            self.assertEqual(
                history_cloud.dropbox_state(owner, removed, connection=FakeDropbox(['kept.mp3'])),
                {'1': 'not_checked', '2': 'not_checked', '3': 'not_checked'},
            )
            Store(data / 'workbench-sidecar.sqlite3').set_setting(
                'dropbox_mapping', {'namespace': '101', 'remote_root': '/Music', 'local_root': str(local)}
            )
            provider = FakeDropbox(['kept.mp3', 'other.mp3'])
            state = history_cloud.dropbox_state(owner, removed, connection=provider)
            self.assertEqual(state, {'1': 'present', '2': 'gone', '3': 'not_checked'})
            self.assertEqual(set(provider.calls), {'files/list_folder'})


if __name__ == '__main__':
    unittest.main()

"""#280: Show in folder selects a track's file in the file manager, through the same checks as Open."""

import os
from pathlib import Path
import tempfile
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from test_support import workspace_client
from track_playback import reveal_audio
from workbench_store import Store


class RevealCommandTests(unittest.TestCase):
    path = Path('/music/$(not a command); remix, live.mp3')

    def test_macos_selects_the_file_in_finder_without_a_shell(self):
        with patch('track_playback.sys.platform', 'darwin'), patch('track_playback.subprocess.Popen') as launch:
            reveal_audio(self.path)
        self.assertEqual(launch.call_args.args[0], ['/usr/bin/open', '-R', str(self.path)])
        self.assertNotIn('shell', launch.call_args.kwargs)

    def test_windows_selects_the_file_in_explorer(self):
        path = Path('C:/Music/Artist, Name/remix.mp3')
        with (
            patch('track_playback.sys.platform', 'win32'),
            patch('track_playback.subprocess.Popen') as launch,
            patch.dict('track_playback.os.environ', {'SystemRoot': 'C:\\Windows'}),
        ):
            reveal_audio(path)
        command = launch.call_args.args[0]
        explorer = os.path.join('C:\\Windows', 'explorer.exe')
        self.assertTrue(command.startswith('"' + explorer + '" /select,"'), command)
        self.assertTrue(command.endswith(str(path) + '"'), command)
        self.assertNotIn('shell', launch.call_args.kwargs)

    def test_linux_asks_the_file_manager_to_show_the_item_or_opens_its_folder(self):
        # A path that is absolute on the computer running the test, so it has a file URI there too.
        path = Path(tempfile.gettempdir()) / 'Música' / 'remix, live.mp3'
        with (
            patch('track_playback.sys.platform', 'linux'),
            patch('track_playback.shutil.which', return_value='/usr/bin/dbus-send'),
            patch('track_playback.subprocess.run') as run,
        ):
            run.return_value.returncode = 0
            reveal_audio(path)
        self.assertIn('org.freedesktop.FileManager1.ShowItems', run.call_args.args[0])
        self.assertIn('array:string:' + path.as_uri(), run.call_args.args[0])
        with (
            patch('track_playback.sys.platform', 'linux'),
            patch('track_playback.shutil.which', return_value=None),
            patch('track_playback.subprocess.Popen') as launch,
        ):
            launch.return_value.wait.return_value = 0
            reveal_audio(path)
        self.assertEqual(launch.call_args.args[0], ['xdg-open', str(path.parent)])

    def test_a_file_manager_that_cannot_start_is_reported(self):
        with (
            patch('track_playback.sys.platform', 'darwin'),
            patch('track_playback.subprocess.Popen', side_effect=OSError),
        ):
            with self.assertRaisesRegex(ValueError, 'The file manager could not show this file'):
                reveal_audio(self.path)


class RevealRouteTests(unittest.TestCase):
    def test_the_route_reveals_only_the_server_resolved_file_of_a_library_track(self):
        import app

        with TemporaryDirectory() as temp, patch.object(app, 'DATA', Path(temp)):
            audio = Path(temp) / 'synthetic.mp3'
            audio.write_bytes(b'fixture')
            saved = Store(Path(temp) / 'workbench-sidecar.sqlite3')
            sid = saved.save_snapshot(
                {'scope_key': 'synthetic', 'tracks': [{'id': 'a', 'current_path': str(audio)}]}, 'Synthetic'
            )['id']
            client = workspace_client(app)
            headers = {'X-Workbench-Token': app.TOKEN}
            data = {'snapshot': sid, 'track_id': 'a'}
            with patch('track_playback.reveal_audio') as reveal:
                self.assertEqual(client.post('/api/playback/reveal', json=data).status_code, 403)
                remote = client.post(
                    '/api/playback/reveal', json=data, headers=headers, environ_overrides={'REMOTE_ADDR': '192.0.2.1'}
                )
                self.assertEqual(remote.status_code, 400)
                missing = client.post(
                    '/api/playback/reveal', json={**data, 'track_id': 'missing', 'path': str(audio)}, headers=headers
                )
                self.assertEqual(missing.status_code, 400)
                reveal.assert_not_called()
                result = client.post('/api/playback/reveal', json=data, headers=headers)
                self.assertEqual(result.status_code, 200, result.json)
                self.assertEqual(result.json, {'revealed': True})
                reveal.assert_called_once_with(audio.resolve())
            audio.unlink()
            with patch('track_playback.reveal_audio') as reveal:
                gone = client.post('/api/playback/reveal', json={**data, 'refresh': True}, headers=headers)
                self.assertEqual(gone.status_code, 400)
                reveal.assert_not_called()


if __name__ == '__main__':
    unittest.main()


class FfmpegRecheckTests(unittest.TestCase):
    def test_check_again_forgets_a_missing_ffmpeg_and_searches_once_more(self):
        import app

        client = workspace_client(app)
        headers = {'X-Workbench-Token': app.TOKEN}
        with patch('ffmpeg_decoder.reset') as reset, patch('ffmpeg_decoder.locate', return_value=None):
            self.assertEqual(client.post('/api/playback/ffmpeg', headers=headers).json, {'found': False})
        reset.assert_called_once()
        with patch('ffmpeg_decoder.reset'), patch('ffmpeg_decoder.locate', return_value=('ffmpeg', 'ffprobe')):
            self.assertEqual(client.post('/api/playback/ffmpeg', headers=headers).json, {'found': True})
        self.assertEqual(client.post('/api/playback/ffmpeg').status_code, 403)

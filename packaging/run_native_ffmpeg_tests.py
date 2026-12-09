"""Fail-closed native checks for the real, optional Workbench FFmpeg adapter."""
from dataclasses import replace
import gc
from io import BytesIO
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch
import warnings
import wave


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import ffmpeg_decoder  # noqa: E402
import test_playback_preview as preview  # noqa: E402


class UnicodePathPreview(unittest.TestCase):
    # Reuse the same authenticated catalog and real HTTP preview routes as the
    # existing codec/range suite, without importing its mock decoder.
    setUp = preview.PlaybackPreviewTests.setUp
    use = preview.PlaybackPreviewTests.use

    def ffmpeg(self):
        return preview.REAL_FFMPEG

    def test_lossless_unicode_filename_and_folder_decode_with_audio_and_waveform(self):
        relative = "Música 日本/Énergie 夏 01.m4a"
        path = self.root / relative
        path.parent.mkdir()
        original = preview.generate(path, "alac", seconds=1)
        self.use(relative, original)

        variants = [("installed FFmpeg", self.ffmpeg())]
        if os.name != "nt" and self.ffmpeg().descriptors:
            variants.append(("older macOS/POSIX descriptor fallback", replace(self.ffmpeg(), descriptors=False)))
        for route, tools in variants:
            calls = []

            def spawn(command, keep, *, calls=calls, real_spawn=ffmpeg_decoder.spawn):
                calls.append((command[command.index("-i") + 1], tuple(keep)))
                return real_spawn(command, keep)

            with self.subTest(route=route), \
                 patch("ffmpeg_decoder.locate", return_value=tools), \
                 patch("ffmpeg_decoder.spawn", side_effect=spawn):
                with self.client.post(preview.ROUTE, json=self.source, headers=self.headers) as response:
                    self.assertEqual(response.status_code, 200, response.json)
                    grant = response.json
                    self.assertEqual((grant["filename"], grant["codec"], grant["decoder"]),
                                     (path.name, "alac", "ffmpeg"))
                url = f'{preview.ROUTE}/{grant["id"]}/decoded'
                with self.client.head(url) as response:
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(response.content_length, 44 + 44100 * 4)
                with self.client.get(url, buffered=True) as response:
                    self.assertEqual(response.status_code, 200)
                    with wave.open(BytesIO(response.data)) as decoded:
                        self.assertEqual((decoded.getnframes(), decoded.getnchannels(), decoded.getsampwidth()),
                                         (44100, 2, 2))
                        self.assertGreater(max(abs(v) for v in memoryview(decoded.readframes(44100)).cast("h")),
                                           10000)
                with self.client.get(url + "/waveform", buffered=True) as response:
                    self.assertEqual(response.status_code, 200)
                    self.assertTrue(response.json["peaks"])

                self.assertTrue(calls)
                if os.name == "nt":
                    self.assertTrue(all(
                        argument.startswith("file:") and any(ord(c) > 127 for c in argument)
                        and Path(argument[5:]).samefile(path) and not keep
                        for argument, keep in calls
                    ))
                elif tools.descriptors:
                    self.assertTrue(all(argument == "fd:" and len(keep) == 1 for argument, keep in calls))
                else:
                    self.assertTrue(all(argument == f"file:/dev/fd/{keep[0]}" and len(keep) == 1
                                        for argument, keep in calls))


def main():
    tools = preview.REAL_FFMPEG
    if tools is None:
        raise SystemExit("A working real FFmpeg and ffprobe are required; no test may silently skip")
    # Record what the runner exercised, rather than assuming a version supplied by an image.
    for tool in (tools.ffmpeg, tools.ffprobe):
        line = subprocess.check_output([tool, "-hide_banner", "-version"], text=True, timeout=20).splitlines()[0]
        print(line, flush=True)
    loader = unittest.defaultTestLoader
    suite = unittest.TestSuite((
        loader.loadTestsFromTestCase(preview.FFmpegPreviewTests),
        loader.loadTestsFromTestCase(UnicodePathPreview),
        loader.loadTestsFromName(
            "test_discovery_history.DiscoveryAndMultiScopeTests.test_discovery_api_saves_report_without_starting_analyzer"
        ),
    ))
    # Treat a destructor's ResourceWarning as a check failure too. Promoting
    # it directly with -W error can instead turn it into an ignored exception.
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always", ResourceWarning)
        result = unittest.TextTestRunner(verbosity=2).run(suite)
        gc.collect()
    resources = [str(item.message) for item in caught if issubclass(item.category, ResourceWarning)]
    if resources:
        print("ResourceWarning:", "\n".join(resources), file=sys.stderr)
    if result.skipped:
        print("Unexpected skipped native tests:", result.skipped, file=sys.stderr)
    return int(not result.wasSuccessful() or bool(resources or result.skipped))


if __name__ == "__main__":
    sys.exit(main())

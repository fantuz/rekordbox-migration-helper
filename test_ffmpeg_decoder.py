"""FFmpeg is found, run and stopped safely, and its output is served as an exact WAV stream."""

import json
import sys
import os
from pathlib import Path
import struct
import subprocess
from tempfile import TemporaryDirectory
import threading
import time
import unittest
from unittest.mock import patch

import ffmpeg_decoder
from ffmpeg_decoder import DEMUXERS, DecodedView, Pipe, Tools, output_layout
from preview_formats import PcmLayout, wav_header

EXE = '.exe' if os.name == 'nt' else ''
VERSION = subprocess.CompletedProcess([], 0, stdout=b'ffmpeg version 6.1 Copyright\n', stderr=b'')
PROTOCOLS = subprocess.CompletedProcess(
    [], 0, stdout=b'Supported file protocols:\nInput:\n  fd\n  file\n  pipe\nOutput:\n  fd\n  file\n', stderr=b''
)


# The real search folders, before a test replaces them.
COMMON_FOLDERS = ffmpeg_decoder.common_folders


def answers(command, **options):
    """A working FFmpeg: every -version answers, -protocols lists fd."""
    return PROTOCOLS if '-protocols' in command else VERSION


def tools(descriptors=True):
    return Tools('ffmpeg' + EXE, 'ffprobe' + EXE, descriptors)


def mock_listing(run):
    """Feed the same captured-output fixtures through the counted scan's line interface."""

    def lines(command, keep, deadline, wanted=None):
        result = run(command, stdin=subprocess.DEVNULL, timeout=deadline - time.monotonic())
        if result.returncode:
            raise ValueError('Packet probe did not complete successfully')
        yield from result.stdout.decode('ascii').splitlines()

    return patch('ffmpeg_decoder.listing_lines', side_effect=lines)


def listed_probe(suffix, packets, report):
    """``probe`` with ffprobe answering ``report`` (JSON) for the stream and ``packets`` for the packet listing."""

    def run(command, **options):
        listing = 'packet=duration' in command[command.index('-show_entries') + 1]
        output = packet_listing(command, packets) if listing else json.dumps(report).encode()
        return subprocess.CompletedProcess(command, 0, stdout=output, stderr=b'')

    with open(__file__, 'rb') as stream, patch('ffmpeg_decoder.subprocess.run', side_effect=run), mock_listing(run):
        return ffmpeg_decoder.probe(tools(), suffix, stream, Path(__file__))


def make_binaries(folder, names=('ffmpeg', 'ffprobe')):
    folder.mkdir(parents=True, exist_ok=True)
    for name in names:
        path = folder / (name + EXE)
        path.write_bytes(b'')
        path.chmod(0o755)
    return folder


def packet_listing(command, packets):
    """Packets as ffprobe 6.1 lists them for the requested entries and writer.

    Each packet is (duration, (skip, discard) or None) or (duration, (skip, discard) or None, byte position).
    """
    entries, writer = command[command.index('-show_entries') + 1], command[command.index('-of') + 1]
    sides = ('skip_samples', 'discard_padding') if 'packet_side_data=skip_samples,discard_padding' in entries else ()
    # ffprobe prints a packet's duration before its position, whatever order the entries name them in.
    shown = [name for name in ('duration', 'pos') if name in entries.split(':')[0].removeprefix('packet=').split(',')]
    lines = []
    for packet in packets:
        duration, side = packet[:2]
        known = {'duration': duration, 'pos': packet[2] if len(packet) > 2 else 'N/A'}
        fields = [(name, known[name]) for name in shown]
        values = fields + ([(key, value) for key, value in zip(sides, side)] if side else [])
        if writer == 'csv=p=0':
            # A packet with side data gets one more field per side data entry, empty when no entry is selected.
            sided = [str(v) for _, v in values[len(fields) :]] or [''] if side else []
            lines.append(','.join([str(value) for _, value in fields] + sided))
        elif writer == 'default=nw=1':
            lines += [f'{key}={value}' for key, value in values]
        elif writer == 'default=nw=1:nk=1':
            lines += [str(value) for _, value in values]
        else:
            raise AssertionError('Unexpected ffprobe writer ' + writer)
    return ('\n'.join(lines) + '\n').encode()


class LocateTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        ffmpeg_decoder.reset()
        self.addCleanup(ffmpeg_decoder.reset)
        environment = patch.dict(os.environ)
        environment.start()
        self.addCleanup(environment.stop)
        os.environ.pop(ffmpeg_decoder.ENVIRONMENT, None)
        # No common install folder of the test machine takes part unless a test names one.
        folders = patch('ffmpeg_decoder.common_folders', return_value=[])
        folders.start()
        self.addCleanup(folders.stop)

    def test_the_setting_names_a_folder_or_the_ffmpeg_binary(self):
        folder = make_binaries(self.root / 'tools')
        for value in (str(folder), str(folder / ('ffmpeg' + EXE))):
            with self.subTest(value):
                ffmpeg_decoder.reset()
                os.environ[ffmpeg_decoder.ENVIRONMENT] = value
                with patch('ffmpeg_decoder.subprocess.run', side_effect=answers) as run:
                    found = ffmpeg_decoder.locate()
                self.assertEqual(found, Tools(str(folder / ('ffmpeg' + EXE)), str(folder / ('ffprobe' + EXE)), True))
                for call in run.call_args_list:
                    self.assertIsInstance(call.args[0], list)
                    self.assertNotIn('shell', call.kwargs)
                    self.assertEqual(call.kwargs['stdin'], subprocess.DEVNULL)
                    self.assertLessEqual(call.kwargs['timeout'], 10)

    def test_a_setting_without_ffmpeg_hides_the_one_on_the_path(self):
        os.environ['PATH'] = str(make_binaries(self.root / 'path'))
        os.environ[ffmpeg_decoder.ENVIRONMENT] = str(self.root / 'empty')
        (self.root / 'empty').mkdir()
        with patch('ffmpeg_decoder.subprocess.run', side_effect=answers) as run:
            self.assertIsNone(ffmpeg_decoder.locate())
        run.assert_not_called()

    def test_the_path_and_then_common_folders_are_searched(self):
        path = make_binaries(self.root / 'path')
        common = make_binaries(self.root / 'homebrew')
        os.environ['PATH'] = os.pathsep.join([str(self.root / 'missing'), str(path)])
        with patch('ffmpeg_decoder.subprocess.run', side_effect=answers):
            self.assertEqual(ffmpeg_decoder.locate().ffmpeg, str(path / ('ffmpeg' + EXE)))
        ffmpeg_decoder.reset()
        os.environ['PATH'] = str(self.root / 'missing')
        with (
            patch('ffmpeg_decoder.common_folders', return_value=[self.root / 'missing', common]),
            patch('ffmpeg_decoder.subprocess.run', side_effect=answers),
        ):
            self.assertEqual(ffmpeg_decoder.locate().ffprobe, str(common / ('ffprobe' + EXE)))

    def test_programs_in_the_working_folder_are_never_run(self):
        # Like the OneTagger CLI lookup: an empty or relative PATH entry, or one naming the working folder,
        # would run an ffmpeg planted in the folder Workbench was started from. Windows searches the working
        # folder first in shutil.which, so it is not used at all.
        planted = self.root / 'Downloads'
        trusted = self.root / 'trusted'
        (trusted / 'bin').mkdir(parents=True)
        working = os.getcwd()
        self.addCleanup(os.chdir, working)
        os.chdir(trusted)
        # Windows names its programs .exe; pathlib cannot be switched to Windows here, so only the names are.
        for system, suffix in (('this system', EXE), ('Windows names', '.exe')):
            with self.subTest(system):
                for name in ('ffmpeg', 'ffprobe'):
                    (planted / (name + suffix)).parent.mkdir(exist_ok=True)
                    (planted / (name + suffix)).write_bytes(b'')
                    (planted / (name + suffix)).chmod(0o755)
                os.chdir(planted)
                entries = ['', '.', 'bin', '..' + os.sep + 'Downloads', str(planted), str(self.root / 'missing')]
                os.environ['PATH'] = os.pathsep.join(entries)
                ffmpeg_decoder.reset()
                with (
                    patch('ffmpeg_decoder.executable', side_effect=lambda name: name + suffix),
                    patch('shutil.which', side_effect=AssertionError('which() searches the working folder')),
                    patch('ffmpeg_decoder.subprocess.run') as run,
                ):
                    self.assertIsNone(ffmpeg_decoder.locate())
                run.assert_not_called()

    def test_found_programs_are_absolute_paths(self):
        folder = make_binaries(self.root / 'tools')
        working = os.getcwd()
        self.addCleanup(os.chdir, working)
        os.chdir(folder)
        # A relative setting is the user's own choice; it is kept as the absolute path it names now.
        os.environ[ffmpeg_decoder.ENVIRONMENT] = '.'
        with patch('ffmpeg_decoder.subprocess.run', side_effect=answers) as run:
            found = ffmpeg_decoder.locate()
        # Windows can give the temporary folder by its short 8.3 name; both name the same file.
        self.assertEqual(Path(found.ffmpeg).resolve(), folder.resolve() / ('ffmpeg' + EXE))
        self.assertTrue(Path(found.ffmpeg).is_absolute() and Path(found.ffprobe).is_absolute())
        self.assertTrue(all(Path(call.args[0][0]).is_absolute() for call in run.call_args_list))

    def test_common_folders_are_those_of_each_system(self):
        with patch('ffmpeg_decoder.sys.platform', 'darwin'), patch('ffmpeg_decoder.os.name', 'posix'):
            self.assertEqual(
                [str(folder) for folder in COMMON_FOLDERS()],
                ['/opt/homebrew/bin', '/usr/local/bin', '/opt/local/bin'],
            )
        values = {'LOCALAPPDATA': r'C:\Users\dj\AppData\Local', 'ProgramData': r'C:\ProgramData', 'USERPROFILE': ''}
        with patch('ffmpeg_decoder.os.name', 'nt'), patch.dict(os.environ, values):
            folders = [str(folder) for folder in COMMON_FOLDERS()]
        self.assertEqual(len(folders), 2)
        self.assertTrue(folders[0].endswith('Links') and 'WinGet' in folders[0])
        self.assertTrue(folders[1].endswith('bin') and 'chocolatey' in folders[1])

    def test_missing_or_broken_binaries_are_not_used(self):
        only_ffmpeg = make_binaries(self.root / 'half', ('ffmpeg',))
        broken = make_binaries(self.root / 'broken')
        failures = (
            subprocess.CompletedProcess([], 1, stdout=b'', stderr=b'error'),
            subprocess.CompletedProcess([], 0, stdout=b'not a media tool', stderr=b''),
            subprocess.TimeoutExpired(['ffmpeg'], 5),
            OSError('Exec format error'),
        )
        os.environ[ffmpeg_decoder.ENVIRONMENT] = str(only_ffmpeg)
        with patch('ffmpeg_decoder.subprocess.run', side_effect=answers):
            self.assertIsNone(ffmpeg_decoder.locate())
        os.environ[ffmpeg_decoder.ENVIRONMENT] = str(broken)
        for failure in failures:
            with self.subTest(failure):
                ffmpeg_decoder.reset()
                with patch('ffmpeg_decoder.subprocess.run', side_effect=[failure, VERSION, PROTOCOLS]):
                    self.assertIsNone(ffmpeg_decoder.locate())

    @unittest.skipIf(os.name == 'nt', 'POSIX shell scripts stand in for the binaries')
    def test_a_binary_that_hangs_is_given_up_after_the_timeout(self):
        folder = self.root / 'hanging'
        folder.mkdir()
        for name in ('ffmpeg', 'ffprobe'):
            (folder / name).write_text('#!/bin/sh\nexec sleep 30\n')
            (folder / name).chmod(0o755)
        os.environ[ffmpeg_decoder.ENVIRONMENT] = str(folder)
        started = time.monotonic()
        with patch('ffmpeg_decoder.VERSION_TIMEOUT', 0.5):
            self.assertIsNone(ffmpeg_decoder.locate())
        self.assertLess(time.monotonic() - started, 10)

    def test_the_result_is_kept_until_reset(self):
        os.environ[ffmpeg_decoder.ENVIRONMENT] = str(make_binaries(self.root / 'tools'))
        with patch('ffmpeg_decoder.subprocess.run', side_effect=answers) as run:
            first = ffmpeg_decoder.locate()
            self.assertIs(ffmpeg_decoder.locate(), first)
            calls = run.call_count
            ffmpeg_decoder.reset()
            self.assertEqual(ffmpeg_decoder.locate(), first)
            self.assertEqual(run.call_count, 2 * calls)

    def test_an_ffmpeg_without_the_descriptor_protocol_reads_dev_fd(self):
        os.environ[ffmpeg_decoder.ENVIRONMENT] = str(make_binaries(self.root / 'tools'))
        old = subprocess.CompletedProcess([], 0, stdout=b'Input:\n  file\n  pipe\nOutput:\n  fd\n', stderr=b'')
        with patch(
            'ffmpeg_decoder.subprocess.run',
            side_effect=lambda command, **_: old if '-protocols' in command else VERSION,
        ):
            self.assertFalse(ffmpeg_decoder.locate().descriptors)


class CommandTests(unittest.TestCase):
    def test_every_supported_suffix_forces_a_single_file_demuxer(self):
        self.assertEqual(
            DEMUXERS,
            {
                '.mp3': 'mp3',
                '.flac': 'flac',
                '.wav': 'wav',
                '.wave': 'wav',
                '.aif': 'aiff',
                '.aiff': 'aiff',
                '.aifc': 'aiff',
                '.m4a': 'mov',
                '.alac': 'mov',
                '.aac': 'aac',
                '.ogg': 'ogg',
                '.opus': 'ogg',
                '.wma': 'asf',
            },
        )
        from playback_preview import MEDIA_TYPES

        self.assertEqual(set(DEMUXERS), set(MEDIA_TYPES))
        for name in DEMUXERS.values():
            self.assertNotIn(name, ('hls', 'concat', 'image2', 'tee', 'lavfi', 'ffconcat'))

    def test_source_uses_the_verified_descriptor_and_only_its_protocol(self):
        with open(__file__, 'rb') as stream:
            fd = stream.fileno()
            arguments, keep = ffmpeg_decoder.source_arguments(tools(), '.m4a', stream, Path('/elsewhere/x.m4a'))
            if os.name != 'nt':
                self.assertEqual(
                    arguments,
                    ['-protocol_whitelist', 'fd', '-fd', str(fd), '-f', 'mov', '-enable_drefs', '0', '-i', 'fd:'],
                )
                self.assertEqual(keep, (fd,))
                arguments, keep = ffmpeg_decoder.source_arguments(tools(False), '.flac', stream, Path('/x.flac'))
                self.assertEqual(arguments, ['-protocol_whitelist', 'file', '-f', 'flac', '-i', f'file:/dev/fd/{fd}'])
                self.assertEqual(keep, (fd,))
            path = Path('C:/Music/x.wma')
            with patch('ffmpeg_decoder.os.name', 'nt'):
                arguments, keep = ffmpeg_decoder.source_arguments(tools(), '.wma', stream, path)
            self.assertEqual(arguments, ['-protocol_whitelist', 'file', '-f', 'asf', '-i', 'file:' + str(path)])
            self.assertEqual(keep, ())

    def test_decode_command_seeks_before_the_input_and_writes_bounded_pcm(self):
        layout = PcmLayout(2, 44100, 2, 441000, 0, False, False)
        source = ['-protocol_whitelist', 'fd', '-fd', '7', '-f', 'mp3', '-i', 'fd:']
        command = ffmpeg_decoder.decode_command(tools(), source, layout, 22050)
        self.assertEqual(command[:5], ['ffmpeg' + EXE, '-nostdin', '-hide_banner', '-loglevel', 'error'])
        self.assertLess(command.index('-ss'), command.index('-i'))
        self.assertEqual(command[command.index('-ss') + 1], '0.500000')
        self.assertLess(command.index('-f'), command.index('-i'))
        self.assertEqual(
            command[command.index('fd:') + 1 :],
            [
                '-map',
                '0:a:0',
                '-vn',
                '-sn',
                '-dn',
                '-ac',
                '2',
                '-ar',
                '44100',
                '-c:a',
                'pcm_s16le',
                '-f',
                's16le',
                'pipe:1',
            ],
        )
        self.assertNotIn('-ss', ffmpeg_decoder.decode_command(tools(), source, layout, 0))

    def test_processes_run_without_a_shell_or_input_and_with_discarded_errors(self):
        # FFREPORT would make FFmpeg write a log file into the working folder.
        with patch('ffmpeg_decoder.subprocess.Popen') as popen, patch.dict(os.environ, {'FFREPORT': 'file=x.log'}):
            ffmpeg_decoder.spawn(['ffmpeg', '-version'], (5,))
            with patch('ffmpeg_decoder.subprocess.run', side_effect=answers) as run:
                ffmpeg_decoder.answer(['ffmpeg', '-version'])
                with open(__file__, 'rb') as stream:
                    ffmpeg_decoder.probe(tools(), '.mp3', stream, Path(__file__))
        options = popen.call_args.kwargs
        self.assertNotIn('FFREPORT', options['env'])
        self.assertEqual(options['env'].get('PATH'), os.environ.get('PATH'))
        for call in run.call_args_list:
            self.assertNotIn('FFREPORT', call.kwargs['env'])
        self.assertEqual(popen.call_args.args[0], ['ffmpeg', '-version'])
        self.assertFalse(options.get('shell', False))
        self.assertEqual(
            (options['stdin'], options['stdout'], options['stderr']),
            (subprocess.DEVNULL, subprocess.PIPE, subprocess.DEVNULL),
        )
        if os.name == 'nt':
            self.assertEqual(options['creationflags'], subprocess.CREATE_NO_WINDOW)
            self.assertNotIn('pass_fds', options)
        else:
            self.assertEqual(options['pass_fds'], (5,))


class ProbeTests(unittest.TestCase):
    def run_probe(self, report, suffix='.m4a', returncode=0):
        result = subprocess.CompletedProcess([], returncode, stdout=json.dumps(report).encode(), stderr=b'')
        with open(__file__, 'rb') as stream, patch('ffmpeg_decoder.subprocess.run', return_value=result) as run:
            layout = ffmpeg_decoder.probe(tools(), suffix, stream, Path(__file__))
        return layout, run

    def test_probe_reads_the_first_audio_stream_from_json(self):
        audio = {'codec_type': 'audio', 'sample_rate': '44100', 'channels': 2, 'time_base': '1/44100'}
        layout, run = self.run_probe({'streams': [{**audio, 'duration_ts': 132300}], 'format': {'duration': '9'}})
        self.assertEqual(layout, PcmLayout(2, 44100, 2, 132300, 0, False, False))
        command = run.call_args.args[0]
        self.assertEqual(command[0], 'ffprobe' + EXE)
        self.assertIn('-protocol_whitelist', command)
        self.assertEqual(command[command.index('-of') + 1], 'json')
        self.assertEqual(command[command.index('-select_streams') + 1], 'a:0')
        self.assertLessEqual(run.call_args.kwargs['timeout'], ffmpeg_decoder.PROBE_TIMEOUT)
        self.assertEqual(run.call_args.kwargs['stdin'], subprocess.DEVNULL)
        # Without a stream length, the stream's duration, and then the container's.
        layout, _ = self.run_probe({'streams': [{**audio, 'duration': '2.5'}], 'format': {'duration': '9'}})
        self.assertEqual(layout.frames, 110250)
        layout, _ = self.run_probe({'streams': [audio], 'format': {'duration': '1.0'}})
        self.assertEqual(layout.frames, 44100)

    def test_probe_refuses_absurd_or_missing_values(self):
        good = {'codec_type': 'audio', 'sample_rate': '44100', 'channels': 2, 'duration': '3'}
        reports = (
            {'streams': []},
            {'streams': [{**good, 'codec_type': 'video'}]},
            {'streams': [{**good, 'sample_rate': '999'}]},
            {'streams': [{**good, 'sample_rate': '768001'}]},
            {'streams': [{**good, 'sample_rate': 'nan'}]},
            {'streams': [{**good, 'channels': 0}]},
            {'streams': [{**good, 'duration': '0'}]},
            {'streams': [{**good, 'duration': '-1'}]},
            {'streams': [{**good, 'duration': 'inf'}]},
            {'streams': [{**good, 'duration': str(6 * 3600 + 1)}]},
            {'streams': [{**good, 'duration': None}]},
            ['not', 'an', 'object'],
        )
        for report in reports:
            with self.subTest(report):
                self.assertIsNone(self.run_probe(report)[0])
        self.assertIsNone(self.run_probe({'streams': [good]}, returncode=1)[0])
        with open(__file__, 'rb') as stream:
            for failure in (subprocess.TimeoutExpired(['ffprobe'], 1), OSError('gone')):
                with patch('ffmpeg_decoder.subprocess.run', side_effect=failure):
                    self.assertIsNone(ffmpeg_decoder.probe(tools(), '.m4a', stream, Path(__file__)))
            with patch('ffmpeg_decoder.subprocess.run', return_value=subprocess.CompletedProcess([], 0, b'{', b'')):
                self.assertIsNone(ffmpeg_decoder.probe(tools(), '.m4a', stream, Path(__file__)))
            self.assertIsNone(ffmpeg_decoder.probe(tools(), '.exe', stream, Path(__file__)))

    def test_the_file_is_checked_again_after_ffprobe_has_read_it(self):
        audio = {'codec_type': 'audio', 'sample_rate': '44100', 'channels': 2, 'duration': '1'}
        result = subprocess.CompletedProcess([], 0, stdout=json.dumps({'streams': [audio]}).encode(), stderr=b'')
        events = []

        def run(command, **options):
            events.append('ffprobe')
            return result

        def changed():
            events.append('check')
            raise OSError('Audio file changed')

        with open(__file__, 'rb') as stream, patch('ffmpeg_decoder.subprocess.run', side_effect=run):
            self.assertEqual(ffmpeg_decoder.probe(tools(), '.wma', stream, Path(__file__), check=list).frames, 44100)
            with self.assertRaises(OSError):
                ffmpeg_decoder.probe(tools(), '.wma', stream, Path(__file__), check=changed)
        self.assertEqual(events, ['ffprobe', 'ffprobe', 'check'])

    def test_mp3_and_adts_lengths_are_counted_from_their_packets(self):
        # Without a Xing header, or for ADTS AAC, ffprobe estimates the duration from the bit rate: a VBR file
        # would be cut. The packets' durations add up to the decoded length.
        audio = {'codec_type': 'audio', 'sample_rate': '44100', 'channels': 2, 'time_base': '1/14112000'}
        report = json.dumps({'streams': [{**audio, 'duration': '54.87'}], 'format': {'duration': '54.87'}}).encode()
        packets = [(368640, None)] * 2298
        calls = []

        def run(command, **options):
            calls.append((command, options))
            output = (
                packet_listing(command, packets)
                if 'packet=duration' in command[command.index('-show_entries') + 1]
                else report
            )
            return subprocess.CompletedProcess(command, 0, stdout=output, stderr=b'')

        for suffix in ('.mp3', '.aac'):
            with self.subTest(suffix), open(__file__, 'rb') as stream:
                calls.clear()
                with patch('ffmpeg_decoder.subprocess.run', side_effect=run), mock_listing(run):
                    layout = ffmpeg_decoder.probe(tools(), suffix, stream, Path(__file__))
                self.assertEqual(layout.frames, round(2298 * 368640 / 14112000 * 44100))
                command, options = calls[-1]
                self.assertIn('-protocol_whitelist', command)
                self.assertEqual(command[command.index('-f') + 1], ffmpeg_decoder.demuxer(suffix))
                self.assertGreater(options['timeout'], ffmpeg_decoder.PROBE_TIMEOUT)
                self.assertLessEqual(options['timeout'], ffmpeg_decoder.COUNTED_PROBE_TIMEOUT)
                self.assertEqual(options['stdin'], subprocess.DEVNULL)
        # LAME and FFmpeg write a gapless header: the first and last packets carry the encoder delay and padding
        # as side data (shown by ffprobe as '368640,' in CSV). FFmpeg drops those samples, and so does the count.
        packets = [(368640, (1105, 0))] + [(368640, None)] * 2296 + [(368640, (0, 731))]
        with open(__file__, 'rb') as stream, patch('ffmpeg_decoder.subprocess.run', side_effect=run), mock_listing(run):
            layout = ffmpeg_decoder.probe(tools(), '.mp3', stream, Path(__file__))
        self.assertEqual(layout.frames, 2298 * 1152 - 1105 - 731)
        packets = [(368640, None)] * 2298
        # Other formats keep the length in their headers.
        with open(__file__, 'rb') as stream, patch('ffmpeg_decoder.subprocess.run', side_effect=run):
            calls.clear()
            self.assertEqual(
                ffmpeg_decoder.probe(tools(), '.flac', stream, Path(__file__)).frames, round(54.87 * 44100)
            )
        self.assertEqual(len(calls), 1)
        # Without a countable length in time, the file is refused rather than cut.
        failures = (
            b'duration=368640\nduration=N/A\n',
            b'',
            b'skip_samples=0\n',
            subprocess.TimeoutExpired(['ffprobe'], 1),
        )
        for failure in failures:
            with self.subTest(failure), open(__file__, 'rb') as stream:

                def failing(command, **options):
                    if 'packet=duration' not in command[command.index('-show_entries') + 1]:
                        return subprocess.CompletedProcess(command, 0, stdout=report, stderr=b'')
                    if isinstance(failure, Exception):
                        raise failure
                    return subprocess.CompletedProcess(command, 0, stdout=failure, stderr=b'')

                with patch('ffmpeg_decoder.subprocess.run', side_effect=failing), mock_listing(failing):
                    if isinstance(failure, subprocess.TimeoutExpired):
                        with self.assertRaises(ffmpeg_decoder.PacketProbeIncomplete):
                            ffmpeg_decoder.probe(tools(), '.mp3', stream, Path(__file__))
                    else:
                        self.assertIsNone(ffmpeg_decoder.probe(tools(), '.mp3', stream, Path(__file__)))

        # Empty lines, and side data of other kinds, do not matter.
        def lines(command, **options):
            output = report if 'json' in command else b'\nduration=1152\nside_data_type=Unknown\n\nduration=1152\n\n'
            return subprocess.CompletedProcess(command, 0, stdout=output, stderr=b'')

        with (
            open(__file__, 'rb') as stream,
            patch('ffmpeg_decoder.subprocess.run', side_effect=lines),
            mock_listing(lines),
        ):
            layout = ffmpeg_decoder.probe(tools(), '.mp3', stream, Path(__file__))
        self.assertEqual(layout.frames, round(2304 / 14112000 * 44100))

    def test_counted_audio_uses_exact_duration_even_when_estimate_exceeds_six_hours(self):
        audio = {'codec_type': 'audio', 'sample_rate': '44100', 'channels': 2, 'time_base': '1/44100'}
        estimated = {'streams': [{**audio, 'duration': str(ffmpeg_decoder.MAX_SECONDS + 30)}]}
        near_limit = (ffmpeg_decoder.MAX_SECONDS - 1) * 44100
        layout = listed_probe('.mp3', [(near_limit, None, 42)], estimated)
        self.assertEqual(layout.frames, near_limit)
        self.assertEqual(layout.index.before(0), (0.0, 42))
        self.assertIsNone(listed_probe('.aac', [((ffmpeg_decoder.MAX_SECONDS + 1) * 44100, None)], estimated))

    def test_positionless_count_stops_reading_as_soon_as_duration_exceeds_limit(self):
        def excessive():
            yield f'duration={ffmpeg_decoder.MAX_SECONDS + 2}'
            self.fail('continued reading the packet listing after the limit')

        with open(__file__, 'rb') as stream, patch('ffmpeg_decoder.listing_lines', return_value=excessive()):
            self.assertIsNone(ffmpeg_decoder.counted_seconds(tools(), '.aac', stream, Path(__file__), 1, 1, 1))

    def test_packet_scan_does_not_accept_an_over_limit_or_aborted_process(self):
        def packet_lines(code, **kwargs):
            return list(
                ffmpeg_decoder.listing_lines([sys.executable, '-u', '-c', code], (), time.monotonic() + 5, **kwargs)
            )

        with patch('ffmpeg_decoder.MAX_PACKET_LISTING', 64):
            with self.assertRaisesRegex(ValueError, 'exceeded its budget'):
                packet_lines("import sys; sys.stdout.write('duration=1\\n' * 8)")
        with self.assertRaisesRegex(ValueError, 'did not complete'):
            packet_lines("import sys; print('duration=1'); sys.exit(2)")
        with self.assertRaisesRegex(ValueError, 'did not complete'):
            packet_lines("import time; time.sleep(4)", wanted=lambda: False)
        with patch('ffmpeg_decoder.CHUNK', 8):
            self.assertEqual(packet_lines("print('duration=1234'); print('pos=20')"), ['duration=1234', 'pos=20'])

    def test_packet_scan_normalizes_only_crlf_even_across_chunks(self):
        raw = b'duration=1234\r\npos=20\nvalue=\xff\r\nrepeated=1\r\r\ntrailing=2\r'
        command = [sys.executable, '-u', '-c', f'import sys; sys.stdout.buffer.write({raw!r})']
        # The first CRLF is split after the CR, so this also checks the reader's carry-over.
        with patch('ffmpeg_decoder.CHUNK', 14):
            lines = list(ffmpeg_decoder.listing_lines(command, (), time.monotonic() + 5))
        self.assertEqual(lines, ['duration=1234', 'pos=20', 'value=�', 'repeated=1\r', 'trailing=2\r'])

    def test_malformed_duration_bytes_do_not_count_as_digits(self):
        with open(__file__, 'rb') as stream:
            for value in ('123\r', '12\r3', '123 ', '123�'):
                with (
                    self.subTest(value),
                    patch('ffmpeg_decoder.listing_lines', return_value=(line for line in ('duration=' + value,))),
                ):
                    counted = ffmpeg_decoder.counted_seconds(tools(), '.mp3', stream, Path(__file__), 1, 1, 1)
                    self.assertIsNone(counted)

    def test_mp3_and_adts_packets_give_the_byte_positions_to_start_windows_at(self):
        # 130 seconds of 44.1 kHz MP3 after a 2048-byte ID3v2 tag, with a gapless header: the decoded audio starts
        # 1105 samples into the first packet. One packet has no known position.
        audio = {'codec_type': 'audio', 'sample_rate': '44100', 'channels': 2, 'time_base': '1/14112000'}
        report = {'streams': [{**audio, 'duration': '130'}]}
        positions = [2048 + 417 * number + number // 3 for number in range(4977)]
        packets = [(368640, (1105, 0) if number == 0 else None, position) for number, position in enumerate(positions)]
        packets[1] = (368640, None)
        packet = 1152 / 44100
        for suffix in ('.mp3', '.aac'):
            with self.subTest(suffix):
                layout = listed_probe(suffix, packets, report)
                self.assertIsInstance(layout, PcmLayout)
                self.assertEqual(layout.frames, 4977 * 1152 - 1105)
                index = layout.index
                self.assertEqual((index.times[0], index.positions[0]), (-1105 / 44100, 2048))
                # About one packet a second, each one a listed packet at its own time.
                self.assertEqual(len(index.times), len(index.positions))
                self.assertAlmostEqual(len(index.times), 130, delta=5)
                for time_, position in zip(index.times, index.positions):
                    number = positions.index(position)
                    self.assertAlmostEqual(time_, number * packet - 1105 / 44100, places=9)
                for earlier, later in zip(index.times, index.times[1:]):
                    self.assertGreaterEqual(later - earlier, ffmpeg_decoder.INDEX_SECONDS - 1e-9)
                    self.assertLess(later - earlier, ffmpeg_decoder.INDEX_SECONDS + packet)
                found = index.before(60)
                self.assertLessEqual(found[0], 60)
                self.assertGreater(found[0], 60 - ffmpeg_decoder.INDEX_SECONDS - packet)
                self.assertEqual(found[1], positions[round((found[0] + 1105 / 44100) / packet)])
                self.assertIsNone(index.before(-1))
        # Without any position, the length still counts and there is no index.
        layout = listed_probe('.mp3', [packet[:2] for packet in packets], report)
        self.assertEqual((layout.frames, getattr(layout, 'index', None)), (4977 * 1152 - 1105, None))
        # Other formats keep their length in their headers and have no index.
        layout = listed_probe('.flac', packets, {'streams': [{**audio, 'duration': '130'}]})
        self.assertEqual(layout, PcmLayout(2, 44100, 2, 130 * 44100, 0, False, False))

    def test_output_keeps_the_source_rate_up_to_96_khz_and_at_most_two_channels(self):
        self.assertEqual(output_layout(44100, 1, 2.0), PcmLayout(1, 44100, 2, 88200, 0, False, False))
        self.assertEqual(output_layout(96000, 6, 1.0), PcmLayout(2, 96000, 2, 96000, 0, False, False))
        self.assertEqual(output_layout(192000, 2, 1.0).rate, 48000)
        self.assertEqual(output_layout(4000, 1, 1.0).rate, 8000)
        # A WAV data size is 32 bits: a long file at a high rate is resampled to fit.
        long = output_layout(96000, 2, 5 * 3600)
        self.assertEqual(long.rate, 48000)
        self.assertLessEqual(len(wav_header(long)) + long.frames * long.block, 0xFFFFFFFF)
        self.assertIsNone(output_layout(44100, 2, 0.00001))


class FakeProcess:
    """Model a child's PCM output and interruptible EOF without a second in-process pipe writer."""

    instances = []

    def __init__(self, data, stall=False, delay=0):
        self.stdout = self
        self.returncode = None
        self.terminated = self.killed = 0
        self.opened = threading.Event()
        self.blocked = threading.Event()
        self.condition = threading.Condition()
        self.pending = memoryview(data)
        self.ready = time.monotonic() + delay
        self.stall = stall
        FakeProcess.instances.append(self)

    def read1(self, count):
        with self.condition:
            while self.returncode is None:
                left = self.ready - time.monotonic()
                if left > 0:
                    self.condition.wait(left)
                    continue
                self.opened.set()
                if self.pending:
                    size = min(count, 4096, len(self.pending))
                    chunk = self.pending[:size].tobytes()
                    self.pending = self.pending[size:]
                    return chunk
                if not self.stall:
                    self.returncode = 0
                    self.condition.notify_all()
                    break
                self.blocked.set()
                self.condition.wait()
            return b''

    def close(self):
        # Only the reader closes its output. Termination wakes it just as the end
        # of a real child process does, without trying to close a busy CRT handle.
        with self.condition:
            if self.returncode is None:
                self.returncode = 0
            self.pending = self.pending[:0]
            self.condition.notify_all()

    def poll(self):
        with self.condition:
            return self.returncode

    def terminate(self):
        with self.condition:
            self.terminated += 1
            self.returncode = -15
            self.condition.notify_all()

    def kill(self):
        with self.condition:
            self.killed += 1
            self.returncode = -9
            self.condition.notify_all()

    def wait(self, timeout=None):
        with self.condition:
            if not self.condition.wait_for(lambda: self.returncode is not None, timeout):
                raise subprocess.TimeoutExpired('ffmpeg', timeout)
            return self.returncode


class DecodedViewTests(unittest.TestCase):
    def setUp(self):
        FakeProcess.instances = []
        self.layout = PcmLayout(2, 8000, 2, 3000, 0, False, False)
        self.pcm = struct.pack('<6000h', *((index * 37) % 20000 - 10000 for index in range(6000)))
        self.header = wav_header(self.layout)
        self.expected = self.header + self.pcm
        self.commands = []

    def view(self, produce=None, stall=False, delay=0, **options):
        produce = produce or (lambda frame: self.pcm[frame * 4 :])

        def spawn(command, keep):
            self.commands.append(command)
            frame = round(float(command[command.index('-ss') + 1]) * 8000) if '-ss' in command else 0
            return FakeProcess(produce(frame), stall, delay)

        source = ['-protocol_whitelist', 'fd', '-fd', '3', '-f', 'wav', '-i', 'fd:']
        view = DecodedView(tools(), self.layout, lambda: (source, ()), spawn=spawn, **options)
        self.addCleanup(view.close)
        return view

    def read(self, view, first, last):
        view.seek(first)
        return view.read(last - first + 1)

    def test_size_is_the_header_and_whole_frames(self):
        view = self.view()
        self.assertEqual(view.size, len(self.header) + 3000 * 4)
        self.assertTrue(view.seekable())
        self.assertEqual(view.read(), self.expected)
        self.assertEqual(view.read(), b'')

    def test_byte_ranges_map_to_frames_and_cross_the_header(self):
        view = self.view()
        head = len(self.header)
        ranges = (
            (0, 3),
            (10, head - 1),
            (head - 5, head + 6),
            (head, head),
            (head + 1, head + 2),
            (head + 4001, head + 9002),
            (len(self.expected) - 3, len(self.expected) - 1),
        )
        for first, last in ranges:
            with self.subTest((first, last)):
                self.assertEqual(self.read(view, first, last), self.expected[first : last + 1])
        starts = [cmd[cmd.index('-ss') + 1] for cmd in self.commands if '-ss' in cmd]
        # (head + 4001) lies in frame 1000: FFmpeg starts at 0.125 s and the first byte of that frame is skipped.
        self.assertIn('0.125000', starts)
        self.assertEqual(len(self.read(view, 0, head - 1)), head)

    def test_header_only_ranges_start_no_process(self):
        view = self.view()
        self.assertEqual(self.read(view, 0, len(self.header) - 1), self.header)
        self.assertEqual(self.commands, [])

    def test_sequential_reads_keep_one_process(self):
        view = self.view()
        data = b''.join(iter(lambda: view.read(1000), b''))
        self.assertEqual(data, self.expected)
        self.assertEqual(len(self.commands), 1)

    def test_short_output_is_padded_and_long_output_cut(self):
        view = self.view(lambda frame: self.pcm[frame * 4 : 4000])
        self.assertEqual(view.read(), self.header + self.pcm[:4000] + b'\0' * (len(self.pcm) - 4000))
        view = self.view(lambda frame: self.pcm[frame * 4 :] + b'\x7f' * 50000)
        self.assertEqual(view.read(), self.expected)
        view.close()
        self.assertTrue(all(process.poll() is not None for process in FakeProcess.instances))

    def test_seek_stops_the_running_process_and_close_stops_the_last(self):
        view = self.view(stall=True)
        view.seek(len(self.header))
        view.read(100)
        first = FakeProcess.instances[-1]
        view.seek(len(self.header) + 8000)
        self.assertEqual(view.read(4), self.expected[len(self.header) + 8000 :][:4])
        self.assertIsNotNone(first.poll())
        self.assertEqual(first.terminated, 1)
        second = FakeProcess.instances[-1]
        self.assertIsNot(first, second)
        view.close()
        self.assertIsNotNone(second.poll())
        view.close()
        self.assertEqual(view.read(10), b'')

    def test_a_stalled_process_is_stopped_and_the_rest_is_silence(self):
        view = self.view(lambda frame: self.pcm[frame * 4 : 400], stall=True)
        with patch('ffmpeg_decoder.STALL_TIMEOUT', 0.3):
            data = view.read()
        self.assertEqual(data, self.header + self.pcm[:400] + b'\0' * (len(self.pcm) - 400))
        self.assertIsNotNone(FakeProcess.instances[-1].poll())

    def test_close_from_another_thread_ends_a_waiting_read(self):
        view = self.view(lambda frame: b'', stall=True)
        timer = threading.Timer(0.2, view.close)
        timer.start()
        started = time.monotonic()
        view.seek(len(self.header))
        # A stopped view sends nothing more, not even the silence that pads output that ended early.
        self.assertEqual(view.read(100), b'')
        self.assertLess(time.monotonic() - started, 5)
        timer.join()
        self.assertIsNotNone(FakeProcess.instances[-1].poll())

    def test_a_close_during_a_seek_gives_the_slots_back_only_once_ffmpeg_is_stopped(self):
        # A newer stream of the grant closes this view while its reader is starting FFmpeg for a seek. The slots
        # must not be given back while that FFmpeg starts, or one more process than allowed would run.
        spawning, proceed = threading.Event(), threading.Event()
        state = {'spawning': False, 'released': []}
        source = ['-protocol_whitelist', 'fd', '-fd', '3', '-f', 'wav', '-i', 'fd:']

        def spawn(command, keep):
            state['spawning'] = True
            spawning.set()
            proceed.wait(5)
            process = FakeProcess(self.pcm, stall=True)
            state['spawning'] = False
            return process

        def release():
            running = [process for process in FakeProcess.instances if process.poll() is None]
            state['released'].append((state['spawning'], running))

        view = DecodedView(tools(), self.layout, lambda: (source, ()), spawn=spawn)
        view.release = release
        self.addCleanup(view.close)
        view.seek(len(self.header))
        reader = threading.Thread(target=view.read, args=(100,), daemon=True)
        reader.start()
        self.assertTrue(spawning.wait(5))
        closer = threading.Thread(target=view.close, daemon=True)
        closer.start()
        closer.join(0.3)
        proceed.set()
        closer.join(5)
        reader.join(5)
        self.assertFalse(closer.is_alive() or reader.is_alive())
        self.assertEqual(state['released'], [(False, [])])
        self.assertTrue(all(process.poll() is not None for process in FakeProcess.instances))
        # Closed: nothing more is read and no process starts.
        count = len(FakeProcess.instances)
        view.seek(len(self.header) + 4000)
        self.assertEqual(view.read(100), b'')
        view.close()
        self.assertEqual((len(FakeProcess.instances), len(state['released'])), (count, 1))

    def test_without_exact_seeking_ffmpeg_starts_at_the_beginning_and_the_skipped_audio_is_dropped(self):
        # FFmpeg's seek in WMA (ASF) lands up to 0.1 s away from the requested time.
        view = self.view(seeks=False)
        head = len(self.header)
        for first, last in ((head + 4001, head + 9002), (head + 10, head + 13), (head - 5, head + 6)):
            with self.subTest((first, last)):
                self.assertEqual(self.read(view, first, last), self.expected[first : last + 1])
        self.assertTrue(self.commands)
        self.assertFalse(any('-ss' in command for command in self.commands))
        self.assertTrue(ffmpeg_decoder.exact_seek('.m4a'))
        self.assertFalse(ffmpeg_decoder.exact_seek('.WMA'))

    def test_the_file_is_checked_again_once_ffmpeg_has_read_it(self):
        # On Windows FFmpeg opens the path; the check must follow FFmpeg's first output, not its start.
        seen = []
        view = self.view(delay=0.2, check=lambda: seen.append(FakeProcess.instances[-1].opened.is_set()))
        head = len(self.header)
        self.assertEqual(self.read(view, 0, head - 1), self.header)
        self.assertEqual(seen, [])
        self.assertEqual(self.read(view, head, head + 99), self.expected[head : head + 100])
        self.assertEqual(self.read(view, head + 100, head + 199), self.expected[head + 100 : head + 200])
        self.assertEqual(seen, [True])
        self.assertEqual(self.read(view, head + 8000, head + 8003), self.expected[head + 8000 : head + 8004])
        self.assertEqual(seen, [True, True])

    def test_a_failed_check_sends_nothing_and_stops_ffmpeg(self):
        def changed():
            raise OSError('Audio file changed')

        view = self.view(delay=0.1, check=changed)
        view.seek(len(self.header))
        with self.assertRaises(OSError):
            view.read(100)
        self.assertIsNotNone(FakeProcess.instances[-1].poll())
        self.assertEqual(view.read(100), b'')
        self.assertEqual(len(FakeProcess.instances), 1)


class PipeTests(unittest.TestCase):
    def test_terminate_releases_a_reader_waiting_with_no_more_pcm(self):
        process = FakeProcess(b'x', stall=True)
        self.assertEqual(process.stdout.read1(1), b'x')
        output = []
        reader = threading.Thread(target=lambda: output.append(process.stdout.read1(1)), daemon=True)
        reader.start()
        self.assertTrue(process.blocked.wait(1))
        self.assertIsNone(process.poll())
        ffmpeg_decoder.stop(process)
        reader.join(1)
        self.assertFalse(reader.is_alive())
        self.assertEqual(output, [b''])
        self.assertEqual((process.terminated, process.killed, process.poll()), (1, 0, -15))

    def test_reads_whole_counts_and_ends(self):
        process = FakeProcess(b'abcdef' * 20000)
        with patch('ffmpeg_decoder.spawn', return_value=process):
            pipe = Pipe(['ffmpeg'], ())
        self.assertEqual(pipe.read(5), b'abcde')
        self.assertEqual(len(pipe.read(200000)), 120000 - 5)
        self.assertEqual(pipe.read(10), b'')
        pipe.close()
        self.assertIsNotNone(process.poll())

    def test_skipping_drops_output_without_keeping_it(self):
        process = FakeProcess(bytes(range(256)) * 4096)
        with patch('ffmpeg_decoder.spawn', return_value=process):
            pipe = Pipe(['ffmpeg'], ())
        self.addCleanup(pipe.close)
        self.assertEqual(pipe.skip(1000003), 1000003)
        self.assertLessEqual(len(pipe.buffer), 4 * ffmpeg_decoder.CHUNK)
        self.assertEqual(pipe.read(2), bytes([1000003 % 256, 1000004 % 256]))
        self.assertEqual(pipe.skip(10**7), 256 * 4096 - 1000005)

    def test_a_process_that_ignores_terminate_is_killed(self):
        class Stubborn(FakeProcess):
            def terminate(self):
                self.terminated += 1

            def wait(self, timeout=None):
                if not self.killed:
                    raise subprocess.TimeoutExpired('ffmpeg', timeout)
                return super().wait(timeout)

        process = Stubborn(b'', stall=True)
        with patch('ffmpeg_decoder.spawn', return_value=process):
            pipe = Pipe(['ffmpeg'], ())
        pipe.close()
        self.assertEqual((process.terminated, process.killed), (1, 1))


class WaveformTests(unittest.TestCase):
    def test_waveform_reads_mono_pcm_in_order_and_reuses_the_level_computation(self):
        quiet = struct.pack('<h', 1000) * 4000
        loud = struct.pack('<h', 4000) * 4000
        layout = PcmLayout(2, 44100, 2, 88200, 0, False, False)
        commands = []

        def spawn(command, keep):
            commands.append(command)
            return FakeProcess(quiet + loud)

        source = ['-protocol_whitelist', 'fd', '-fd', '3', '-f', 'wav', '-i', 'fd:']
        with patch('ffmpeg_decoder.spawn', side_effect=spawn):
            peaks = ffmpeg_decoder.waveform(tools(), layout, lambda: (source, ()))
        self.assertEqual(len(peaks), 180)
        self.assertEqual(peaks[:90], [0.25] * 90)
        self.assertEqual(peaks[90:], [1.0] * 90)
        command = commands[0]
        self.assertEqual(command[command.index('-ac') + 1], '1')
        self.assertEqual(command[command.index('-ar') + 1], str(ffmpeg_decoder.WAVEFORM_RATE))
        self.assertTrue(all(process.poll() is not None for process in FakeProcess.instances))

    def test_waveform_checks_the_file_once_ffmpeg_has_read_it(self):
        layout = PcmLayout(1, 8000, 2, 8000, 0, False, False)
        seen = []

        def changed():
            seen.append(FakeProcess.instances[-1].opened.is_set())
            raise OSError('Audio file changed')

        with patch('ffmpeg_decoder.spawn', side_effect=lambda command, keep: FakeProcess(b'\1\0' * 8000, delay=0.2)):
            with self.assertRaises(OSError):
                ffmpeg_decoder.waveform(tools(), layout, lambda: ([], ()), check=changed)
        self.assertEqual(seen, [True])
        self.assertIsNotNone(FakeProcess.instances[-1].poll())

    def test_waveform_gives_up_at_its_deadline(self):
        layout = PcmLayout(1, 8000, 2, 8000 * 600, 0, False, False)
        with (
            patch('ffmpeg_decoder.spawn', side_effect=lambda command, keep: FakeProcess(b'\1\0' * 100, stall=True)),
            patch('ffmpeg_decoder.WAVEFORM_TIMEOUT', 0.3),
        ):
            started = time.monotonic()
            self.assertEqual(ffmpeg_decoder.waveform(tools(), layout, lambda: ([], ())), [])
        self.assertLess(time.monotonic() - started, 5)

    def test_a_long_file_is_sampled_at_evenly_spaced_times_one_process_after_another(self):
        # Decoding a whole long mix in order takes too long: FFmpeg decodes a short window at each of a bounded
        # number of times instead, and each window gives one bar.
        seconds = 3600
        layout = PcmLayout(2, 44100, 2, 44100 * seconds, 0, False, False)
        rate, size = ffmpeg_decoder.WAVEFORM_RATE, ffmpeg_decoder.SAMPLE_SECONDS * ffmpeg_decoder.WAVEFORM_RATE
        commands, overlapping, checks = [], [], []

        def spawn(command, keep):
            overlapping.append([process for process in FakeProcess.instances if process.poll() is None])
            commands.append(command)
            if '-ss' not in command:
                return FakeProcess(b'\1\0' * ffmpeg_decoder.ORDERED_SECONDS * rate)
            level = 1000 if float(command[command.index('-ss') + 1]) < seconds / 2 else 4000
            # More output than the window asks for is never read.
            return FakeProcess(struct.pack('<h', level) * size * 2, stall=True)

        source = ['-protocol_whitelist', 'fd', '-fd', '3', '-f', 'mp3', '-i', 'fd:']
        with patch('ffmpeg_decoder.spawn', side_effect=spawn):
            peaks = ffmpeg_decoder.waveform(tools(), layout, lambda: (source, ()), check=lambda: checks.append(1))
        samples = ffmpeg_decoder.SAMPLES
        self.assertEqual(len(commands), samples)
        self.assertEqual(peaks, [0.25] * (samples // 2) + [1.0] * (samples // 2))
        self.assertEqual(overlapping, [[]] * samples)
        self.assertTrue(all(process.poll() is not None for process in FakeProcess.instances))
        self.assertEqual(checks, [1])
        starts = [float(command[command.index('-ss') + 1]) for command in commands]
        span = seconds / samples
        for index, start in enumerate(starts):
            self.assertAlmostEqual(start, span * (index + 0.5) - ffmpeg_decoder.SAMPLE_SECONDS / 2, delta=0.001)
        for command in commands:
            self.assertLess(command.index('-ss'), command.index('-i'))
            self.assertEqual(command[command.index('-t') + 1], f'{ffmpeg_decoder.SAMPLE_SECONDS:.6f}')
            self.assertEqual((command[command.index('-ac') + 1], command[command.index('-ar') + 1]), ('1', str(rate)))
            # No fast seek: in a variable bit rate MP3 it lands minutes away from the time.
            self.assertNotIn('-fflags', command)
        # Up to the limit, the file is decoded in order by one process.
        commands.clear()
        short = PcmLayout(2, 44100, 2, 44100 * ffmpeg_decoder.ORDERED_SECONDS, 0, False, False)
        with patch('ffmpeg_decoder.spawn', side_effect=spawn):
            self.assertEqual(len(ffmpeg_decoder.waveform(tools(), short, lambda: (source, ()))), 180)
        self.assertEqual(len(commands), 1)
        self.assertNotIn('-ss', commands[0])

    def test_a_long_mp3_starts_each_window_at_the_byte_position_of_an_earlier_packet(self):
        # To land on an exact time in an MP3, FFmpeg's seek reads the file from the start: a four-hour mix passed the
        # time limit. Each window instead starts FFmpeg at the byte position of a listed packet at least
        # INDEX_LEAD seconds before it, and the audio before the window is dropped. One hour of variable bit rate
        # MP3 after a 4096-byte ID3v2 tag: small packets in the quiet first half, large ones in the loud second.
        audio = {'codec_type': 'audio', 'sample_rate': '44100', 'channels': 2, 'time_base': '1/14112000'}
        report = {'streams': [{**audio, 'duration': '1800'}]}
        count, packet = 137813, 1152 / 44100
        positions, position = [], 4096
        for number in range(count):
            positions.append(position)
            position += 300 if number < count // 2 else 1300
        packets = [(368640, (1105, 0) if number == 0 else None, positions[number]) for number in range(count)]
        layout = listed_probe('.mp3', packets, report)
        seconds = layout.frames / layout.rate
        rate, size = ffmpeg_decoder.WAVEFORM_RATE, ffmpeg_decoder.SAMPLE_SECONDS * ffmpeg_decoder.WAVEFORM_RATE
        numbers = {position: number for number, position in enumerate(positions)}
        commands, windows = [], []

        def spawn(command, keep):
            commands.append(command)
            number = numbers[int(command[command.index('-skip_initial_bytes') + 1])]
            lead = round((float(command[command.index('-t') + 1]) - ffmpeg_decoder.SAMPLE_SECONDS) * rate)
            windows.append((number, lead))
            start = number * packet - 1105 / 44100 + lead / rate
            level = 1000 if start < seconds / 2 else 4000
            # The audio before the window is loud: a level that includes it is wrong.
            return FakeProcess(struct.pack('<h', 30000) * lead + struct.pack('<h', level) * size)

        source = ['-protocol_whitelist', 'fd', '-fd', '3', '-f', 'mp3', '-i', 'fd:']
        with patch('ffmpeg_decoder.spawn', side_effect=spawn):
            peaks = ffmpeg_decoder.waveform(tools(), layout, lambda: (source, ()))
        samples = ffmpeg_decoder.SAMPLES
        self.assertEqual(peaks, [0.25] * (samples // 2) + [1.0] * (samples // 2))
        self.assertEqual(len(windows), samples)
        for window, ((number, lead), command) in enumerate(zip(windows, commands)):
            start = seconds * (window + 0.5) / samples - ffmpeg_decoder.SAMPLE_SECONDS / 2
            begins = number * packet - 1105 / 44100
            self.assertLessEqual(begins, start - ffmpeg_decoder.INDEX_LEAD)
            self.assertGreater(begins, start - ffmpeg_decoder.INDEX_LEAD - ffmpeg_decoder.INDEX_SECONDS - packet)
            self.assertEqual(lead, round((start - begins) * rate))
            self.assertLess(command.index('-skip_initial_bytes'), command.index('-i'))
            self.assertNotIn('-ss', command)
            self.assertNotIn('-fflags', command)
            self.assertEqual((command[command.index('-ac') + 1], command[command.index('-ar') + 1]), ('1', str(rate)))
        self.assertTrue(all(process.poll() is not None for process in FakeProcess.instances))

    def test_sampling_gives_up_at_its_deadline_or_on_a_window_without_audio(self):
        layout = PcmLayout(1, 8000, 2, 8000 * 7200, 0, False, False)
        size = ffmpeg_decoder.SAMPLE_SECONDS * ffmpeg_decoder.WAVEFORM_RATE
        spawned = []

        def slow(command, keep):
            spawned.append(command)
            return FakeProcess(b'\1\0' * size, delay=0.1)

        with patch('ffmpeg_decoder.spawn', side_effect=slow), patch('ffmpeg_decoder.WAVEFORM_TIMEOUT', 0.5):
            started = time.monotonic()
            self.assertEqual(ffmpeg_decoder.waveform(tools(), layout, lambda: ([], ())), [])
        self.assertLess(time.monotonic() - started, 3)
        self.assertLess(len(spawned), ffmpeg_decoder.SAMPLES)
        self.assertTrue(all(process.poll() is not None for process in FakeProcess.instances))

        def empty_at_the_end(command, keep):
            last = float(command[command.index('-ss') + 1]) > 7000
            return FakeProcess(b'' if last else b'\1\0' * size)

        with patch('ffmpeg_decoder.spawn', side_effect=empty_at_the_end):
            self.assertEqual(ffmpeg_decoder.waveform(tools(), layout, lambda: ([], ())), [])

    def test_a_waveform_nobody_waits_for_stops_ffmpeg_at_once(self):
        # The page closes a track's preview when another track plays. A waveform still being measured for it must
        # free its FFmpeg slot at once, not after up to 15 seconds, and give no partial levels.
        size = ffmpeg_decoder.SAMPLE_SECONDS * ffmpeg_decoder.WAVEFORM_RATE
        wanted = threading.Event()
        wanted.set()
        spawned = []

        def window(command, keep):
            spawned.append(command)
            if len(spawned) == 3:
                wanted.clear()
            return FakeProcess(b'\1\0' * size, delay=0.05)

        sampled = PcmLayout(1, 8000, 2, 8000 * 7200, 0, False, False)
        with patch('ffmpeg_decoder.spawn', side_effect=window):
            self.assertEqual(ffmpeg_decoder.waveform(tools(), sampled, lambda: ([], ()), wanted=wanted.is_set), [])
        self.assertEqual(len(spawned), 3)
        self.assertTrue(all(process.poll() is not None for process in FakeProcess.instances))

        # A file decoded in order: the running FFmpeg is stopped between reads.
        ordered = PcmLayout(1, 8000, 2, 8000 * 600, 0, False, False)
        asked = []

        def still_wanted():
            asked.append(time.monotonic())
            return len(asked) < 2

        output = b'\1\0' * ffmpeg_decoder.WAVEFORM_RATE * 600
        with (
            patch('ffmpeg_decoder.spawn', side_effect=lambda command, keep: FakeProcess(output, stall=True)),
            patch('ffmpeg_decoder.WANTED_INTERVAL', 0),
        ):
            started = time.monotonic()
            self.assertEqual(ffmpeg_decoder.waveform(tools(), ordered, lambda: ([], ()), wanted=still_wanted), [])
        self.assertLess(time.monotonic() - started, 2)
        self.assertEqual(len(asked), 2)
        self.assertIsNotNone(FakeProcess.instances[-1].poll())


if __name__ == '__main__':
    unittest.main()

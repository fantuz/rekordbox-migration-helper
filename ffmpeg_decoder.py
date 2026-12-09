"""Decode a verified local audio file with an FFmpeg already installed on this computer.

Workbench does not bundle FFmpeg. When ``ffmpeg`` and ``ffprobe`` are found,
the player can stream formats the browser cannot decode as 16-bit PCM WAV:
a header built from ``ffprobe``'s duration, followed by FFmpeg's output.
A byte range maps to a sample frame, so each seek starts FFmpeg again at that
time. Nothing is written to disk.

Every process runs without a shell and without input, on the descriptor of
the file the preview grant verified. The demuxer is forced from the file type
and only the input protocol is allowed, so a crafted file cannot make FFmpeg
open playlists, URLs or other files. Processes are stopped when the response
ends, on a seek, and when they produce no output for a while.
"""

from array import array
from bisect import bisect_right
from contextlib import closing
from dataclasses import dataclass, field
from fractions import Fraction
import json
import math
import os
from pathlib import Path
from queue import Empty, Full, Queue
import subprocess
import sys
from threading import Event, Lock, Thread
import time

from preview_formats import PcmLayout, wav_header

# A folder holding ffmpeg and ffprobe, or the path of the ffmpeg binary. When it is set, nothing else is searched.
ENVIRONMENT = 'WORKBENCH_FFMPEG'
VERSION_TIMEOUT = 5
PROBE_TIMEOUT = 10
# Metadata and the exact packet scan share this larger total budget, only for MP3 and ADTS AAC.
COUNTED_PROBE_TIMEOUT = 30
# The waveform of a file is given up, and the bar shows none, when FFmpeg takes longer than this.
WAVEFORM_TIMEOUT = 15
# Files up to this long are decoded in order for the waveform (about 3 seconds for a 320 kbps MP3 on a laptop).
ORDERED_SECONDS = 600
# Longer files are sampled: one process after another decodes a short window at each of SAMPLES evenly spaced
# times (about 4 seconds for a file of any length).
SAMPLES = 60
SAMPLE_SECONDS = 1
# FFmpeg finds an exact time in an MP3 or ADTS AAC file only by reading it from the start. The packet listing that
# counts their length also gives each packet's byte position: one packet about every INDEX_SECONDS is kept, and a
# window starts FFmpeg at the byte position of a packet at least INDEX_LEAD seconds before it. The decoder starts
# there without the frames before it, so up to about a quarter of a second of an MP3 can be silent or quieter; the
# lead is dropped, and the window then holds the same samples as a decode from the start.
INDEX_SECONDS = 1
INDEX_LEAD = 0.5
# A waveform decoded in order that nobody waits for any more is given up within this many seconds.
WANTED_INTERVAL = 0.25
# A running decode that writes nothing for this long is stopped; the rest of the stream is silence.
STALL_TIMEOUT = 20
# Recheck a missing FFmpeg after this long, so one installed while Workbench runs is found.
MISSING_TTL = 60
MAX_PROCESSES = 3
MAX_SECONDS = 6 * 3600
MAX_CHANNELS = 64
WAVEFORM_RATE = 4000
CHUNK = 64 * 1024
# Single-file demuxers for each supported suffix. Never a playlist, concat or image sequence demuxer.
DEMUXERS = {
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
}
# Demuxer options that keep the input to this one file.
DEMUXER_OPTIONS = {'mov': ['-enable_drefs', '0']}
# Demuxers whose duration ffprobe may estimate from the bit rate (MP3 without a Xing header, ADTS AAC): the length
# is counted from the packets instead, so a variable bit rate file is not cut short.
COUNTED_DEMUXERS = ('mp3', 'aac')
# A packet listing longer than this (more than about six hours of 96 kHz AAC) is not read.
MAX_PACKET_LISTING = 64 * 1024 * 1024
MAX_PACKET_LINE = 256
MAX_PACKET_VALUE = (1 << 63) - 1
# ASF timestamps are too coarse for an exact seek: FFmpeg starts at the beginning and the skipped audio is dropped.
INEXACT_SEEK = ('asf',)
# Codecs the server names that most browsers cannot play: probed when the grant is made.
NAMED_CODECS = ('alac', 'wma', 'aifc')


@dataclass(frozen=True, eq=False)
class SeekIndex:
    """Packets of a file to start FFmpeg at, about ``INDEX_SECONDS`` apart.

    ``times`` holds the second of the decoded audio at which each packet starts, ``positions`` its byte offset in
    the file. A packet before the encoder delay ends starts before 0.
    """

    times: array
    positions: array

    def before(self, seconds):
        """(time, byte offset) of the last packet starting at or before ``seconds``; None when there is none."""
        index = bisect_right(self.times, seconds) - 1
        return (self.times[index], self.positions[index]) if index >= 0 else None


@dataclass(frozen=True)
class IndexedLayout(PcmLayout):
    """The output layout of an MP3 or ADTS AAC file, with the packets its waveform windows start at."""

    index: SeekIndex | None = field(default=None, compare=False, repr=False)


@dataclass(frozen=True)
class Tools:
    ffmpeg: str
    ffprobe: str
    # FFmpeg 6.0 and later read an inherited descriptor through the fd protocol.
    descriptors: bool


_lock = Lock()
_found = None
_checked = None


def reset():
    """Forget the located FFmpeg, so the next use searches again."""
    global _found, _checked
    with _lock:
        _found, _checked = None, None


def executable(name):
    return name + '.exe' if os.name == 'nt' else name


def common_folders():
    """Where the usual installers put FFmpeg, for an app started without the shell's PATH."""
    if os.name == 'nt':
        folders = []
        for variable, parts in (
            ('LOCALAPPDATA', ('Microsoft', 'WinGet', 'Links')),
            ('ProgramData', ('chocolatey', 'bin')),
            ('USERPROFILE', ('scoop', 'shims')),
        ):
            base = os.environ.get(variable)
            if base:
                folders.append(Path(base, *parts))
        return folders
    if sys.platform == 'darwin':
        return [Path('/opt/homebrew/bin'), Path('/usr/local/bin'), Path('/opt/local/bin')]
    return []


def path_folders():
    """Absolute PATH folders other than the working folder, as for the OneTagger CLI.

    An empty or relative entry, or one naming the working folder, would run a program planted in the folder
    Workbench was started from; on Windows ``shutil.which`` searches the working folder first, so it is not used.
    """
    try:
        current = Path.cwd().resolve()
    except OSError:
        current = None
    for value in os.environ.get('PATH', '').split(os.pathsep):
        folder = Path(value)
        try:
            if not value or not folder.is_absolute() or folder.resolve() == current:
                continue
        except (OSError, RuntimeError):
            continue
        yield folder


def runnable(path):
    return path.is_file() and os.access(path, os.X_OK)


def first_on_path(name):
    for folder in path_folders():
        if runnable(folder / name):
            return folder / name
    return None


def candidates():
    """(ffmpeg, ffprobe) absolute pairs in search order: the setting alone, or PATH and then common folders."""
    setting = os.environ.get(ENVIRONMENT, '').strip()
    if setting:
        # A relative setting names a place relative to the working folder now; keep that absolute path.
        chosen = Path(os.path.abspath(setting))
        if chosen.is_dir():
            yield chosen / executable('ffmpeg'), chosen / executable('ffprobe')
        else:
            yield chosen, chosen.with_name(executable('ffprobe'))
        return
    ffmpeg, ffprobe = first_on_path(executable('ffmpeg')), first_on_path(executable('ffprobe'))
    if ffmpeg and ffprobe:
        yield ffmpeg, ffprobe
    for folder in common_folders():
        if folder.is_absolute():
            yield folder / executable('ffmpeg'), folder / executable('ffprobe')


def answer(command):
    """The output of a short informational run, or None when it fails or does not answer in time."""
    try:
        result = subprocess.run(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=VERSION_TIMEOUT,
            **process_options(),
        )
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    return result.stdout.decode('utf-8', 'replace') if result.returncode == 0 else None


def input_protocols(listing):
    """Names in the Input section of ``ffmpeg -protocols``."""
    names, reading = set(), False
    for line in listing.splitlines():
        text = line.strip()
        if text.endswith(':'):
            reading = text == 'Input:'
        elif reading and text:
            names.add(text)
    return names


def working(ffmpeg, ffprobe):
    if not all(runnable(path) for path in (ffmpeg, ffprobe)):
        return None
    versions = [answer([str(path), '-hide_banner', '-version']) for path in (ffmpeg, ffprobe)]
    if not versions[0] or not versions[0].startswith('ffmpeg version') or not versions[1]:
        return None
    protocols = answer([str(ffmpeg), '-hide_banner', '-protocols'])
    if protocols is None:
        return None
    return Tools(str(ffmpeg), str(ffprobe), 'fd' in input_protocols(protocols))


def locate():
    """The FFmpeg to use, or None. Found tools are kept until ``reset``; a miss is rechecked after a minute."""
    global _found, _checked
    with _lock:
        if _checked is not None and (_found is not None or time.monotonic() - _checked < MISSING_TTL):
            return _found
        found = None
        for ffmpeg, ffprobe in candidates():
            found = working(ffmpeg, ffprobe)
            if found:
                break
        _found, _checked = found, time.monotonic()
        return found


def process_options():
    """No console window on Windows, and no FFREPORT: that variable makes FFmpeg write a log file."""
    environment = {name: value for name, value in os.environ.items() if name.upper() != 'FFREPORT'}
    options = {'env': environment}
    if os.name == 'nt':
        options['creationflags'] = getattr(subprocess, 'CREATE_NO_WINDOW', 0x08000000)
    return options


def demuxer(suffix):
    return DEMUXERS.get(suffix.lower())


def exact_seek(suffix):
    """Whether FFmpeg's input seek starts at the requested time for this file type (not for ASF).

    The decoder then starts without the audio before that time: in an MP3 up to about a quarter of a second can be
    silent or quieter, and from there the samples are those of a decode from the start.
    """
    return demuxer(suffix) not in INEXACT_SEEK


def source_arguments(tools, suffix, stream, path):
    """FFmpeg input options for the verified open file: (arguments ending with ``-i URL``, descriptors to pass)."""
    name = demuxer(suffix)
    if name is None:
        raise ValueError('No FFmpeg demuxer for this file type')
    forced = ['-f', name, *DEMUXER_OPTIONS.get(name, [])]
    if os.name == 'nt':
        # Windows cannot hand a descriptor to FFmpeg. FFmpeg opens the path that the grant verified, and
        # the caller checks the file's identity again once the process runs. A file replaced in between is
        # a remaining race that the descriptor route closes on macOS and Linux.
        return ['-protocol_whitelist', 'file', *forced, '-i', 'file:' + str(path)], ()
    fd = stream.fileno()
    if tools.descriptors:
        return ['-protocol_whitelist', 'fd', '-fd', str(fd), *forced, '-i', 'fd:'], (fd,)
    # An older FFmpeg opens the inherited descriptor through /dev/fd, the same open file.
    return ['-protocol_whitelist', 'file', *forced, '-i', f'file:/dev/fd/{fd}'], (fd,)


def prepared_source(tools, suffix, stream, path):
    """A callable giving the input options; it rewinds the shared descriptor before each process."""

    def prepare():
        if os.name != 'nt':
            os.lseek(stream.fileno(), 0, os.SEEK_SET)
        return source_arguments(tools, suffix, stream, path)

    return prepare


def spawn(command, keep):
    """Start FFmpeg with an argument list: no shell, no input, errors discarded, output on a pipe."""
    options = {'pass_fds': keep} if os.name != 'nt' else {}
    return subprocess.Popen(
        command,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        **options,
        **process_options(),
    )


def stop(process):
    """Terminate, then kill a process that does not end, and reap it."""
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=1)
        except subprocess.TimeoutExpired:
            process.kill()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass


def number(value):
    try:
        result = float(Fraction(str(value))) if isinstance(value, str) and '/' in value else float(value)
    except (TypeError, ValueError, ZeroDivisionError, OverflowError):
        return None
    return result if math.isfinite(result) else None


def output_layout(rate, channels, duration):
    """16-bit little-endian PCM at the source rate (8 to 96 kHz, else 48 kHz), at most two channels."""
    out_rate = 48000 if rate > 96000 else max(8000, rate)
    channels = min(channels, 2)
    for candidate in (out_rate, 48000):
        frames = round(duration * candidate)
        # The RIFF size field counts 36 header bytes and the data, in 32 bits.
        if frames > 0 and 36 + frames * channels * 2 <= 0xFFFFFFFF:
            return PcmLayout(channels, candidate, 2, frames, 0, False, False)
    return None


def probe_command(tools, suffix, stream, path, entries, output):
    """The command and inherited descriptors for a probe of the verified file."""
    arguments, keep = prepared_source(tools, suffix, stream, path)()
    command = [
        tools.ffprobe,
        '-hide_banner',
        '-loglevel',
        'error',
        *arguments[:-2],
        '-select_streams',
        'a:0',
        '-show_entries',
        entries,
        '-of',
        output,
        *arguments[-2:],
    ]
    return command, keep


class PacketProbeIncomplete(ValueError):
    """A long probe exhausted a resource budget or was cancelled, not a decode refusal."""


def ffprobe(tools, suffix, stream, path, entries, output, timeout, *, retry_timeout=False):
    """The standard output of one short metadata probe, or None when it fails."""
    command, keep = probe_command(tools, suffix, stream, path, entries, output)
    options = {'pass_fds': keep} if os.name != 'nt' else {}
    try:
        result = subprocess.run(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=timeout,
            **options,
            **process_options(),
        )
    except subprocess.TimeoutExpired as exc:
        if retry_timeout:
            raise PacketProbeIncomplete('Metadata probe took too long') from exc
        return None
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    return result.stdout if result.returncode == 0 else None


def listing_lines(command, keep, deadline, wanted=None):
    """Stream the packet lines within a byte and wall-clock budget; never retain the whole listing."""
    pipe = Pipe(command, keep)
    count, tail = 0, b''
    try:
        while data := pipe.read(CHUNK, deadline, wanted=wanted):
            count += len(data)
            if count > MAX_PACKET_LISTING or time.monotonic() >= deadline:
                raise PacketProbeIncomplete('Packet listing exceeded its budget')
            *lines, tail = (tail + data).split(b'\n')
            if len(tail) > MAX_PACKET_LINE:
                raise ValueError('Packet listing line too long')
            for line in lines:
                if len(line) > MAX_PACKET_LINE:
                    raise ValueError('Packet listing line too long')
                # Normalize only CRLF separators; keep stray carriage returns and invalid bytes.
                yield line.removesuffix(b'\r').decode('ascii', 'replace')
        remaining = deadline - time.monotonic()
        if pipe.stopping.is_set() or remaining <= 0 or (wanted is not None and not wanted()):
            raise PacketProbeIncomplete('Packet probe did not complete within its budget or was cancelled')
        if pipe.process.wait(timeout=remaining):
            raise ValueError('Packet probe did not complete successfully')
        if tail:
            yield tail.decode('ascii', 'replace')
    finally:
        pipe.close()


def counted_seconds(tools, suffix, stream, path, time_base, rate, timeout, wanted=None):
    """The decoded length in seconds and a ``SeekIndex``, from the audio packets; None when they cannot be counted.

    The length is the packets' durations less the encoder delay and padding: LAME and FFmpeg mark those of a
    gapless MP3 as side data of its first and last packets, and FFmpeg drops those samples when it decodes. None
    when a duration is unknown; raise PacketProbeIncomplete when counting is interrupted. The index is None
    when no packet has a byte position.
    """
    if time_base is None or time_base <= 0 or not rate:
        return None
    if timeout <= 0:
        raise PacketProbeIncomplete('Packet probe took too long')
    deadline = time.monotonic() + timeout
    entries = 'packet=duration,pos:packet_side_data=skip_samples,discard_padding'
    # One key=value per line: a packet's side data cannot be mistaken for its duration.
    command, keep = probe_command(tools, suffix, stream, path, entries, 'default=nw=1')
    total, dropped, packets, begin, delay = 0, 0, 0, 0, 0
    step, mark = INDEX_SECONDS / time_base, 0
    # Give normal gapless encoder delay/padding room at the boundary, even without byte positions.
    max_ticks = (MAX_SECONDS + 1) / time_base
    starts, positions = array('q'), array('q')
    with closing(listing_lines(command, keep, deadline, wanted)) as lines:
        try:
            for line in lines:
                key, _, value = line.partition('=')
                if key == 'pos':
                    if packets and value.isascii() and value.isdigit() and begin >= mark:
                        position = int(value)
                        if position <= MAX_PACKET_VALUE and (not positions or position > positions[-1]):
                            if len(starts) >= MAX_SECONDS // INDEX_SECONDS + 2:
                                return None
                            starts.append(begin)
                            positions.append(position)
                            mark = begin + step
                    continue
                if key not in ('duration', 'skip_samples', 'discard_padding'):
                    continue
                if not value.isascii() or not value.isdigit() or (value := int(value)) > MAX_PACKET_VALUE:
                    return None
                if key == 'duration':
                    begin = total
                    total += value
                    if total > MAX_PACKET_VALUE or total > max_ticks:
                        return None
                    packets += 1
                else:
                    if key == 'skip_samples' and packets == 1:
                        # The encoder delay: the decoded audio starts this many samples into the first packet.
                        delay = value
                    dropped += value
        except PacketProbeIncomplete:
            raise
        except subprocess.TimeoutExpired as exc:
            raise PacketProbeIncomplete('Packet probe took too long') from exc
        except (OSError, subprocess.SubprocessError, ValueError):
            return None
    if time.monotonic() >= deadline:
        raise PacketProbeIncomplete('Packet probe took too long')
    if not packets:
        return None
    shift = delay / rate
    index = SeekIndex(array('d', (ticks * time_base - shift for ticks in starts)), positions) if starts else None
    return total * time_base - dropped / rate, index


def probe(tools, suffix, stream, path, *, check=None, wanted=None):
    """The PCM layout FFmpeg's output will have, from ``ffprobe`` on the verified file; None when refused.

    ``check`` runs once ``ffprobe`` has read the file and raises OSError when it is no longer the verified file.
    """
    if demuxer(suffix) is None or (wanted and not wanted()):
        return None
    started = time.monotonic()
    counted = demuxer(suffix) in COUNTED_DEMUXERS
    output = ffprobe(
        tools,
        suffix,
        stream,
        path,
        'stream=codec_type,sample_rate,channels,duration,duration_ts,time_base:format=duration',
        'json',
        PROBE_TIMEOUT,
        retry_timeout=counted,
    )
    try:
        report = json.loads(output[: 1024 * 1024]) if output is not None else None
    except ValueError:
        report = None
    audio, rate, channels = described_audio(report)
    layout = None
    if rate is not None and (wanted is None or wanted()):
        if counted:
            # An estimated duration can exceed the limit while the exact count still fits (or vice versa).
            remaining = COUNTED_PROBE_TIMEOUT - (time.monotonic() - started)
            seconds, index = counted_seconds(
                tools, suffix, stream, path, number(audio.get('time_base')), rate, remaining, wanted
            ) or (None, None)
            layout = output_layout(rate, channels, seconds) if seconds and 0 < seconds <= MAX_SECONDS else None
            if layout and index:
                layout = IndexedLayout(**vars(layout), index=index)
        else:
            layout = described_layout(report)
    if check:
        check()
    return layout


def described_audio(report):
    """Validated audio metadata independent of the demuxer's estimated duration."""
    streams = report.get('streams') if isinstance(report, dict) else None
    audio = streams[0] if isinstance(streams, list) and streams and isinstance(streams[0], dict) else {}
    rate, channels = number(audio.get('sample_rate')), number(audio.get('channels'))
    if (
        audio.get('codec_type') != 'audio'
        or rate is None
        or channels is None
        or not 1000 <= rate <= 768000
        or not 1 <= channels <= MAX_CHANNELS
    ):
        return {}, None, None
    return audio, round(rate), int(channels)


def described_layout(report):
    """The output layout for the first audio stream of ``ffprobe``'s JSON report, or None for absurd values."""
    audio, rate, channels = described_audio(report)
    if rate is None:
        return None
    duration = None
    length, base = number(audio.get('duration_ts')), number(audio.get('time_base'))
    if length is not None and base is not None:
        duration = length * base
    if not duration or duration <= 0:
        duration = number(audio.get('duration'))
    if not duration or duration <= 0:
        container = report.get('format')
        duration = number(container.get('duration')) if isinstance(container, dict) else None
    if duration is None or not 0 < duration <= MAX_SECONDS:
        return None
    return output_layout(rate, channels, duration)


def decode_command(tools, source, layout, frame, *, channels=None, rate=None, seconds=None, offset=None):
    """FFmpeg arguments writing raw PCM from ``frame`` (input seeking, so it starts at once) to standard output.

    ``seconds`` limits the output. With ``offset``, FFmpeg instead starts reading the file at that byte, the start
    of a packet from a ``SeekIndex``, and ``frame`` is not used. FFmpeg's fast seek (``-fflags +fastseek``) is not
    used: in a variable bit rate MP3 it seeks by the Xing table or the bit rate and can land minutes away from the
    time, and in the other supported formats it changed neither the output nor the time taken.
    """
    if offset is not None:
        seek = ['-skip_initial_bytes', str(offset)]
    else:
        seek = ['-ss', f'{frame / layout.rate:.6f}'] if frame else []
    return [
        tools.ffmpeg,
        '-nostdin',
        '-hide_banner',
        '-loglevel',
        'error',
        *source[:-2],
        *seek,
        *source[-2:],
        *(['-t', f'{seconds:.6f}'] if seconds else []),
        '-map',
        '0:a:0',
        '-vn',
        '-sn',
        '-dn',
        '-ac',
        str(channels or layout.channels),
        '-ar',
        str(rate or layout.rate),
        '-c:a',
        'pcm_s16le',
        '-f',
        's16le',
        'pipe:1',
    ]


class Pipe:
    """One FFmpeg process. A thread moves its output into a small queue, so a read can give up in time."""

    def __init__(self, command, keep, spawn=None):
        self.process = (spawn or globals()['spawn'])(command, keep)
        self.chunks = Queue(maxsize=16)
        self.buffer = bytearray()
        self.ended = False
        self.stopping = Event()
        Thread(target=self.pump, daemon=True).start()

    def pump(self):
        output = self.process.stdout
        try:
            while not self.stopping.is_set():
                chunk = output.read1(CHUNK)
                if not chunk:
                    break
                self.deliver(chunk)
        except (OSError, ValueError):
            pass
        finally:
            self.deliver(None)
            try:
                output.close()
            except OSError:
                pass

    def deliver(self, item):
        while not self.stopping.is_set():
            try:
                self.chunks.put(item, timeout=0.25)
                return
            except Full:
                pass

    def read(self, count, deadline=None, *, wanted=None):
        """Up to ``count`` bytes; fewer only when the process ended, stalled, passed the deadline or was closed."""
        idle_since = time.monotonic()
        while len(self.buffer) < count and not self.ended:
            now = time.monotonic()
            end = idle_since + STALL_TIMEOUT if deadline is None else min(idle_since + STALL_TIMEOUT, deadline)
            if now >= end or (wanted and not wanted()) or (self.stopping.is_set() and self.chunks.empty()):
                self.close()
                self.ended = True
                break
            try:
                chunk = self.chunks.get(timeout=min(0.25, end - now))
            except Empty:
                continue
            idle_since = time.monotonic()
            if chunk is None:
                self.ended = True
            else:
                self.buffer += chunk
        data = bytes(self.buffer[:count])
        del self.buffer[:count]
        return data

    def skip(self, count, deadline=None):
        """Drop ``count`` bytes, a few chunks at a time; returns how many were dropped."""
        dropped = 0
        while dropped < count:
            data = self.read(min(4 * CHUNK, count - dropped), deadline)
            if not data:
                break
            dropped += len(data)
        return dropped

    def close(self):
        self.stopping.set()
        stop(self.process)


class DecodedView:
    """A read-only, seekable WAV file of FFmpeg's output, with the exact length announced in its header.

    ``source`` gives the input options before each process starts. A seek only
    records the position; the next read starts FFmpeg at that frame when the
    running process is elsewhere. Without an exact seek (``seeks=False``), FFmpeg
    starts at the beginning and the audio before the position is dropped.

    ``check``, when given, runs once each process has written its first output
    (FFmpeg has opened its input by then) and raises OSError when the file is no
    longer the verified one; the view then sends nothing more. ``release`` runs
    once when the view is closed.
    """

    def __init__(self, tools, layout, source, *, spawn=None, check=None, seeks=True):
        self.tools = tools
        self.layout = layout
        self.source = source
        self.spawn = spawn
        self.check = check
        self.seeks = seeks
        self.unchecked = False
        self.release = None
        self.header = wav_header(layout)
        self.size = len(self.header) + layout.frames * layout.block
        self.position = 0
        self.pipe = None
        self.pipe_position = 0
        self.closed = False
        # Held while reading; ``close`` does not wait for it, so it can end a read that waits for FFmpeg.
        self.lock = Lock()
        # Held briefly around ``pipe`` and ``closed``: a process is never started once the view is closed, and
        # ``close`` stops a process started just before it.
        self.state = Lock()

    def seekable(self):
        return True

    def tell(self):
        return self.position

    def seek(self, position, whence=0):
        self.position = max(0, (0, self.position, self.size)[whence] + position)
        return self.position

    def read(self, count=-1):
        if self.closed:
            return b''
        start = self.position
        stop = self.size if count is None or count < 0 else min(self.size, start + count)
        if stop <= start:
            return b''
        head = len(self.header)
        parts = [self.header[start:stop]] if start < head else []
        first = max(start, head)
        if stop > first:
            parts.append(self.samples(first, stop - first))
        data = b''.join(parts)
        self.position = start + len(data)
        return data

    def samples(self, offset, length):
        with self.lock:
            if self.closed:
                return b''
            if (self.pipe is None or self.pipe_position != offset) and not self.restart(offset):
                return b''
            data = self.pipe.read(length)
            if self.closed:
                # Stopped while reading, by the player or a newer stream: send nothing more, not even silence.
                return b''
            if self.unchecked:
                self.unchecked = False
                try:
                    self.check()
                except OSError:
                    self.close()
                    raise
            self.pipe_position += length
        # FFmpeg ended before the announced length: the rest is silence.
        return data + b'\0' * (length - len(data))

    def restart(self, offset):
        """Start FFmpeg at ``offset``; False when the view was closed, and then no process starts."""
        self.stop()
        head, block = len(self.header), self.layout.block
        frame = (offset - head) // block if self.seeks else 0
        arguments, keep = self.source()
        with self.state:
            if self.closed:
                return False
            self.pipe = Pipe(decode_command(self.tools, arguments, self.layout, frame), keep, self.spawn)
        self.unchecked = self.check is not None
        self.pipe_position = head + frame * block
        skip = offset - self.pipe_position
        if skip:
            self.pipe.skip(skip)
            # Output that ended early leaves the rest silent, at the requested position.
            self.pipe_position = offset
        return True

    def stop(self):
        with self.state:
            pipe, self.pipe = self.pipe, None
        if pipe:
            pipe.close()

    def close(self):
        with self.state:
            self.closed = True
            pipe = self.pipe
            release, self.release = self.release, None
        if pipe:
            pipe.close()
        # Only now is every process of this view stopped: give its slots back, once.
        if release:
            release()


def waveform(tools, layout, source, *, check=None, wanted=None):
    """Levels for the waveform from mono PCM at a low rate; [] when FFmpeg is too slow or fails.

    A file up to ``ORDERED_SECONDS`` long is decoded in order; a longer one is sampled. ``wanted``, when given,
    returns False once nobody waits for the levels (the preview was closed, expired or replaced): FFmpeg is then
    stopped, within ``WANTED_INTERVAL`` for a file decoded in order and after the current window for a sampled
    one, and the result is [], so its process slot is free for playback.
    """
    from preview_waveform import levels

    if layout.frames / layout.rate > ORDERED_SECONDS:
        return sampled_waveform(tools, layout, source, check=check, wanted=wanted)
    count = round(layout.frames / layout.rate * WAVEFORM_RATE)
    if count <= 0:
        return []
    arguments, keep = source()
    deadline = time.monotonic() + WAVEFORM_TIMEOUT
    pipe = Pipe(decode_command(tools, arguments, layout, 0, channels=1, rate=WAVEFORM_RATE), keep)
    position = 0
    late = False
    asked = time.monotonic()

    unchecked = check is not None

    def read(first, size):
        nonlocal position, late, unchecked, asked
        if wanted and not late and time.monotonic() - asked >= WANTED_INTERVAL:
            asked = time.monotonic()
            if not wanted():
                # Given up like a late result: FFmpeg stops now and the remaining reads are empty.
                late = True
                pipe.close()
        if late:
            return b''
        if first > position:
            position += pipe.skip((first - position) * 2, deadline) // 2
        data = pipe.read(size * 2, deadline) if position == first else b''
        position += len(data) // 2
        late = late or time.monotonic() >= deadline
        if unchecked:
            # FFmpeg has opened its input once it writes: only now does a check of the file mean anything.
            unchecked = False
            check()
        return data

    try:
        peaks = levels(read, count, 1, 2)
    finally:
        pipe.close()
    return [] if late else peaks


def sampled_waveform(tools, layout, source, *, check=None, wanted=None):
    """One level for each of ``SAMPLES`` short windows at evenly spaced times, decoded one after another.

    [] when the windows take longer than ``WAVEFORM_TIMEOUT`` together, one gives no audio, or ``wanted`` returns
    False before a window. A layout with a ``SeekIndex`` starts each window at a packet's byte position, at least
    ``INDEX_LEAD`` seconds early, and drops the audio before the window; otherwise FFmpeg seeks to the time.
    """
    from preview_waveform import squared_amplitudes

    seconds = layout.frames / layout.rate
    size = SAMPLE_SECONDS * WAVEFORM_RATE * 2
    index = getattr(layout, 'index', None)
    deadline = time.monotonic() + WAVEFORM_TIMEOUT
    result = []
    for window in range(SAMPLES):
        if wanted and not wanted():
            return []
        start = seconds * (window + 0.5) / SAMPLES - SAMPLE_SECONDS / 2
        packet = index.before(start - INDEX_LEAD) if index else None
        arguments, keep = source()
        if packet:
            lead = round((start - packet[0]) * WAVEFORM_RATE)
            command = decode_command(
                tools,
                arguments,
                layout,
                0,
                channels=1,
                rate=WAVEFORM_RATE,
                seconds=lead / WAVEFORM_RATE + SAMPLE_SECONDS,
                offset=packet[1],
            )
        else:
            lead = 0
            command = decode_command(
                tools,
                arguments,
                layout,
                max(0, round(start * layout.rate)),
                channels=1,
                rate=WAVEFORM_RATE,
                seconds=SAMPLE_SECONDS,
            )
        pipe = Pipe(command, keep)
        try:
            skipped = pipe.skip(lead * 2, deadline)
            data = pipe.read(size, deadline) if skipped == lead * 2 else b''
        finally:
            pipe.close()
        if check and window == 0:
            # FFmpeg has opened its input once it writes: only now does a check of the file mean anything.
            check()
        if time.monotonic() >= deadline or len(data) < 2:
            return []
        power, count = squared_amplitudes(data, 2)
        result.append((power / count) ** 0.5)
    peak = max(result)
    return [round(level / peak, 4) for level in result] if peak else result

"""Small, sampled PCM waveforms for the active local audition."""
from collections import OrderedDict
from os import fstat
import struct
from threading import Lock
import wave

from flask import jsonify
import numpy as np

from playback_preview import file_fingerprint
from preview_formats import AIFF_SUFFIXES, WavView, aiff_layout


BARS = 180
WINDOW_FRAMES = 256
WINDOWS_PER_BAR = 3
CACHE_LIMIT = 32


def squared_amplitudes(data, width, floating=False):
    data = data[:len(data) - len(data) % width]
    if floating:
        with np.errstate(invalid='ignore'):
            samples = np.nan_to_num(np.frombuffer(data, dtype='<f4').astype(np.float64), nan=0, posinf=0, neginf=0)
    elif width == 1:
        samples = np.frombuffer(data, dtype=np.uint8).astype(np.float64) - 128
    elif width == 3:
        parts = np.frombuffer(data, dtype=np.uint8).reshape(-1, 3).astype(np.int32)
        values = parts[:, 0] | (parts[:, 1] << 8) | (parts[:, 2] << 16)
        samples = ((values ^ 0x800000) - 0x800000).astype(np.float64)
    else:
        samples = np.frombuffer(data, dtype='<i' + str(width)).astype(np.float64)
    return float(np.dot(samples, samples)), len(samples)


def levels(read, count, channels, width, floating=False):
    if not count or not 1 <= channels <= 8 or width not in (1, 2, 3, 4):
        return []
    bars = min(BARS, count)
    result = []
    for index in range(bars):
        start, end = count * index // bars, count * (index + 1) // bars
        span = end - start
        energy = 0.0
        samples = 0
        # Read evenly spaced small windows for long tracks, keeping the
        # total read independent of duration even for multichannel WAV.
        windows = 1 if span <= WINDOW_FRAMES else WINDOWS_PER_BAR
        for window in range(windows):
            first = start + span * window // windows
            last = start + span * (window + 1) // windows
            size = min(last - first, WINDOW_FRAMES)
            power, read_count = squared_amplitudes(read(first + (last - first - size) // 2, size), width, floating)
            energy += power
            samples += read_count
        result.append((energy / samples) ** 0.5 if samples else 0.0)
    peak = max(result, default=0)
    return [round(level / peak, 4) for level in result] if peak else result


def waveform(stream):
    with wave.open(stream, 'rb') as reader:
        def read(first, size):
            reader.setpos(first)
            return reader.readframes(size)

        return levels(read, reader.getnframes(), reader.getnchannels(), reader.getsampwidth())


def aiff_waveform(stream, size):
    """Sample uncompressed AIFF through the same WAV view the player streams."""
    layout = aiff_layout(stream, size)
    if layout is None:
        return []
    view = WavView(stream, layout)

    def read(first, count):
        view.seek(len(view.header) + first * layout.block)
        return view.read(count * layout.block)

    return levels(read, layout.frames, layout.channels, layout.width, layout.floating)


def register_waveform(app, open_file, open_decoded=None):
    cache = OrderedDict()
    lock = Lock()

    def cached(key):
        with lock:
            if key in cache:
                cache.move_to_end(key)
                return cache[key]
        return []

    def keep(key, peaks):
        with lock:
            cache[key] = peaks
            cache.move_to_end(key)
            if len(cache) > CACHE_LIMIT:
                cache.popitem(last=False)

    if open_decoded:
        @app.get('/api/playback/preview/<identity>/decoded/waveform')
        def decoded_preview_waveform(identity):
            """Levels of FFmpeg's decoded audio, for a file the page does not measure itself."""
            with open_decoded(identity) as (tools, layout, source, check, wanted, stream, stat, slot):
                key = ('decoded', *file_fingerprint(stat))
                peaks = cached(key)
                if not peaks:
                    from ffmpeg_decoder import waveform as decoded_waveform
                    with slot():
                        try:
                            peaks = decoded_waveform(tools, layout, source, check=check, wanted=wanted)
                            if file_fingerprint(fstat(stream.fileno())) != key[1:]:
                                peaks = []
                        except OSError:
                            peaks = []
                    if peaks and stat.st_ino:
                        keep(key, peaks)
            return jsonify(peaks=peaks)

    @app.get('/api/playback/preview/<identity>/waveform')
    def preview_waveform(identity):
        with open_file(identity) as (stream, filename, stat):
            peaks = []
            suffix = filename.lower().rpartition('.')[2]
            if suffix in ('wav', 'wave') or '.' + suffix in AIFF_SUFFIXES:
                key = file_fingerprint(stat)
                with lock:
                    if key in cache:
                        peaks = cache[key]
                        cache.move_to_end(key)
                if not peaks:
                    try:
                        peaks = waveform(stream) if suffix.startswith('wav') else aiff_waveform(stream, stat.st_size)
                        if file_fingerprint(fstat(stream.fileno())) != key:
                            peaks = []
                    except (ArithmeticError, EOFError, OSError, ValueError, struct.error, wave.Error):
                        peaks = []
                    if peaks and stat.st_ino:
                        with lock:
                            cache[key] = peaks
                            cache.move_to_end(key)
                            if len(cache) > CACHE_LIMIT:
                                cache.popitem(last=False)
        return jsonify(peaks=peaks)

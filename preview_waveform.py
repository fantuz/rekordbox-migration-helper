"""Small, sampled PCM waveforms for the active local audition."""
from collections import OrderedDict
from os import fstat
import struct
from threading import Lock
import wave

from flask import jsonify
import numpy as np

from playback_preview import file_fingerprint


BARS = 180
WINDOW_FRAMES = 256
WINDOWS_PER_BAR = 3
CACHE_LIMIT = 32


def squared_amplitudes(data, width):
    data = data[:len(data) - len(data) % width]
    if width == 1:
        samples = np.frombuffer(data, dtype=np.uint8).astype(np.float64) - 128
    elif width == 3:
        parts = np.frombuffer(data, dtype=np.uint8).reshape(-1, 3).astype(np.int32)
        values = parts[:, 0] | (parts[:, 1] << 8) | (parts[:, 2] << 16)
        samples = ((values ^ 0x800000) - 0x800000).astype(np.float64)
    else:
        samples = np.frombuffer(data, dtype='<i' + str(width)).astype(np.float64)
    return float(np.dot(samples, samples)), len(samples)


def waveform(stream):
    with wave.open(stream, 'rb') as reader:
        count = reader.getnframes()
        width = reader.getsampwidth()
        if not count or not 1 <= reader.getnchannels() <= 8 or width not in (1, 2, 3, 4):
            return []
        bars = min(BARS, count)
        levels = []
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
                reader.setpos(first + (last - first - size) // 2)
                power, read_count = squared_amplitudes(reader.readframes(size), width)
                energy += power
                samples += read_count
            levels.append((energy / samples) ** 0.5 if samples else 0.0)
    peak = max(levels, default=0)
    return [round(level / peak, 4) for level in levels] if peak else levels


def register_waveform(app, open_file):
    cache = OrderedDict()
    lock = Lock()

    @app.get('/api/playback/preview/<identity>/waveform')
    def preview_waveform(identity):
        with open_file(identity) as (stream, filename, stat):
            peaks = []
            if filename.lower().endswith(('.wav', '.wave')):
                key = file_fingerprint(stat)
                with lock:
                    if key in cache:
                        peaks = cache[key]
                        cache.move_to_end(key)
                if not peaks:
                    try:
                        peaks = waveform(stream)
                        if file_fingerprint(fstat(stream.fileno())) != key:
                            peaks = []
                    except (EOFError, OSError, ValueError, struct.error, wave.Error):
                        peaks = []
                    if peaks and stat.st_ino:
                        with lock:
                            cache[key] = peaks
                            cache.move_to_end(key)
                            if len(cache) > CACHE_LIMIT:
                                cache.popitem(last=False)
        return jsonify(peaks=peaks)

# Vendored from fantuz/rekordbox-beatgrid-reconstruction, features.py at commit
# 6d179fcfdd0f3fd9fe04f78cca8f2c28102d5bdb. MIT License, Copyright (c) 2026 Jens Berlips.
# The logarithmic filterbank below is a port of madmom's LogarithmicFilterbank
# (madmom/audio/filters.py), BSD-3-Clause, Copyright (c) 2012-2014 Department of
# Computational Perception, Johannes Kepler University, Linz, Austria and Austrian
# Research Institute for Artificial Intelligence (OFAI), Vienna, Austria.
# Both notices are in THIRD-PARTY-NOTICES.txt and packaging/vendored-licenses/.
"""Pre-processing used by the madmom downbeat models.

This is the feature chain of madmom's RNNDownBeatProcessor, re-implemented in
numpy.

  audio 44.1 kHz mono
    -> STFT, frame sizes 1024/2048/4096, hop 441 (100 fps), periodic Hann,
       zero padded at the end, Nyquist bin dropped
    -> logarithmic filterbank (3/6/12 bands per octave, 30..17000 Hz)
    -> log10(magnitude + 1)
    -> positive temporal difference (diff_frames 1/1/2) stacked beside the spec
    -> concatenate the three resolutions: 2 * (21 + 45 + 91) = 314 features

Changes from the source: Workbench decodes audio with its own FFmpeg module, so
``load_audio`` is left out. The source read the three filterbanks from a model
data file; here ``filterbanks`` computes them, with madmom's algorithm, so no
model data is needed for them. The layout follows ``ruff format``.
"""

from __future__ import annotations

from functools import lru_cache

import numpy as np

SAMPLE_RATE = 44100
FPS = 100
HOP = SAMPLE_RATE // FPS  # 441
FRAME_SIZES = (1024, 2048, 4096)
# Number of frames between the current frame and the one the difference is
# calculated against, derived from diff_ratio=0.5 and a Hann window.
DIFF_FRAMES = {1024: 1, 2048: 1, 4096: 2}
# madmom's RNNDownBeatProcessor: bands per octave for each frame size.
BANDS_PER_OCTAVE = {1024: 3, 2048: 6, 4096: 12}
FMIN = 30.0
FMAX = 17000.0
A4 = 440.0


def stft_magnitude(signal: np.ndarray, frame_size: int) -> np.ndarray:
    """tf.signal.stft(frame_length=frame_size, frame_step=441, pad_end=True)
    followed by abs(); the Nyquist bin is dropped (as in madmom)."""
    # STFTLayer pads half a window at both ends so that frame 0 is centred on
    # sample 0 (madmom's default framing), then tf.signal.stft pads the end.
    half = frame_size // 2
    centred = np.zeros(len(signal) + 2 * half, dtype=np.float32)
    centred[half : half + len(signal)] = signal
    count = int(np.ceil((len(centred) - frame_size) / HOP)) + 1
    padded = np.zeros((count - 1) * HOP + frame_size, dtype=np.float32)
    padded[: len(centred)] = centred
    frames = np.lib.stride_tricks.as_strided(
        padded,
        shape=(count, frame_size),
        strides=(HOP * padded.itemsize, padded.itemsize),
        writeable=False,
    )
    # periodic Hann window, as used by tf.signal.hann_window (Keras default)
    window = 0.5 - 0.5 * np.cos(2 * np.pi * np.arange(frame_size) / frame_size)
    # Bound float64 window products and complex spectra independently of length.
    result = np.empty((count, frame_size // 2), dtype=np.float32)
    for start in range(0, count, 128):
        spectrum = np.fft.rfft(frames[start : start + 128] * window, axis=1)
        result[start : start + 128] = np.abs(spectrum[:, : frame_size // 2])
    return result


def spec_diff(spec: np.ndarray, diff_frames: int) -> np.ndarray:
    """Log spectrogram plus its positive first difference.

    Equivalent to madmom's SpectrogramDifferenceProcessor(diff_ratio=0.5,
    positive_diffs=True, stack_diffs=np.hstack): the first `diff_frames`
    differences are 0.
    """
    diff = np.zeros_like(spec)
    diff[diff_frames:] = spec[diff_frames:] - spec[:-diff_frames]
    np.maximum(diff, 0, out=diff)
    return np.hstack((spec, diff))


def features(signal: np.ndarray, filterbanks: dict[str, np.ndarray]) -> np.ndarray:
    """Return the (num_frames, 314) input of the beat/downbeat network."""
    parts = []
    for frame_size in FRAME_SIZES:
        magnitude = stft_magnitude(signal, frame_size)
        filtered = magnitude @ filterbanks[f'fb{frame_size}']
        del magnitude
        log_spec = np.log10(filtered + 1.0).astype(np.float32)
        parts.append(spec_diff(log_spec, DIFF_FRAMES[frame_size]))
    return np.hstack(parts)


def log_frequencies(bands_per_octave: int, fmin: float, fmax: float, fref: float = A4) -> np.ndarray:
    """madmom.audio.filters.log_frequencies."""
    left = np.floor(np.log2(float(fmin) / fref) * bands_per_octave)
    right = np.ceil(np.log2(float(fmax) / fref) * bands_per_octave)
    frequencies = fref * 2.0 ** (np.arange(left, right) / float(bands_per_octave))
    frequencies = frequencies[np.searchsorted(frequencies, fmin) :]
    return frequencies[: np.searchsorted(frequencies, fmax, 'right')]


def frequencies_to_bins(frequencies: np.ndarray, bin_frequencies: np.ndarray) -> np.ndarray:
    """madmom.audio.filters.frequencies2bins with unique_bins=True."""
    indices = bin_frequencies.searchsorted(frequencies)
    indices = np.clip(indices, 1, len(bin_frequencies) - 1)
    left = bin_frequencies[indices - 1]
    right = bin_frequencies[indices]
    indices -= frequencies - left < right - frequencies
    return np.unique(indices)


def filter_bins(frame_size: int) -> np.ndarray:
    """The FFT bins that start, centre and end the triangular filters of one frame size."""
    count = frame_size // 2
    bin_frequencies = np.fft.fftfreq(count * 2, 1.0 / SAMPLE_RATE)[:count]
    return frequencies_to_bins(log_frequencies(BANDS_PER_OCTAVE[frame_size], FMIN, FMAX), bin_frequencies)


def log_filterbank(frame_size: int) -> np.ndarray:
    """madmom's LogarithmicFilterbank(norm_filters=True, unique_filters=True) for one frame size."""
    bins = filter_bins(frame_size)
    bank = np.zeros((frame_size // 2, len(bins) - 2), dtype=np.float32)
    for band in range(len(bins) - 2):
        start, centre, stop = (int(value) for value in bins[band : band + 3])
        if stop - start < 2:
            centre, stop = start, start + 1
        rising, width = centre - start, stop - start
        triangle = np.zeros(width)
        triangle[:rising] = np.linspace(0, 1, rising, endpoint=False)
        triangle[rising:] = np.linspace(1, 0, width - rising, endpoint=False)
        triangle /= np.sum(triangle)
        column = bank[start:stop, band]
        np.maximum(triangle[: len(column)].astype(np.float32), column, out=column)
    return bank


@lru_cache(maxsize=1)
def filterbanks() -> dict[str, np.ndarray]:
    """The three filterbanks, computed once and kept read-only."""
    banks = {}
    for frame_size in FRAME_SIZES:
        bank = log_filterbank(frame_size)
        bank.setflags(write=False)
        banks[f'fb{frame_size}'] = bank
    return banks

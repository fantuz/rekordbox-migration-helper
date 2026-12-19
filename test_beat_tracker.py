"""The vendored beat tracker: features, network and DBN decoder, with synthetic weights only."""

import unittest

import numpy as np

import beat_features
import beat_hmm
import beat_network

# The unique FFT bins of madmom's LogarithmicFilterbank (3, 6 and 12 bands per octave, 30 to 17,000 Hz,
# normalised, unique filters) at 44.1 kHz. They fix every triangle of the matrices. The computed matrices
# were checked against models/filterbanks.npz of fantuz/rekordbox-beatgrid-reconstruction at
# 6d179fcfdd0f3fd9fe04f78cca8f2c28102d5bdb: largest difference 1.5e-8, float32 rounding.
REFERENCE_BINS = {
    1024: [1, 2, 3, 4, 5, 6, 8, 10, 13, 16, 20, 26, 32, 41, 51, 65, 82, 103, 130, 163, 206, 259, 327],
    2048: [
        1,
        2,
        3,
        4,
        5,
        6,
        7,
        8,
        9,
        10,
        11,
        13,
        14,
        16,
        18,
        20,
        23,
        26,
        29,
        32,
        36,
        41,
        46,
        51,
        58,
        65,
        73,
        82,
        92,
        103,
        116,
        130,
        146,
        163,
        183,
        206,
        231,
        259,
        291,
        327,
        367,
        412,
        462,
        519,
        583,
        654,
        734,
    ],
    4096: [
        3,
        4,
        5,
        6,
        7,
        8,
        9,
        10,
        11,
        12,
        13,
        14,
        15,
        16,
        17,
        18,
        19,
        20,
        22,
        23,
        24,
        26,
        27,
        29,
        31,
        32,
        34,
        36,
        39,
        41,
        43,
        46,
        49,
        51,
        55,
        58,
        61,
        65,
        69,
        73,
        77,
        82,
        87,
        92,
        97,
        103,
        109,
        116,
        122,
        130,
        137,
        146,
        154,
        163,
        173,
        183,
        194,
        206,
        218,
        231,
        245,
        259,
        275,
        291,
        309,
        327,
        346,
        367,
        389,
        412,
        436,
        462,
        490,
        519,
        550,
        583,
        617,
        654,
        693,
        734,
        778,
        824,
        873,
        925,
        980,
        1038,
        1100,
        1165,
        1234,
        1308,
        1386,
        1468,
        1555,
    ],
}


def synthetic_weights(seed=7, scale=0.2):
    """Random weights with the shapes of the madmom downbeat BLSTM; not a trained model."""
    rng = np.random.default_rng(seed)
    weights = {}
    for layer, inputs in zip(beat_network.LAYERS, (beat_network.FEATURES, 50, 50)):
        for direction in ('forward', 'backward'):
            base = f'bidirectional_{layer}/{direction}_rnn_{layer}/peephole_lstm_cell_{layer}'
            weights[base + '/kernel'] = rng.normal(0, scale, (inputs, 100)).astype(np.float32)
            weights[base + '/recurrent_kernel'] = rng.normal(0, scale, (25, 100)).astype(np.float32)
            weights[base + '/bias'] = rng.normal(0, scale, 100).astype(np.float32)
            for gate in ('input', 'forget', 'output'):
                weights[f'{base}/{gate}_gate_peephole_weights'] = rng.normal(0, scale, 25).astype(np.float32)
    weights['dense_7/kernel'] = rng.normal(0, scale, (50, 3)).astype(np.float32)
    weights['dense_7/bias'] = rng.normal(0, scale, 3).astype(np.float32)
    return weights


def reference_lstm(x, cell):
    """network.py's original per-gate recursion, kept here to prove the vendored loop unchanged."""
    kernel, recurrent, bias = cell['kernel'], cell['recurrent_kernel'], cell['bias']
    hidden = recurrent.shape[0]
    projected = x @ kernel + bias
    h = np.zeros(hidden, dtype=np.float32)
    c = np.zeros(hidden, dtype=np.float32)
    out = np.empty((x.shape[0], hidden), dtype=np.float32)
    for t in range(x.shape[0]):
        p = projected[t]
        i = beat_network.sigmoid(p[:hidden] + h @ recurrent[:, :hidden] + cell['input_gate_peephole_weights'] * c)
        f = beat_network.sigmoid(
            p[hidden : 2 * hidden] + h @ recurrent[:, hidden : 2 * hidden] + cell['forget_gate_peephole_weights'] * c
        )
        g = np.tanh(p[2 * hidden : 3 * hidden] + h @ recurrent[:, 2 * hidden : 3 * hidden])
        c = g * i + c * f
        o = beat_network.sigmoid(
            p[3 * hidden :] + h @ recurrent[:, 3 * hidden :] + cell['output_gate_peephole_weights'] * c
        )
        h = np.tanh(c) * o
        out[t] = h
    return out


class FilterbankTests(unittest.TestCase):
    def test_filterbanks_are_computed_from_code_and_match_the_reference_layout(self):
        banks = beat_features.filterbanks()
        self.assertEqual(
            {key: value.shape for key, value in banks.items()},
            {'fb1024': (512, 21), 'fb2048': (1024, 45), 'fb4096': (2048, 91)},
        )
        for size, bins in REFERENCE_BINS.items():
            with self.subTest(frame_size=size):
                self.assertEqual(beat_features.filter_bins(size).tolist(), bins)
                matrix = banks[f'fb{size}']
                self.assertEqual(matrix.dtype, np.float32)
                np.testing.assert_allclose(matrix.sum(axis=0), 1.0, rtol=1e-5)
                for band, (start, stop) in enumerate(zip(bins, bins[2:])):
                    rows = np.flatnonzero(matrix[:, band])
                    # A one-bin band keeps its single bin; others are triangles inside [start, stop).
                    self.assertGreaterEqual(rows.min(), start)
                    self.assertLess(rows.max(), max(stop, start + 1))

    def test_filterbanks_are_cached_and_read_only(self):
        first = beat_features.filterbanks()
        self.assertIs(first, beat_features.filterbanks())
        with self.assertRaises(ValueError):
            first['fb1024'][0, 0] = 1


class FeatureTests(unittest.TestCase):
    def test_one_minute_of_audio_gives_314_features_at_100_frames_a_second(self):
        t = np.arange(beat_features.SAMPLE_RATE * 2) / beat_features.SAMPLE_RATE
        signal = (0.3 * np.sin(2 * np.pi * 220 * t)).astype(np.float32)
        result = beat_features.features(signal, beat_features.filterbanks())
        self.assertEqual(result.shape, (201, 314))
        self.assertEqual(result.dtype, np.float32)
        self.assertTrue(np.isfinite(result).all())
        # The difference halves are positive by construction.
        self.assertGreaterEqual(result[:, 21:42].min(), 0)

    def test_silence_gives_zero_features(self):
        result = beat_features.features(np.zeros(4410, np.float32), beat_features.filterbanks())
        self.assertFalse(result.any())


class NetworkTests(unittest.TestCase):
    def test_batched_recursion_equals_the_per_gate_original(self):
        weights = synthetic_weights()
        rng = np.random.default_rng(3)
        x = rng.normal(0, 1, (40, beat_network.FEATURES)).astype(np.float32)
        base = 'bidirectional_21/forward_rnn_21/peephole_lstm_cell_21/'
        cell = {key[len(base) :]: value for key, value in weights.items() if key.startswith(base)}
        np.testing.assert_allclose(beat_network.lstm_forward(x, cell), reference_lstm(x, cell), atol=2e-6)

    def test_activations_are_a_softmax_and_folds_are_averaged(self):
        rng = np.random.default_rng(5)
        x = rng.normal(0, 1, (30, beat_network.FEATURES)).astype(np.float32)
        one, two = synthetic_weights(1), synthetic_weights(2)
        first = beat_network.activations(x, one)
        self.assertEqual(first.shape, (30, 3))
        np.testing.assert_allclose(first.sum(axis=1), 1.0, rtol=1e-5)
        averaged = beat_network.ensemble_activations(x, [one, two])
        np.testing.assert_allclose(averaged, (first + beat_network.activations(x, two)) / 2, atol=1e-6)

    def test_weights_with_a_wrong_shape_are_refused(self):
        weights = synthetic_weights()
        weights['dense_7/kernel'] = np.zeros((50, 4), np.float32)
        with self.assertRaisesRegex(ValueError, 'dense_7/kernel'):
            beat_network.check_weights(weights)
        del weights['dense_7/kernel']
        with self.assertRaisesRegex(ValueError, 'dense_7/kernel'):
            beat_network.check_weights(weights)


class DownbeatTrackingTests(unittest.TestCase):
    def activations_at(self, bpm, seconds=20, first=0.5):
        frames = int(seconds * beat_hmm.FPS)
        act = np.full((frames, 2), 0.01, dtype=np.float32)
        period = 60 / bpm
        for index, time in enumerate(np.arange(first, seconds - 0.1, period)):
            frame = int(round(time * beat_hmm.FPS))
            act[frame, 1 if index % 4 == 0 else 0] = 0.9
        return act

    def test_regular_activations_give_beats_at_their_tempo_and_downbeats_every_four(self):
        beats = beat_hmm.downbeat_tracking(self.activations_at(120))
        times, numbers = beats[:, 0], beats[:, 1]
        self.assertGreater(len(times), 30)
        np.testing.assert_allclose(np.median(np.diff(times)), 0.5, atol=0.011)
        np.testing.assert_allclose(times[0], 0.5, atol=0.011)
        downbeats = times[numbers == 1]
        np.testing.assert_allclose(np.diff(downbeats), 2.0, atol=0.03)

    def test_no_activation_above_the_threshold_gives_no_beats(self):
        self.assertEqual(beat_hmm.downbeat_tracking(np.full((500, 2), 0.01, np.float32)).shape, (0, 2))

    def test_invalid_activations_are_refused(self):
        with self.assertRaises(ValueError):
            beat_hmm.downbeat_tracking(np.zeros((10, 3), np.float32))
        bad = self.activations_at(120)
        bad[3, 0] = np.nan
        with self.assertRaises(ValueError):
            beat_hmm.downbeat_tracking(bad)


if __name__ == '__main__':
    unittest.main()

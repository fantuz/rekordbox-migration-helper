"""Check sampled waveform levels using synthetic PCM fixtures."""
from io import BytesIO
import struct
import unittest
import warnings
import wave

from preview_waveform import aiff_waveform, waveform
from test_preview_formats import aiff


def pcm_file(width, frames):
    stream = BytesIO()
    with wave.open(stream, 'wb') as output:
        output.setparams((1, width, 8000, 0, 'NONE', 'not compressed'))
        output.writeframes(frames)
    stream.seek(0)
    return stream


class PreviewWaveformTests(unittest.TestCase):
    def test_decoded_levels_follow_amplitude_changes(self):
        quiet = struct.pack('<hh', -1000, 1000) * 360
        loud = struct.pack('<hh', -4000, 4000) * 360
        result = waveform(pcm_file(2, quiet + loud))

        self.assertEqual(len(result), 180)
        self.assertEqual(result[:90], [0.25] * 90)
        self.assertEqual(result[90:], [1.0] * 90)

    def test_unsigned_silence_and_signed_24_bit_samples(self):
        self.assertEqual(waveform(pcm_file(1, bytes([128]) * 180)), [0.0] * 180)
        quiet = (-1000).to_bytes(3, 'little', signed=True) * 180
        loud = (2000).to_bytes(3, 'little', signed=True) * 180
        self.assertEqual(waveform(pcm_file(3, quiet + loud)), [0.5] * 90 + [1.0] * 90)

    def test_aiff_levels_match_the_same_wav_samples(self):
        values = [-1000, 1000] * 360 + [-4000, 4000] * 360
        expected = waveform(pcm_file(2, struct.pack('<1440h', *values)))
        stereo = aiff(struct.pack('>1440h', *values), 2, 16, 720)
        self.assertEqual(expected, [0.25] * 90 + [1.0] * 90)
        self.assertEqual(aiff_waveform(BytesIO(stereo), len(stereo)), expected)
        wide = aiff(b''.join(value.to_bytes(3, 'big', signed=True) for value in values), 1, 24, 1440)
        self.assertEqual(aiff_waveform(BytesIO(wide), len(wide)), expected)
        floating = aiff(struct.pack('>1440f', *(value / 8000 for value in values)), 1, 32, 1440, compression=b'fl32')
        self.assertEqual(aiff_waveform(BytesIO(floating), len(floating)), expected)
        nan = aiff(struct.pack('>2f', float('nan'), 0.5), 1, 32, 2, compression=b'fl32')
        self.assertEqual(aiff_waveform(BytesIO(nan), len(nan)), [0.0, 1.0])
        signalling = aiff(bytes.fromhex('7fa00000') + struct.pack('>f', 0.5), 1, 32, 2, compression=b'fl32')
        with warnings.catch_warnings():
            warnings.simplefilter('error')
            self.assertEqual(aiff_waveform(BytesIO(signalling), len(signalling)), [0.0, 1.0])
        self.assertEqual(aiff_waveform(BytesIO(b'FORM'), 4), [])
        rate = stereo.index(b'COMM') + 16
        huge = stereo[:rate] + bytes.fromhex('7ffeffffffffffffffff') + stereo[rate + 10 :]
        self.assertEqual(aiff_waveform(BytesIO(huge), len(huge)), [])

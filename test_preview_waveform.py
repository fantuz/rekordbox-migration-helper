"""Check sampled waveform levels using synthetic PCM fixtures."""
from io import BytesIO
import struct
import unittest
import wave

from preview_waveform import waveform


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

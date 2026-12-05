"""AIFF previews are served as WAV, and MP4/ASF codecs are named, from bounded reads of synthetic files."""

from io import BytesIO
import struct
import unittest
import wave

from preview_formats import MAX_BOXES, WavView, aiff_layout, inspect, mp4_codec


def extended(rate):
    """An 80-bit IEEE extended sample rate, as AIFF stores it."""
    exponent = rate.bit_length() - 1
    return struct.pack('>HQ', 16383 + exponent, rate << (63 - exponent))


def chunk(kind, body):
    return kind + struct.pack('>I', len(body)) + body + b'\0' * (len(body) & 1)


def aiff(samples, channels, bits, frames, *, rate=8000, compression=None, offset=0, before=(), sound_first=False):
    comm = struct.pack('>hIh', channels, frames, bits) + extended(rate)
    if compression:
        comm += compression + b'\x0dnot important'
    sound = struct.pack('>II', offset, 0) + b'\xee' * offset + samples
    parts = [chunk(b'COMM', comm), chunk(b'SSND', sound)]
    if sound_first:
        parts.reverse()
    body = (b'AIFC' if compression else b'AIFF') + b''.join(before) + b''.join(parts)
    return b'FORM' + struct.pack('>I', len(body)) + body


def view(data):
    stream = BytesIO(data)
    layout = aiff_layout(stream, len(data))
    return WavView(stream, layout) if layout else None


def box(kind, *children, body=b''):
    payload = body + b''.join(children)
    return struct.pack('>I', 8 + len(payload)) + kind + payload


def mp4(entry, *, before_moov=b'', video_first=False):
    def track(kind):
        stsd = box(b'stsd', body=struct.pack('>II', 0, 1) + box(kind, body=b'\0' * 28))
        return box(b'trak', box(b'tkhd', body=b'\0' * 84), box(b'mdia', box(b'minf', box(b'stbl', stsd))))

    tracks = [track(b'avc1')] if video_first else []
    return (
        box(b'ftyp', body=b'M4A \0\0\0\0')
        + before_moov
        + box(b'moov', box(b'mvhd', body=b'\0' * 100), *tracks, track(entry))
    )


class CountingStream(BytesIO):
    def __init__(self, data):
        super().__init__(data)
        self.consumed = 0

    def read(self, size=-1):
        data = super().read(size)
        self.consumed += len(data)
        return data


class AiffAsWavTests(unittest.TestCase):
    def test_big_endian_16_bit_stereo_becomes_little_endian_pcm(self):
        values = (1, -2, 300, -400, 32767, -32768)
        wav = view(aiff(struct.pack('>6h', *values), 2, 16, 3)).read()
        with wave.open(BytesIO(wav)) as reader:
            self.assertEqual(reader.getparams()[:4], (2, 2, 8000, 3))
            self.assertEqual(struct.unpack('<6h', reader.readframes(3)), values)
        self.assertEqual(wav[:4] + wav[8:16], b'RIFFWAVEfmt ')
        self.assertEqual(struct.unpack_from('<I', wav, 4)[0], len(wav) - 8)

    def test_24_bit_mono_skips_odd_chunks_and_the_sound_offset_and_pads_the_data(self):
        values = (1, -2, 8388607)
        samples = b''.join(value.to_bytes(3, 'big', signed=True) for value in values)
        data = aiff(samples, 1, 24, 3, rate=44100, offset=4, before=(chunk(b'ANNO', b'odd'),), sound_first=True)
        wav = view(data).read()
        self.assertEqual(len(wav) % 2, 0)
        self.assertEqual(wav[-1:], b'\0')
        with wave.open(BytesIO(wav)) as reader:
            self.assertEqual(reader.getparams()[:4], (1, 3, 44100, 3))
            frames = reader.readframes(3)
        self.assertEqual([int.from_bytes(frames[i : i + 3], 'little', signed=True) for i in (0, 3, 6)], list(values))

    def test_aiff_c_variants_and_signed_8_bit(self):
        little = struct.pack('<4h', 5, -6, 7, -8)
        wav = view(aiff(little, 1, 16, 4, compression=b'sowt')).read()
        self.assertEqual(wav[-8:], little)
        self.assertEqual(
            view(aiff(struct.pack('>2h', 9, -9), 1, 16, 2, compression=b'NONE')).read()[-4:], struct.pack('<2h', 9, -9)
        )
        wav = view(aiff(bytes([0x00, 0x7F, 0x80, 0xFF]), 1, 8, 4)).read()
        self.assertEqual(wav[-4:], bytes([0x80, 0xFF, 0x00, 0x7F]))

    def test_float_samples_are_ieee_float_wav(self):
        for name in (b'fl32', b'FL32'):
            wav = view(aiff(struct.pack('>2f', 0.5, -0.25), 1, 32, 2, compression=name)).read()
            self.assertEqual(struct.unpack_from('<HHIIHH', wav, 20), (3, 1, 8000, 32000, 4, 32))
            self.assertEqual(struct.unpack('<2f', wav[-8:]), (0.5, -0.25))

    def test_more_than_two_channels_use_the_extensible_format(self):
        wav = view(aiff(struct.pack('>6h', *range(6)), 6, 16, 1)).read()
        self.assertEqual(struct.unpack_from('<HH', wav, 20), (0xFFFE, 6))
        self.assertEqual(struct.unpack_from('<HHIH', wav, 36), (22, 16, 0x3F, 1))
        self.assertEqual(wav[46:60], bytes.fromhex('000000001000800000aa00389b71'))
        self.assertEqual(wav[-12:], struct.pack('<6h', *range(6)))

    def test_frames_follow_the_shorter_of_the_header_and_the_sound_data(self):
        wav = view(aiff(struct.pack('>3h', 1, 2, 3), 1, 16, 99)).read()
        self.assertEqual(wav[-6:], struct.pack('<3h', 1, 2, 3))
        self.assertEqual(struct.unpack_from('<I', wav, len(wav) - 10)[0], 6)
        # A partial frame at the end is left out.
        wav = view(aiff(struct.pack('>3h', 1, 2, 3), 2, 16, 2)).read()
        self.assertEqual(wav[-4:], struct.pack('<2h', 1, 2))

    def test_every_range_maps_to_the_same_bytes_as_the_whole_view(self):
        samples = b''.join(value.to_bytes(3, 'big', signed=True) for value in range(-7, 8))
        source = view(aiff(samples, 1, 24, 15, offset=2))
        whole = source.read()
        self.assertEqual(source.size, len(whole))
        self.assertEqual(source.read(), b'')
        for start in range(len(whole) + 2):
            for count in (1, 2, 3, 5, 44, 1000):
                source.seek(start)
                self.assertEqual(source.read(count), whole[start : start + count], (start, count))
        source.seek(-3, 2)
        self.assertEqual(source.tell(), len(whole) - 3)
        self.assertTrue(source.seekable())

    def test_malformed_or_compressed_files_are_refused(self):
        good = aiff(struct.pack('>2h', 1, 2), 1, 16, 2)
        refused = {
            'compressed': aiff(b'\0' * 34, 1, 16, 64, compression=b'ima4'),
            'not AIFF': b'RIFF' + good[4:],
            'wrong form type': good[:8] + b'WAVE' + good[12:],
            'header only': good[:12],
            'no sound chunk': good[: good.index(b'SSND')],
            'no common chunk': b'FORM\0\0\0\x1cAIFF' + chunk(b'SSND', b'\0' * 12),
            'short common chunk': b'FORM\0\0\0\x18AIFF' + chunk(b'COMM', b'\0\1\0\0\0\2\0\x10'),
            'no channels': aiff(b'\0' * 4, 0, 16, 2),
            'no frames': aiff(b'', 1, 16, 0),
            'wide samples': aiff(b'\0' * 10, 1, 40, 2),
            '16-bit float': aiff(b'\0' * 4, 1, 16, 2, compression=b'fl32'),
            'zero rate': aiff(b'\0' * 4, 1, 16, 2, rate=0),
            'missing sound data': aiff(b'\0' * 4, 1, 16, 2)[:-4],
            'offset past the data': b'FORM\0\0\0\0AIFF'
            + chunk(b'COMM', struct.pack('>hIh', 1, 2, 16) + extended(8000))
            + chunk(b'SSND', struct.pack('>II', 100, 0) + b'\0' * 4),
            'truncated chunk header': good[:-12] + b'SS',
        }
        rate = good.index(b'COMM') + 16
        refused['infinite rate'] = good[:rate] + b'\x7f\xff' + b'\0' * 8 + good[rate + 10 :]
        for raw in ('7ffeffffffffffffffff', '7ff0ffffffffffffffff', '4400ffffffffffffffff'):
            refused[f'huge rate {raw}'] = good[:rate] + bytes.fromhex(raw) + good[rate + 10 :]
        for name, data in refused.items():
            with self.subTest(name):
                self.assertIsNone(aiff_layout(BytesIO(data), len(data)))

    def test_a_long_run_of_unknown_chunks_stops_the_walk(self):
        data = aiff(struct.pack('>2h', 1, 2), 1, 16, 2, before=(chunk(b'JUNK', b''),) * 200)
        self.assertIsNone(aiff_layout(BytesIO(data), len(data)))


class CodecTests(unittest.TestCase):
    def test_mp4_sample_description_names_alac_or_aac(self):
        self.assertEqual(mp4_codec(BytesIO(mp4(b'alac')), len(mp4(b'alac'))), 'alac')
        data = mp4(b'mp4a', video_first=True)
        self.assertEqual(mp4_codec(BytesIO(data), len(data)), 'aac')
        data = mp4(b'Opus')
        self.assertIsNone(mp4_codec(BytesIO(data), len(data)))

    def test_mp4_walk_seeks_past_large_media_and_handles_64_bit_sizes(self):
        media = struct.pack('>I', 1) + b'mdat' + struct.pack('>Q', 16 + 2_000_000) + b'\0' * 2_000_000
        data = mp4(b'alac', before_moov=media)
        stream = CountingStream(data)
        self.assertEqual(mp4_codec(stream, len(data)), 'alac')
        self.assertLess(stream.consumed, 1024)

    def test_malformed_mp4_boxes_are_refused(self):
        endless = box(b'free') * (MAX_BOXES + 1) + mp4(b'alac')
        broken = mp4(b'alac')
        for data in (b'', b'\0\0\0\x04ftyp', endless, broken[:-20], b'\0\0\0\x08moov' + b'\xff' * 32):
            with self.subTest(data[:12]):
                self.assertIsNone(mp4_codec(BytesIO(data), len(data)))

    def test_inspect_names_the_served_format(self):
        good = aiff(struct.pack('>2h', 1, 2), 1, 16, 2)
        layout, codec = inspect(BytesIO(good), '.aiff', len(good))
        self.assertEqual((layout.channels, layout.width, layout.frames, codec), (1, 2, 2, 'pcm'))
        self.assertEqual(inspect(BytesIO(good[:20]), '.aif', 20), (None, None))
        rate = good.index(b'COMM') + 16
        huge = good[:rate] + bytes.fromhex('7ffeffffffffffffffff') + good[rate + 10 :]
        self.assertEqual(inspect(BytesIO(huge), '.aiff', len(huge)), (None, None))
        self.assertEqual(inspect(BytesIO(mp4(b'alac')), '.m4a', len(mp4(b'alac'))), (None, 'alac'))
        asf = bytes.fromhex('3026b2758e66cf11a6d900aa0062ce6c') + b'\0' * 14
        self.assertEqual(inspect(BytesIO(asf), '.wma', len(asf)), (None, 'wma'))
        self.assertEqual(inspect(BytesIO(b'\0' * 30), '.wma', 30), (None, None))
        self.assertEqual(inspect(BytesIO(good), '.mp3', len(good)), (None, None))

    def test_inspect_names_aiff_c_encodings_it_cannot_convert(self):
        for name in (b'ima4', b'ulaw', b'alaw', b'in24', b'fl64'):
            with self.subTest(name):
                data = aiff(b'\0' * 68, 1, 16, 128, compression=name)
                self.assertEqual(inspect(BytesIO(data), '.aifc', len(data)), (None, 'aifc'))
        good = aiff(struct.pack('>2h', 1, 2), 1, 16, 2)
        refused = {
            # Plain AIFF has no encoding field: a file it cannot convert is malformed, not encoded.
            'plain AIFF with a bad rate': good[: good.index(b'COMM') + 16]
            + bytes.fromhex('7ffeffffffffffffffff')
            + good[good.index(b'COMM') + 26 :],
            'short AIFF-C common chunk': b'FORM\0\0\0\x20AIFC'
            + chunk(b'COMM', struct.pack('>hIh', 1, 2, 16) + extended(8000)),
            'not AIFF': b'RIFF' + aiff(b'\0' * 68, 1, 16, 128, compression=b'ima4')[4:],
            'truncated': aiff(b'\0' * 68, 1, 16, 128, compression=b'ima4')[:20],
        }
        for name, data in refused.items():
            with self.subTest(name):
                self.assertEqual(inspect(BytesIO(data), '.aifc', len(data)), (None, None))


if __name__ == '__main__':
    unittest.main()

"""Bounded container checks for local audition.

Chrome, Edge and Firefox cannot decode AIFF. Uncompressed AIFF and AIFF-C
samples are served to every browser as WAV: a RIFF header followed by the
same samples in little-endian order, converted while they are read. MP4 and
ASF files are only identified, so the page can say at once when the browser
has no decoder for them. Every check reads chunk and box headers, never the
whole file.
"""

from dataclasses import dataclass
import math
import struct

import numpy as np

AIFF_SUFFIXES = ('.aif', '.aiff', '.aifc')
MP4_SUFFIXES = ('.m4a', '.alac')
ASF_SUFFIXES = ('.wma',)
ASF_HEADER = bytes.fromhex('3026b2758e66cf11a6d900aa0062ce6c')
# AIFF-C compression types that hold plain samples: (big-endian, floating point).
SAMPLE_FORMATS = {
    b'NONE': (True, False),
    b'twos': (True, False),
    b'sowt': (False, False),
    b'fl32': (True, True),
    b'FL32': (True, True),
}
CODEC_TYPES = {
    'pcm': 'audio/wav',
    'alac': 'audio/mp4; codecs="alac"',
    'aac': 'audio/mp4; codecs="mp4a.40.2"',
    'wma': 'audio/x-ms-wma',
    'aifc': 'audio/aiff',
}
MAX_CHUNKS = 64
MAX_BOXES = 256
MP4_PATH = (b'moov', b'trak', b'mdia', b'minf', b'stbl')
MP4_AUDIO = {b'alac': 'alac', b'mp4a': 'aac'}
# KSDATAFORMAT_SUBTYPE GUID after its two-byte format tag.
SUBTYPE_TAIL = bytes.fromhex('000000001000800000aa00389b71')


@dataclass(frozen=True)
class PcmLayout:
    channels: int
    rate: int
    width: int
    frames: int
    offset: int
    big_endian: bool
    floating: bool

    @property
    def block(self):
        return self.channels * self.width


def extended_rate(raw):
    """Decode the 80-bit IEEE extended float AIFF uses for its sample rate."""
    exponent = (int.from_bytes(raw[:2], 'big') & 0x7FFF) - 16383
    if raw[0] & 0x80 or exponent > 32:
        return math.nan
    return math.ldexp(int.from_bytes(raw[2:10], 'big'), exponent - 63)


def aiff_layout(stream, size):
    """Return the sample layout of an uncompressed AIFF or AIFF-C file, or None."""
    return aiff_details(stream, size)[0]


def aiff_details(stream, size):
    """Return (sample layout or None, codec): 'pcm' when it converts, 'aifc' for another AIFF-C encoding."""
    stream.seek(0)
    head = stream.read(12)
    if len(head) < 12 or head[:4] != b'FORM' or head[8:] not in (b'AIFF', b'AIFC'):
        return None, None
    common = sound = None
    position = 12
    for _ in range(MAX_CHUNKS):
        if position + 8 > size or (common and sound):
            break
        stream.seek(position)
        header = stream.read(8)
        if len(header) < 8:
            break
        kind, length = header[:4], int.from_bytes(header[4:], 'big')
        if kind == b'COMM' and common is None:
            common = stream.read(min(length, 64))
        elif kind == b'SSND' and sound is None:
            fields = stream.read(8)
            if len(fields) < 8:
                return None, None
            sound = (position + 16 + int.from_bytes(fields[:4], 'big'), min(position + 8 + length, size))
        position += 8 + length + (length & 1)
    if head[8:] == b'AIFC' and common and len(common) >= 22 and common[18:22] not in SAMPLE_FORMATS:
        # A compressed or otherwise encoded AIFF-C: only a native AIFF decoder can try it.
        return None, 'aifc'
    if not common or not sound or len(common) < 18:
        return None, None
    channels, frames, bits = struct.unpack('>hIh', common[:8])
    rate = extended_rate(common[8:18])
    kind = b'NONE'
    if head[8:] == b'AIFC':
        if len(common) < 22:
            return None, None
        kind = common[18:22]
    big_endian, floating = SAMPLE_FORMATS[kind]
    if not (1 <= channels <= 8 and 1 <= bits <= 32 and math.isfinite(rate) and 1000 <= rate <= 768000):
        return None, None
    if floating and bits != 32:
        return None, None
    width = (bits + 7) // 8
    start, stop = sound
    frames = min(frames, max(0, stop - start) // (channels * width))
    layout = PcmLayout(channels, round(rate), width, frames, start, big_endian, floating)
    if frames <= 0 or len(wav_header(layout)) + frames * layout.block + 1 > 0xFFFFFFFF:
        return None, None
    return layout, 'pcm'


def wav_header(layout):
    """A RIFF/WAVE header for the samples, with WAVE_FORMAT_EXTENSIBLE beyond stereo."""
    tag = 3 if layout.floating else 1
    bits = layout.width * 8
    extensible = layout.channels > 2
    fmt = struct.pack(
        '<HHIIHH',
        0xFFFE if extensible else tag,
        layout.channels,
        layout.rate,
        layout.rate * layout.block,
        layout.block,
        bits,
    )
    if extensible:
        fmt += struct.pack('<HHIH', 22, bits, (1 << layout.channels) - 1, tag) + SUBTYPE_TAIL
    elif layout.floating:
        fmt += b'\0\0'
    data = layout.frames * layout.block
    riff = 4 + 8 + len(fmt) + 8 + data + (data & 1)
    return (
        b'RIFF'
        + struct.pack('<I', riff)
        + b'WAVE'
        + b'fmt '
        + struct.pack('<I', len(fmt))
        + fmt
        + b'data'
        + struct.pack('<I', data)
    )


def wav_samples(data, layout):
    """Convert whole AIFF samples to WAV order: little-endian, 8-bit unsigned."""
    if layout.big_endian and layout.width > 1:
        data = np.frombuffer(data, np.uint8).reshape(-1, layout.width)[:, ::-1].tobytes()
    if layout.width == 1:
        data = (np.frombuffer(data, np.uint8) ^ 0x80).tobytes()
    return data


class WavView:
    """A read-only, seekable WAV file over the samples of an open AIFF file.

    Byte offsets map linearly into the sound data, so a range request reads
    only the samples it covers.
    """

    def __init__(self, stream, layout):
        self.stream = stream
        self.layout = layout
        self.header = wav_header(layout)
        self.end = len(self.header) + layout.frames * layout.block
        self.size = self.end + (self.end & 1)
        self.position = 0

    def seekable(self):
        return True

    def tell(self):
        return self.position

    def seek(self, position, whence=0):
        self.position = max(0, (0, self.position, self.size)[whence] + position)
        return self.position

    def read(self, count=-1):
        start = self.position
        stop = self.size if count is None or count < 0 else min(self.size, start + count)
        head = len(self.header)
        parts = [self.header[start:stop]] if start < head else []
        first, last = max(start, head) - head, min(stop, self.end) - head
        if last > first:
            width = self.layout.width
            aligned = first - first % width
            wanted = last - aligned + (-last) % width
            self.stream.seek(self.layout.offset + aligned)
            raw = self.stream.read(wanted)
            parts.append(wav_samples(raw[: len(raw) - len(raw) % width], self.layout)[first - aligned : last - aligned])
            if len(raw) < wanted:
                # The file ended early: return the samples it holds, without padding.
                stop = min(stop, self.end)
        if stop > self.end:
            parts.append(b'\0' * (stop - max(start, self.end)))
        data = b''.join(parts)
        self.position = start + len(data)
        return data


def mp4_codec(stream, size):
    """Name the first ALAC or AAC sample description in an MP4 file, or None."""
    pending = [(0, size, 0)]
    visited = 0
    while pending:
        position, end, depth = pending.pop(0)
        while position + 8 <= end:
            visited += 1
            if visited > MAX_BOXES:
                return None
            stream.seek(position)
            head = stream.read(16)
            if len(head) < 8:
                break
            length, kind, body = int.from_bytes(head[:4], 'big'), head[4:8], position + 8
            if length == 1:
                if len(head) < 16:
                    break
                length, body = int.from_bytes(head[8:16], 'big'), position + 16
            elif length == 0:
                length = end - position
            if length < body - position or position + length > end:
                break
            if depth < len(MP4_PATH) and kind == MP4_PATH[depth]:
                pending.append((body, position + length, depth + 1))
            elif depth == len(MP4_PATH) and kind == b'stsd':
                stream.seek(body)
                entry = stream.read(16)
                if len(entry) == 16 and int.from_bytes(entry[4:8], 'big') and entry[12:16] in MP4_AUDIO:
                    return MP4_AUDIO[entry[12:16]]
            position += length
    return None


def inspect(stream, suffix, size):
    """Return (PCM layout to serve as WAV, codec name) for a local preview."""
    try:
        if suffix in AIFF_SUFFIXES:
            return aiff_details(stream, size)
        if suffix in MP4_SUFFIXES:
            return None, mp4_codec(stream, size)
        if suffix in ASF_SUFFIXES:
            stream.seek(0)
            return None, 'wma' if stream.read(16) == ASF_HEADER else None
    except (ArithmeticError, OSError, ValueError, struct.error):
        pass
    return None, None


# What the first bytes of a file say it holds (#280). Read only when the browser could not decode a file,
# so the player can say why: an empty file, another format under this name, or no audio at all.
_SUFFIX_FAMILIES = {
    '.mp3': {'mp3', 'id3'},
    '.flac': {'flac', 'id3'},
    '.wav': {'wav'},
    '.wave': {'wav'},
    '.aif': {'aiff'},
    '.aiff': {'aiff'},
    '.aifc': {'aiff'},
    '.m4a': {'mp4'},
    '.alac': {'mp4'},
    '.aac': {'aac', 'id3'},
    '.ogg': {'ogg'},
    '.opus': {'ogg'},
    '.wma': {'asf'},
}
_FORMAT_NAMES = {
    'mp3': 'MP3',
    'flac': 'FLAC',
    'wav': 'WAV',
    'aiff': 'AIFF',
    'mp4': 'MP4/AAC',
    'aac': 'AAC',
    'ogg': 'Ogg',
    'asf': 'WMA',
    'avi': 'AVI video',
    'id3': 'MP3',
}


def _family(head):
    if head[:3] == b'ID3':
        return 'id3'
    if head[:4] == b'fLaC':
        return 'flac'
    if head[:4] in (b'RIFF', b'RF64', b'BW64') and head[8:12] == b'WAVE':
        return 'wav'
    if head[:4] == b'RIFF' and head[8:12] == b'AVI ':
        return 'avi'
    if head[:4] == b'FORM' and head[8:12] in (b'AIFF', b'AIFC'):
        return 'aiff'
    if head[4:8] == b'ftyp':
        return 'mp4'
    if head[:4] == b'OggS':
        return 'ogg'
    if head[:16] == ASF_HEADER:
        return 'asf'
    if len(head) >= 2 and head[0] == 0xFF and head[1] & 0xE0 == 0xE0:
        # An ADTS (AAC) header has layer bits 00; an MPEG audio frame has a layer.
        return 'aac' if head[1] & 0x06 == 0 else 'mp3'
    return None


def content_check(suffix, head, size):
    """Return (state, format name): ``expected``, ``other`` with the format found, ``empty`` or ``unknown``."""
    if not size:
        return 'empty', None
    found = _family(bytes(head[:16]))
    if found is None:
        return 'unknown', None
    expected = _SUFFIX_FAMILIES.get(suffix)
    if expected is None or found in expected:
        return 'expected', None
    return 'other', _FORMAT_NAMES[found]

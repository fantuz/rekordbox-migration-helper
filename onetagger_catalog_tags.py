"""Rewrite only the two verified OneTagger MP3 ID3 catalog fields in a copy."""
from dataclasses import dataclass
import os
from pathlib import Path
import re

from werkzeug.exceptions import Conflict

from onetagger_catalog_ids import catalog_id
from platform_paths import linked_directory


TAG_NAMES = {'track_id': 'BEATPORT_TRACK_ID', 'release_id': 'BEATPORT_RELEASE_ID'}
_KEYS = {label: field for field, label in TAG_NAMES.items()}
_ENCODING = ('latin-1', 'utf-16', 'utf-16-be', 'utf-8')
MAX_TAG_BYTES = 16 * 1024 * 1024
MAX_MP3_BYTES = 1024 * 1024 * 1024
_UNSUPPORTED = 'This MP3 uses unsupported or damaged ID3 tags. Catalog IDs were not changed.'


def _size(raw, syncsafe):
    if len(raw) != 4 or syncsafe and any(byte & 128 for byte in raw):
        raise ValueError(_UNSUPPORTED)
    if syncsafe:
        value = 0
        for byte in raw:
            value = (value << 7) | byte
        return value
    return int.from_bytes(raw, 'big')


def _size_bytes(value, syncsafe):
    return bytes((value >> shift & 127 for shift in (21, 14, 7, 0))) if syncsafe else value.to_bytes(4, 'big')


def _mp3_header(raw):
    return (len(raw) == 4 and raw[0] == 0xFF and raw[1] & 0xE0 == 0xE0 and raw[1] & 0x18 != 0x08
            and raw[1] & 0x06 == 0x02 and raw[2] >> 4 not in (0, 15) and raw[2] & 0x0C != 0x0C)


@dataclass(frozen=True)
class _Tag:
    version: int
    length: int
    frames: tuple
    ids: dict
    audio_offset: int


def _read(stream, file_size):
    header = stream.read(10)
    values = {field: None for field in TAG_NAMES}
    if header[:3] != b'ID3':
        if not _mp3_header(header[:4]):
            raise ValueError('The selected file does not start with supported MP3 audio')
        return _Tag(4, 0, (), values, 0)
    if len(header) != 10 or header[3] not in (3, 4) or header[4:6] != b'\0\0':
        # Extended headers, unsynchronization and footers need their own verification.
        raise ValueError(_UNSUPPORTED)
    version = header[3]
    length = _size(header[6:], True)
    if length > MAX_TAG_BYTES or length + 14 > file_size:
        raise ValueError(_UNSUPPORTED)
    tag = stream.read(length)
    if len(tag) != length or not _mp3_header(stream.read(4)):
        raise ValueError(_UNSUPPORTED)
    offset = 0
    frames = []
    while offset < length and tag[offset]:
        frame = tag[offset:offset + 10]
        if len(frame) != 10 or not re.fullmatch(rb'[A-Z0-9]{4}', frame[:4]):
            raise ValueError(_UNSUPPORTED)
        size = _size(frame[4:8], version == 4)
        stop = offset + 10 + size
        if stop > length:
            raise ValueError(_UNSUPPORTED)
        key = None
        if frame[:4] == b'TXXX':
            data = tag[offset + 10:stop]
            if frame[8:10] != b'\0\0' or not data or data[0] >= len(_ENCODING):
                raise ValueError(_UNSUPPORTED)
            try:
                description, separator, value = data[1:].decode(_ENCODING[data[0]]).partition('\0')
            except UnicodeError as error:
                raise ValueError(_UNSUPPORTED) from error
            key = _KEYS.get(description.upper())
            if key:
                if not separator:
                    raise ValueError(_UNSUPPORTED)
                value = catalog_id(value.strip('\0\ufeff '))
                if values[key] is not None and values[key] != value:
                    raise ValueError('This MP3 contains conflicting Beatport IDs. Resolve them before writing.')
                values[key] = value
        frames.append((key, tag[offset:stop]))
        offset = stop
    if any(tag[offset:]):
        raise ValueError(_UNSUPPORTED)
    return _Tag(version, length, tuple(frames), values, 10 + length)


def _open(path, expected):
    from onetagger_bridge import open_checked

    if (not path.is_absolute() or str(path).replace('\\', '/').startswith('//')
            or path.suffix.lower() != '.mp3' or not 1 <= expected[2] <= MAX_MP3_BYTES):
        raise ValueError('Choose a local MP3 under 1 GiB to save Beatport IDs')
    if linked_directory(path.parent):
        raise ValueError('Beatport ID write-back requires an ordinary local music folder')
    return open_checked(path, expected)


def read_catalog_ids(path, expected=None):
    """Read only a bounded ID3 header for a known local MP3."""
    from onetagger_bridge import stamp

    path = Path(path)
    if expected is None:
        expected = stamp(path)
    with _open(path, expected) as stream:
        ids = _read(stream, expected[2]).ids
    if stamp(path) != expected:
        raise Conflict('The MP3 changed during catalog ID review. Review it again.')
    return ids


def write_catalog_copy(path, expected, target, ids, checkpoint):
    """Preserve other frames and stream the unmodified audio and trailing tags."""
    from onetagger_bridge import opened_matches, stamp

    with _open(path, expected) as source, target.open('xb') as output:
        current = _read(source, expected[2])
        frames = [frame for key, frame in current.frames if key not in ids]
        for field, value in ids.items():
            if value is not None:
                # Descriptors and IDs are ASCII; ID3 Latin-1 works in both tag versions.
                payload = b'\0' + TAG_NAMES[field].encode('ascii') + b'\0' + catalog_id(value).encode('ascii')
                frames.append(b'TXXX' + _size_bytes(len(payload), current.version == 4) + b'\0\0' + payload)
        data = b''.join(frames)
        length = max(len(data), current.length)
        if length > MAX_TAG_BYTES:
            raise ValueError('This MP3 ID3 tag is too large to update safely')
        output.write(b'ID3' + bytes((current.version, 0, 0)) + _size_bytes(length, True))
        output.write(data)
        output.write(b'\0' * (length - len(data)))
        source.seek(current.audio_offset)
        remaining = expected[2] - current.audio_offset
        while remaining:
            checkpoint()
            content = source.read(min(remaining, 1024 * 1024))
            if not content:
                break
            output.write(content)
            remaining -= len(content)
        if remaining or not opened_matches(os.fstat(source.fileno()), expected) or stamp(path) != expected:
            raise Conflict('The MP3 changed while preparing its reviewed copy')
    updated = stamp(target)
    desired = current.ids | ids
    if read_catalog_ids(target, updated) != desired:
        raise Conflict('Could not verify the catalog IDs in the tagged MP3 copy')
    return updated

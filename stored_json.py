"""Large app-owned JSON documents, compressed on disk and in the sidecar.

A captured library is highly repetitive JSON: the same forty keys for every
track. It is stored compressed, about a tenth of its size. Documents written
as plain JSON by earlier versions are still found and read.
"""

import base64
import binascii
import gzip
import io
import json
import os
from pathlib import Path
import re
import tempfile
import zlib

SUFFIX = '.gz'
_GZIP = b'\x1f\x8b'
_PACKED = 'z1:'
# A later stored form keeps the shape of ``z1:``: a letter, a number and a colon.
_CODEC = re.compile(r'[A-Za-z][0-9]+:')
# Bytes that can start a plain JSON document: a UTF-8 byte order mark, white space or a value.
_PLAIN = frozenset(b'\xef \t\r\n{["-0123456789tfn')
# Compression a later release might adopt: zstd, xz, bzip2 and lz4 frames.
_MAGIC = (b'\x28\xb5\x2f\xfd', b'\xfd7zXZ\x00', b'BZh', b'\x04\x22\x4d\x18')
NEWER = 'This stored library document was written by a newer Library Workbench; update to open it'
DAMAGED = 'A stored library document is damaged'
# The same, for text: a byte order mark is U+FEFF once decoded.
_PLAIN_TEXT = frozenset('\ufeff \t\r\n{["-0123456789tfn')


class NewerFormat(ValueError):
    """A stored document uses a form that a later release introduced."""

    def __init__(self):
        super().__init__(NEWER)


def find(folder, *names):
    """Return the first stored document among ``names``, compressed or plain, or None.

    Names are tried in order; for each, the compressed form comes first.
    Callers that refuse links check the returned path themselves.
    """
    folder = Path(folder)
    for name in names:
        for candidate in (folder / (name + SUFFIX), folder / name):
            if candidate.is_file():
                return candidate
    return None


def load(path, decode=None):
    """Decode a stored document, whichever form it was written in; ``decode`` replaces the plain JSON decoder."""
    data = Path(path).read_bytes()
    if data[:2] == _GZIP:
        data = gzip.decompress(data)
    elif data.startswith(_MAGIC) or _CODEC.match(data[:12].decode('ascii', 'replace')):
        raise NewerFormat()
    elif data and data[0] not in _PLAIN:
        # Such as a file of NUL bytes left by a crash, or text in another encoding: an update would not help.
        raise ValueError(DAMAGED)
    return (decode or json.loads)(data.decode('utf-8'))


def _write_rows(stream, document):
    """Stream a metadata object, encoding one row at a time with the fast JSON encoder."""
    encode = json.JSONEncoder(ensure_ascii=False, separators=(',', ':')).encode
    with gzip.GzipFile(filename='', mode='wb', fileobj=stream, compresslevel=6, mtime=0) as compressed:
        with io.TextIOWrapper(compressed, encoding='utf-8', newline='') as text:
            text.write('{')
            for index, (key, value) in enumerate(document.items()):
                if index:
                    text.write(',')
                text.write(encode(key) + ':')
                if isinstance(value, list):
                    text.write('[')
                    for position, row in enumerate(value):
                        if position:
                            text.write(',')
                        text.write(encode(row))
                    text.write(']')
                else:
                    text.write(encode(value))
            text.write('}')


def save(folder, name, value, *, stream_rows=False):
    """Write ``value`` as the compressed document ``name`` and return its path.

    The document appears under its final name only when it is complete.
    """
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / (name + SUFFIX)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=folder, prefix='.stored-', suffix='.tmp', delete=False) as stream:
            temporary = Path(stream.name)
            if stream_rows:
                _write_rows(stream, value)
            else:
                text = json.dumps(value, ensure_ascii=False, separators=(',', ':'))
                # A fixed time keeps the bytes the same for the same document.
                stream.write(gzip.compress(text.encode('utf-8'), compresslevel=6, mtime=0))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return path


def pack(text):
    """Compress a JSON document for a text column.

    The result is text, so a database row that holds it can still be copied
    into an archive as JSON. It never starts like a JSON document.
    """
    return _PACKED + base64.b64encode(zlib.compress(text.encode('utf-8'), 6)).decode('ascii')


def unpack(stored):
    """Return the JSON text of a column written by ``pack``, or as plain JSON by an earlier version.

    Plain JSON never starts with a letter, a number and a colon. Such a prefix
    other than ``z1:`` names a form from a later release and is reported so.
    """
    if isinstance(stored, str) and stored.startswith(_PACKED):
        try:
            return zlib.decompress(base64.b64decode(stored[len(_PACKED) :], validate=True)).decode('utf-8')
        except (binascii.Error, zlib.error, UnicodeDecodeError):
            raise ValueError(DAMAGED) from None
    if isinstance(stored, str) and _CODEC.match(stored):
        raise NewerFormat()
    if isinstance(stored, str) and stored and stored[0] not in _PLAIN_TEXT:
        raise ValueError(DAMAGED)
    return stored


def readable(stored):
    """``unpack`` for SQL: a form from a later release reads as NULL, so listings of the other rows still work."""
    try:
        return unpack(stored)
    except NewerFormat:
        return None


# Bytes of decompressed text examined at a time when reading one key, and the
# longest key-and-value span a match may need past its start.
_CHUNK = 1 << 18
_SPAN = 1024


def _decompressed(stored):
    """Yield the JSON text of a ``pack`` column as UTF-8 bytes, a bounded piece at a time."""
    body = stored[len(_PACKED) :]
    inflater = zlib.decompressobj()
    step = 4 * (_CHUNK // 4)
    try:
        for start in range(0, len(body), step):
            data = inflater.decompress(base64.b64decode(body[start : start + step], validate=True), _CHUNK)
            yield data
            while inflater.unconsumed_tail:
                yield inflater.decompress(inflater.unconsumed_tail, _CHUNK)
        yield inflater.flush()
    except (binascii.Error, zlib.error):
        raise ValueError(DAMAGED) from None


def top_level_string(stored, key):
    """Read one top-level key of a stored document without building the document (#282).

    Returns ``(True, value)`` with a string or None (None also when the key is absent), or
    ``(False, None)`` when this quick reading cannot be sure: the key also appears inside
    another value, or its value is not a short string. The caller then parses the document.
    """
    if not isinstance(stored, str):
        return False, None
    if stored.startswith(_PACKED):
        pieces = _decompressed(stored)
    elif _CODEC.match(stored):
        raise NewerFormat()
    elif stored and stored[0] not in _PLAIN_TEXT:
        raise ValueError(DAMAGED)
    else:
        pieces = iter((stored.encode('utf-8'),))
    pattern = re.compile(rb'"' + re.escape(key.encode('utf-8')) + rb'"\s*:\s*')
    found, value, tail = 0, None, b''
    pieces = iter(pieces)
    piece = next(pieces, None)
    while piece is not None:
        following = next(pieces, None)
        window = tail + piece
        # A match that starts near the end is read with the next piece, which brings its value.
        limit = len(window) if following is None else len(window) - _SPAN
        for match in pattern.finditer(window, 0, max(limit, 0) + _SPAN):
            if match.start() >= limit:
                break
            found += 1
            if found > 1:
                return False, None
            text = window[match.end() : match.start() + _SPAN].decode('utf-8', 'replace')
            try:
                value = json.JSONDecoder().raw_decode(text)[0]
            except ValueError:
                return False, None
        tail = window[max(limit, 0) :]
        piece = following
    if found and not (value is None or isinstance(value, str)):
        return False, None
    return True, value

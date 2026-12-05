"""Large app-owned JSON documents, compressed on disk and in the sidecar.

A captured library is highly repetitive JSON: the same forty keys for every
track. It is stored compressed, about a tenth of its size. Documents written
as plain JSON by earlier versions are still found and read.
"""

import base64
import binascii
import gzip
import json
import os
from pathlib import Path
import tempfile
import zlib

SUFFIX = '.gz'
_GZIP = b'\x1f\x8b'
_PACKED = 'z1:'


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
    return (decode or json.loads)(data.decode('utf-8'))


def save(folder, name, value):
    """Write ``value`` as the compressed document ``name`` and return its path.

    The document appears under its final name only when it is complete.
    """
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / (name + SUFFIX)
    text = json.dumps(value, ensure_ascii=False, separators=(',', ':'))
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=folder, prefix='.stored-', suffix='.tmp', delete=False) as stream:
            temporary = Path(stream.name)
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
    """Return the JSON text of a column written by ``pack``, or as plain JSON by an earlier version."""
    if isinstance(stored, str) and stored.startswith(_PACKED):
        try:
            return zlib.decompress(base64.b64decode(stored[len(_PACKED) :], validate=True)).decode('utf-8')
        except (binascii.Error, zlib.error, UnicodeDecodeError):
            raise ValueError('A stored library document is damaged') from None
    return stored

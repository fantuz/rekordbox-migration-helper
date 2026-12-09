"""Shared read budget and bounded byte hashing for explicit audio comparisons."""

from hashlib import sha256
import os

MIB = 1024 ** 2
MAX_AUDIO_READ = 8192 * MIB
CHUNK_SIZE = 2 * MIB


def hash_exact(stream, expected, on_chunk=None, *, chunk_size=CHUNK_SIZE):
    """Hash just the expected bytes; return None on early EOF, charging every chunk."""
    digest = sha256()
    remaining = expected
    while remaining:
        chunk = stream.read(min(chunk_size, remaining))
        if not chunk:
            return None
        digest.update(chunk)
        remaining -= len(chunk)
        if on_chunk is not None:
            on_chunk(len(chunk))
    return digest.digest()


def local_file_state(path, info=None):
    """Verify a local regular file without following a leaf symlink or opening its content."""
    from playback_preview import file_fingerprint, local_regular_file

    if info is None:
        info = path.lstat()
    if str(path).startswith(('//', '\\\\')) or not local_regular_file(info):
        raise OSError('Audio is unavailable')
    return file_fingerprint(info), info.st_size


def read_local_digest(path, state, on_chunk):
    """Hash the unchanged verified local file without requesting placeholder hydration."""
    from playback_preview import file_fingerprint, local_regular_file, open_without_recalling

    def verify_descriptor(stream):
        info = os.fstat(stream.fileno())
        if not local_regular_file(info) or file_fingerprint(info) != state[0]:
            raise OSError('Audio changed')

    if local_file_state(path) != state:
        raise OSError('Audio changed')
    with os.fdopen(open_without_recalling(path), 'rb', buffering=0) as stream:
        verify_descriptor(stream)
        digest = hash_exact(stream, state[1], on_chunk)
        verify_descriptor(stream)
        if digest is None:
            raise OSError('Audio changed')
    return digest

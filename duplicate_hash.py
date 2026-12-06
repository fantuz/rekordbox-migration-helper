"""Explicit snapshot-scoped SHA-256 verification of local duplicate audio."""
from hashlib import sha256
from pathlib import Path
import json
import os
import re

from audio_paths import signature as mapping_signature
from playback_preview import file_fingerprint, local_regular_file, open_without_recalling
from track_playback import AUDIO_EXTENSIONS, PATH_FIELDS, inspect_audio_details
from workbench_store import encoded, now


SOURCE = re.compile(r'(?:capture|snapshot):[a-f0-9]{32}')
MIB = 1024 ** 2
HASH_BUDGET_MIB = (64, 256, 1024)
DEFAULT_HASH_BUDGET_MIB = 256
CHUNK_SIZE = 2 * MIB


def hash_budget(value):
    if type(value) is not int or value not in HASH_BUDGET_MIB:
        raise ValueError('Choose a supported audio read budget.')
    return value * MIB


def proof_key(identity, tracks, mappings):
    """Bind saved evidence to exact group membership and recorded resolution inputs."""
    records = [(str(row['id']), *(row.get(field) for field in PATH_FIELDS)) for row in tracks]
    records.sort(key=lambda row: row[0])
    return sha256(encoded([identity, records, mapping_signature(mappings)]).encode()).hexdigest()


def saved_hash_results(saved, source, keys):
    keys = sorted(set(keys))
    if not keys or not SOURCE.fullmatch(source):
        return {}
    placeholders = ','.join(['?'] * len(keys))
    with saved.connection() as db:
        return {row['proof_key']: json.loads(row['result']) for row in db.execute(
            f'SELECT proof_key,result FROM duplicate_hash_evidence WHERE source=? AND proof_key IN ({placeholders})',
            (source, *keys))}


def save_hash_result(saved, source, key, result):
    with saved.connection() as db:
        db.execute('INSERT OR REPLACE INTO duplicate_hash_evidence(source,proof_key,result) VALUES (?,?,?)',
                   (source, key, encoded(result)))


def _file_state(path):
    info = path.lstat()
    if not local_regular_file(info):
        raise OSError('Audio is unavailable')
    return file_fingerprint(info), info.st_size


def _prepared_files(tracks, mappings, roots, budget, progress):
    files = {}
    total = 0
    for index, track in enumerate(tracks):
        if index % 25 == 0:
            progress(0, 'Checking local audio files for comparison')
        path = inspect_audio_details(track, mappings, roots)['path']
        if not isinstance(path, Path) or path.suffix.casefold() not in AUDIO_EXTENSIONS:
            raise ValueError('Every record needs an accessible local audio file to compare bytes.')
        try:
            state = _file_state(path)
        except OSError:
            raise ValueError('Every record needs an accessible local audio file to compare bytes.') from None
        if path in files:
            if files[path] != state:
                raise ValueError('An audio file changed during comparison. Try again.')
            continue
        files[path] = state
        total += state[1]
        if total > budget:
            raise ValueError('The selected files exceed the audio read budget.')
    return files, total


def _read_digest(path, state, checkpoint):
    def verify_descriptor(stream):
        info = os.fstat(stream.fileno())
        if not local_regular_file(info) or file_fingerprint(info) != state[0]:
            raise OSError('Audio changed')
    digest = sha256()
    if _file_state(path) != state:
        raise OSError('Audio changed')
    with os.fdopen(open_without_recalling(path), 'rb', buffering=0) as stream:
        verify_descriptor(stream)
        remaining = state[1]
        while remaining:
            chunk = stream.read(min(CHUNK_SIZE, remaining))
            if not chunk:
                raise OSError('Audio changed')
            digest.update(chunk)
            remaining -= len(chunk)
            checkpoint(len(chunk))
        verify_descriptor(stream)
    return digest.digest()


def verify_audio_bytes(tracks, mappings, roots, budget, progress):
    """Compare complete local files under a total read budget, without recall."""
    if len(tracks) < 2:
        raise ValueError('Choose a duplicate group with at least two records.')
    files, total = _prepared_files(tracks, mappings, roots, budget, progress)
    checked, bytes_read = set(), 0

    def checkpoint(amount):
        nonlocal bytes_read
        bytes_read += amount
        progress((95 * bytes_read) // total, 'Reading local audio for SHA-256 comparison')

    try:
        for path, state in files.items():
            checkpoint(0)
            checked.add(_read_digest(path, state, checkpoint))
        progress(97, 'Confirming the compared audio files stayed unchanged')
        for index, (path, state) in enumerate(files.items()):
            if index % 25 == 0:
                progress(97, 'Confirming the compared audio files stayed unchanged')
            if _file_state(path) != state:
                raise OSError('Audio changed')
    except InterruptedError:
        raise
    except OSError:
        raise ValueError('An audio file became unavailable or changed during comparison. Try again.') from None

    return {'status': 'identical' if len(checked) == 1 else 'different', 'checked_at': now(),
            'bytes_read': bytes_read, 'budget_mib': budget // MIB, 'file_count': len(files),
            'record_count': len(tracks)}

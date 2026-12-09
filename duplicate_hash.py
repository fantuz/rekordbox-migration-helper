"""Explicit snapshot-scoped SHA-256 verification of local duplicate audio."""
from hashlib import sha256
from pathlib import Path
import json
import re

from audio_paths import signature as mapping_signature
from audio_hash_io import MAX_AUDIO_READ, MIB, local_file_state, read_local_digest
from track_playback import AUDIO_EXTENSIONS, PATH_FIELDS, inspect_audio_details
from workbench_store import encoded, now


SOURCE = re.compile(r'(?:capture|snapshot):[a-f0-9]{32}')
# Retain older explicit choices for API callers; use the common cleanup ceiling.
HASH_BUDGET_MIB = (64, 256, 1024, 4096, MAX_AUDIO_READ // MIB)
DEFAULT_HASH_BUDGET_MIB = 4096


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
            state = local_file_state(path)
        except OSError:
            raise ValueError('Every record needs an accessible local audio file to compare bytes.') from None
        if path in files:
            if files[path] != state:
                raise ValueError('An audio file changed during comparison. Try again.')
            continue
        files[path] = state
        total += state[1]
        if total > budget:
            if budget < MAX_AUDIO_READ:
                raise ValueError('The selected files exceed the audio read budget. Choose a higher limit and retry.')
            raise ValueError('The selected files exceed the audio read budget for one comparison (8 GiB).')
    return files, total


def verify_audio_bytes(tracks, mappings, roots, budget, progress):
    """Compare complete local files under a total read budget, without recall."""
    if len(tracks) < 2:
        raise ValueError('Choose a duplicate group with at least two records.')
    budget = min(budget, MAX_AUDIO_READ)
    files, total = _prepared_files(tracks, mappings, roots, budget, progress)
    checked, bytes_read = set(), 0

    def checkpoint(amount):
        nonlocal bytes_read
        bytes_read += amount
        progress((95 * bytes_read) // total, 'Reading local audio for SHA-256 comparison')

    try:
        for path, state in files.items():
            checkpoint(0)
            checked.add(read_local_digest(path, state, checkpoint))
        progress(97, 'Confirming the compared audio files stayed unchanged')
        for index, (path, state) in enumerate(files.items()):
            if index % 25 == 0:
                progress(97, 'Confirming the compared audio files stayed unchanged')
            if local_file_state(path) != state:
                raise OSError('Audio changed')
    except InterruptedError:
        raise
    except OSError:
        raise ValueError('An audio file became unavailable or changed during comparison. Try again.') from None

    return {'status': 'identical' if len(checked) == 1 else 'different', 'checked_at': now(),
            'bytes_read': bytes_read, 'budget_mib': budget // MIB, 'file_count': len(files),
            'record_count': len(tracks)}

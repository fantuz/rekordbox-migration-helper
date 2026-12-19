"""Bounded, persistent *advisory* evidence about local audio paths.

No source or media is modified. Entries contain path digests, not raw paths.
Statuses are intentionally not proof of decodable media or duplicate content.
"""
from collections import OrderedDict
from hashlib import sha256
from threading import RLock
import json
import sqlite3
import sys
import time

import resource_policy

from workbench_store import Store
import storage_errors
from track_playback import inspect_audio_details
from cloud_file_status import provider_context

SCHEMA = 'file-status-v4-location-evidence'
# Enough for one pass over the library size the memory target supports (#188); at least 100,000 as before.
MAX_ENTRIES = resource_policy.caps()['file_status_observations']
MAX_OBSERVED_PATHS = 2000
_observed_paths = OrderedDict()
_path_lock = RLock()
TTL = {
    'playable': 3600,
    'missing': 90,
    'inaccessible': 90,
    'unverified': 300,
}
PATH_FIELDS = ('current_path', 'xml_location', 'original_path')


def fingerprint(track, mappings=None, roots=None):
    # Both the current and alternate recorded paths affect the result.
    # Include the host OS: a Windows path is not a POSIX local file.
    paths = [str(track.get(field)) if track.get(field) is not None else None
             for field in PATH_FIELDS]
    context=[(r.get('kind'),r.get('root'),r.get('provider_verified')) for r in (roots or [])]
    payload = json.dumps([SCHEMA, sys.platform, paths, mappings or [],context], ensure_ascii=False,
                         separators=(',', ':'))
    return sha256(payload.encode('utf-8')).hexdigest()


def _remember_path(key, checked_at, path):
    with _path_lock:
        prior = _observed_paths.get(key)
        if prior and prior[0] > checked_at:
            return
        _observed_paths[key] = (checked_at, str(path) if path is not None else None)
        _observed_paths.move_to_end(key)
        while len(_observed_paths) > MAX_OBSERVED_PATHS:
            _observed_paths.popitem(last=False)


def _current_path(key, checked_at):
    with _path_lock:
        prior = _observed_paths.get(key)
        if not prior or prior[0] != checked_at:
            return None
        _observed_paths.move_to_end(key)
        return prior[1]


def _fresh(row, now):
    checked_at = row['checked_at']
    return (row['status'] in TTL and isinstance(checked_at, (int, float))
            and 0 <= now - checked_at < TTL[row['status']])


def cached_statuses_for_keys(store, keys_by_id):
    """Read recent status by fingerprint without probing files or updating evidence."""
    keys = list(dict.fromkeys(keys_by_id.values()))
    if not keys:
        return {}
    now = time.time()
    observations = {}
    with store.connection() as db:
        for start in range(0, len(keys), 500):
            batch = keys[start:start + 500]
            placeholders = ','.join('?' for _ in batch)
            rows = db.execute(
                f"""SELECT key,status,checked_at FROM file_status_cache
                    WHERE key IN ({placeholders})
                      AND CASE WHEN json_valid(evidence) THEN json_type(evidence) END = 'object'""",
                batch,
            )
            for row in rows:
                if _fresh(row, now):
                    observations[row['key']] = {'status': row['status'], 'checked_at': row['checked_at']}
    return {track_id: observations[key] for track_id, key in keys_by_id.items() if key in observations}


def inspect(owner, tracks, refresh=False, mappings=None, details=False, roots=None, *, store=None):
    """Return (status, cache-hit) maps for server-resolved track IDs.

    A separate explicit refresh bypasses the cache, e.g. after reconnecting
    a removable disk. A playback launch never trusts these entries.
    """
    statuses, hits, groups, evidence = {}, {}, {}, {}
    roots=provider_context() if roots is None else roots
    for identity, track in tracks.items():
        if not isinstance(track, dict):
            statuses[identity] = 'unverified'
            hits[identity] = False
            evidence[identity] = {}
            continue
        groups.setdefault(fingerprint(track,mappings,roots), {'track': track, 'ids': []})['ids'].append(identity)

    if not groups:
        return (statuses,hits,evidence) if details else (statuses,hits)

    if store is None:
        store = Store(owner.DATA / 'workbench-sidecar.sqlite3')
    old = {}
    if not refresh:
        keys = list(groups)
        placeholders = ','.join('?' for _ in keys)
        with store.connection() as db:
            old = {row['key']: row for row in db.execute(
                f'SELECT key,status,checked_at,evidence FROM file_status_cache WHERE key IN ({placeholders})', keys)}

    writes = []
    for key, group in groups.items():
        started = time.time()
        cached = old.get(key)
        valid = cached is not None and _fresh(cached, started)
        info=None
        if valid:
            try:info=json.loads(cached['evidence'])
            except (TypeError,ValueError):valid=False
            if not isinstance(info,dict):valid=False
        memory_key = (store.path, key)
        if valid:
            status, checked_at = cached['status'], cached['checked_at']
        else:
            probed = inspect_audio_details(group['track'], mappings, roots)
            info = {k: v for k, v in probed.items() if k not in ('path', 'open_candidate')}
            status, checked_at = probed['status'], started
            _remember_path(memory_key, checked_at, probed.get('path') or probed.get('open_candidate'))
            # Persistent cache keys are path digests. Do not store names/paths.
            cached_evidence = {k: v for k, v in info.items() if k != 'filename'}
            writes.append((key, status, checked_at, json.dumps(cached_evidence, separators=(',', ':'))))
        observed_path = _current_path(memory_key, checked_at) if details else None
        for identity in group['ids']:
            statuses[identity] = status
            hits[identity] = bool(valid)
            if details:
                evidence[identity] = dict(info, checked_at=checked_at)
                if observed_path is not None:
                    evidence[identity]['observed_path'] = observed_path

    if writes:
        try:
            with store.connection() as db:
                # A delayed background probe must not replace a newer refresh.
                db.executemany('''
                    INSERT INTO file_status_cache (key,status,checked_at,evidence) VALUES (?,?,?,?)
                    ON CONFLICT(key) DO UPDATE SET
                        status=excluded.status, checked_at=excluded.checked_at, evidence=excluded.evidence
                    WHERE excluded.checked_at >= file_status_cache.checked_at
                    ''', writes)
                count = db.execute('SELECT COUNT(*) FROM file_status_cache').fetchone()[0]
                if count > MAX_ENTRIES:
                    db.execute('DELETE FROM file_status_cache WHERE key IN '
                               '(SELECT key FROM file_status_cache ORDER BY checked_at ASC LIMIT ?)',
                               (count - MAX_ENTRIES,))
        except (sqlite3.Error, OSError) as error:
            # The statuses were checked; only remembering them failed, for example on a full disk.
            storage_errors.report_once('file-status-cache', 'File statuses could not be cached: %s', error)
    return (statuses,hits,evidence) if details else (statuses,hits)

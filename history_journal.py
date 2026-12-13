"""Workbench's own journal: what changed between two captures of the same library (approach B)."""

import gzip
import json
import os
from pathlib import Path

import history_store
from library_history import parse_time
from workbench_store import Store

JOURNAL_FIELDS = (
    'title',
    'artist',
    'rating',
    'play_count',
    'bpm',
    'tonality',
    'current_path',
    'original_path',
    'size',
    'manual_cues',
    'auto_cues',
    'service',
    'playlists',
)
STATE_NAME = 'journal-state.json.gz'


def _values(track):
    values = {}
    for field in JOURNAL_FIELDS:
        if field == 'service':
            values[field] = (
                (track.get('source_evidence') or {}).get('service')
                if 'source_evidence' in track
                else track.get('service')
            )
        elif field == 'playlists':
            values[field] = sorted({str(name) for name in track.get('playlists') or []}, key=str.casefold)
        else:
            values[field] = track.get(field)
    return values


def _summary(values):
    return {'title': values.get('title'), 'artist': values.get('artist')}


def _by_id(tracks):
    return {str(track['id']): _values(track) for track in tracks}


def diff(previous, current):
    """Events between two lists of tracks (metadata.json tracks, or journal values with an ``id``)."""
    before, after = _by_id(previous), _by_id(current)
    events = []
    for identity, values in after.items():
        old = before.get(identity)
        if old is None:
            events.append(
                {'kind': 'added', 'entry_id': identity, 'field': None, 'before': None, 'after': _summary(values)}
            )
            continue
        for field in JOURNAL_FIELDS:
            if old.get(field) != values.get(field):
                events.append(
                    {
                        'kind': 'changed',
                        'entry_id': identity,
                        'field': field,
                        'before': old.get(field),
                        'after': values.get(field),
                    }
                )
    for identity, values in before.items():
        if identity not in after:
            events.append(
                {'kind': 'removed', 'entry_id': identity, 'field': None, 'before': _summary(values), 'after': None}
            )
    return events


def _state_path(owner, key):
    return Path(owner.DATA) / 'history' / key / STATE_NAME


def _read_state(path):
    try:
        with gzip.open(path, 'rt', encoding='utf-8') as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return None


def _write_state(path, state):
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(path.name + '.partial')
    with gzip.open(partial, 'wt', encoding='utf-8', compresslevel=6) as handle:
        json.dump(state, handle, ensure_ascii=False, separators=(',', ':'))
    os.replace(partial, path)


def _read_json(path):
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None


def after_capture(owner, folder, trigger='manual', automatic=False):
    """Record a finished capture and journal what changed since the previous capture of its library.

    Returns the number of events saved. A capture without ``history.json`` (not a modern
    database) is ignored. The previous state is kept in ``DATA/history/<key>/`` so it
    survives an automatic capture replacing the folder of the one before it.
    """
    folder = Path(folder)
    history = _read_json(folder / 'history.json')
    if not history or not (history.get('library') or {}).get('key'):
        return 0
    metadata = _read_json(folder / 'metadata.json') or {}
    key = history['library']['key']
    captured_at = parse_time(history.get('captured_at'))
    store = Store(Path(owner.DATA) / 'workbench-sidecar.sqlite3')
    history_store.save_capture(
        store,
        key,
        {
            'capture_id': folder.name,
            'captured_at': captured_at.isoformat() if captured_at else None,
            'trigger': trigger,
            'folder': history['library'].get('folder'),
            'automatic': 1 if automatic else 0,
            'path': str(folder),
        },
    )
    current = [
        {'id': str(track['id']), **_values(track)}
        for track in metadata.get('tracks', [])
        if track.get('id') is not None
    ]
    state_path = _state_path(owner, key)
    previous = _read_state(state_path)
    previous_at = parse_time((previous or {}).get('captured_at'))
    if captured_at is None or (previous_at is not None and captured_at <= previous_at):
        return 0
    _write_state(state_path, {'capture_id': folder.name, 'captured_at': captured_at.isoformat(), 'tracks': current})
    if previous is None or previous_at is None:
        return 0
    known_removed = {str(entry.get('id')) for entry in history.get('removed', [])}
    updated = history.get('active_updated') or {}
    events = []
    for event in diff(previous.get('tracks', []), current):
        if event['kind'] == 'removed' and event['entry_id'] in known_removed:
            continue
        moment = parse_time(updated.get(event['entry_id']))
        if moment is not None and previous_at < moment <= captured_at:
            event['start_at'] = event['end_at'] = moment.isoformat()
        else:
            event['start_at'], event['end_at'] = previous_at.isoformat(), captured_at.isoformat()
        events.append(event)
    if events:
        history_store.save_events(store, key, folder.name, events)
    return len(events)

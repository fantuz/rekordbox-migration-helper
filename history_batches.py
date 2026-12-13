"""Batches of removals and playlist events, playlist rebuilds and remaining copies (design 2026-12-13)."""

from datetime import timedelta
from hashlib import sha256
import re

from library_history import parse_time

REBUILD_WINDOW = timedelta(minutes=30)
TEMPORARY_WINDOW = timedelta(hours=24)
ROW_WINDOW = timedelta(minutes=5)


def _text(value):
    return ' '.join(str(value or '').casefold().split())


def copy_key_file(name):
    """A file name compared without case and without a trailing ``(n)`` before the extension."""
    match = re.match(r'^(.*?)(\.[^.]+)?$', str(name or '').casefold())
    stem, extension = match.group(1), match.group(2) or ''
    return re.sub(r'(\s*\(\d+\))+$', '', stem).strip() + extension


def title_key(title):
    """A title compared without case, spacing or a trailing ``(n)``."""
    return re.sub(r'(\s*\(\d+\))+$', '', _text(title)).strip()


def _leaf(path):
    return re.split(r'[\\/]', str(path or ''))[-1]


class CopyIndex:
    """Active entries indexed by the clean-up's three copy rules."""

    def __init__(self, active):
        self.by_title, self.by_size, self.by_name = {}, {}, {}
        for track in active:
            identity = str(track.get('id'))
            title, artist = _text(track.get('title')), _text(track.get('artist'))
            if title and artist:
                self.by_title.setdefault((title, artist), []).append((track.get('duration'), identity))
            size, length = track.get('size'), track.get('duration')
            if isinstance(size, int) and size > 0 and isinstance(length, (int, float)) and length > 0:
                self.by_size.setdefault((size, length), []).append(identity)
            name = copy_key_file(_leaf(track.get('current_path')))
            if name:
                self.by_name.setdefault(name, []).append(identity)

    def find(self, entry):
        found = set()
        title, artist, length = _text(entry.get('title')), _text(entry.get('artist')), entry.get('length')
        if title and artist and isinstance(length, (int, float)):
            for duration, identity in self.by_title.get((title, artist), ()):
                if isinstance(duration, (int, float)) and abs(duration - length) <= 1:
                    found.add(identity)
        size = entry.get('size')
        if isinstance(size, int) and size > 0 and isinstance(length, (int, float)) and length > 0:
            found.update(self.by_size.get((size, length), ()))
        name = copy_key_file(entry.get('file_name') or _leaf(entry.get('folder_path')))
        if name:
            found.update(self.by_name.get(name, ()))
        found.discard(str(entry.get('id')))
        return sorted(found)


def remaining_copies(entry, active):
    """IDs of active entries that are copies of ``entry``; ``active`` is a list or a ``CopyIndex``."""
    index = active if isinstance(active, CopyIndex) else CopyIndex(active)
    return index.find(entry)


def _rows_before_deletion(playlist):
    deleted_at = parse_time(playlist.get('updated_at')) if playlist.get('deleted') else None
    rows = []
    for row in playlist.get('rows', []):
        if not row.get('deleted'):
            rows.append(row)
        elif deleted_at is not None:
            changed = parse_time(row.get('updated_at'))
            if changed is not None and abs(changed - deleted_at) <= ROW_WINDOW:
                rows.append(row)
    return sorted(rows, key=lambda row: (row.get('track_no') is None, row.get('track_no') or 0))


def _distinct(values):
    seen, result = set(), []
    for value in values:
        if value not in seen:
            seen.add(value)
            result.append(value)
    return result


def rebuild(old, new, titles):
    """How a deleted playlist compares with its same-name replacement."""

    def keys(playlist):
        return [title_key(titles.get(row['content_id'], {}).get('title')) for row in _rows_before_deletion(playlist)]

    def cloud(playlist):
        return sum(
            1
            for row in _rows_before_deletion(playlist)
            if titles.get(row['content_id'], {}).get('service') == 'dropbox'
        )

    before, after = keys(old), keys(new)
    common = set(before) & set(after)
    lost = sorted(set(before) - set(after))
    collapsed = (len(before) - len(set(before))) - (len(after) - len(set(after)))
    return {
        'name': old.get('name'),
        'old_count': len(before),
        'new_count': len(after),
        'titles_lost': lost,
        'duplicates_collapsed': max(collapsed, 0),
        'order_kept': _distinct([key for key in before if key in common])
        == _distinct([key for key in after if key in common]),
        'cloud_before': cloud(old),
        'cloud_after': cloud(new),
    }


def _titles(history, active):
    titles = {
        str(track.get('id')): {
            'title': track.get('title'),
            'service': (track.get('source_evidence') or {}).get('service'),
        }
        for track in active
    }
    for entry in history.get('removed', []):
        titles.setdefault(entry['id'], {'title': entry.get('title'), 'service': entry.get('service')})
    return titles


def _events(history, active):
    index = CopyIndex(active)
    events = []
    for entry in history.get('removed', []):
        moment = parse_time(entry.get('updated_at'))
        if moment is None:
            continue
        kind = 'removed_cloud' if entry.get('service') == 'dropbox' else 'removed_local'
        events.append(
            {
                'at': moment,
                'kind': kind,
                'label': entry.get('label'),
                'reason': entry.get('reason'),
                'id': entry['id'],
                'service': entry.get('service'),
                'copies': index.find(entry),
            }
        )
    playlists = [item for item in history.get('playlists', []) if item.get('attribute') != 1]
    titles = _titles(history, active)
    replacements = set()
    for old in playlists:
        if not old.get('deleted'):
            continue
        deleted_at, created_at = parse_time(old.get('updated_at')), parse_time(old.get('created_at'))
        if deleted_at is None:
            continue
        new = None
        if old.get('name'):
            candidates = [
                item
                for item in playlists
                if item is not old
                and item.get('name') == old['name']
                and parse_time(item.get('created_at'))
                and deleted_at - REBUILD_WINDOW <= parse_time(item['created_at']) <= deleted_at
            ]
            new = max(candidates, key=lambda item: parse_time(item['created_at'])) if candidates else None
        if new is not None:
            replacements.add(new['id'])
            events.append(
                {
                    'at': deleted_at,
                    'kind': 'playlist_rebuilt',
                    'label': old.get('label'),
                    'reason': old.get('reason'),
                    'id': old['id'],
                    'name': old['name'],
                    'rebuild': rebuild(old, new, titles),
                }
            )
        elif created_at is not None and deleted_at - created_at <= TEMPORARY_WINDOW:
            events.append(
                {
                    'at': deleted_at,
                    'kind': 'temporary_playlist',
                    'label': old.get('label'),
                    'reason': old.get('reason'),
                    'id': old['id'],
                    'name': old.get('name'),
                }
            )
        else:
            events.append(
                {
                    'at': deleted_at,
                    'kind': 'playlist_deleted',
                    'label': old.get('label'),
                    'reason': old.get('reason'),
                    'id': old['id'],
                    'name': old.get('name'),
                }
            )
    for item in playlists:
        created_at = parse_time(item.get('created_at'))
        if item.get('deleted') or item['id'] in replacements or created_at is None:
            continue
        events.append(
            {
                'at': created_at,
                'kind': 'playlist_created',
                'label': item.get('label'),
                'reason': item.get('reason'),
                'id': item['id'],
                'name': item.get('name'),
            }
        )
    return sorted(events, key=lambda event: (event['at'], event['kind'], event['id']))


def _batch(group):
    first, last = group[0], group[-1]
    services = {'local': 0, 'cloud': 0, 'unknown': 0}
    for event in group:
        if event['kind'].startswith('removed_'):
            key = (
                'cloud'
                if event.get('service') == 'dropbox'
                else 'local'
                if event.get('service') == 'local'
                else 'unknown'
            )
            services[key] += 1
    removals = first['kind'].startswith('removed_')
    identity = sha256((first['kind'] + first['at'].isoformat() + first['id']).encode('utf-8')).hexdigest()[:16]
    batch = {
        'id': identity,
        'kind': first['kind'],
        'label': first['label'],
        'reasons': sorted({event['reason'] for event in group if event.get('reason')}),
        'start': first['at'].isoformat(),
        'end': last['at'].isoformat(),
        'count': len(group),
        'by_service': services,
        'playlists': [] if removals else _distinct([event.get('name') for event in group if event.get('name')]),
        'copies_remaining': sum(1 for event in group if event.get('copies')) if removals else None,
        'entry_ids': [event['id'] for event in group],
    }
    if first['kind'] == 'playlist_rebuilt':
        batch['rebuilds'] = [event['rebuild'] for event in group]
    return batch


def batches(history, active, gap_seconds=120):
    """Events grouped by kind, label and a time gap of at most ``gap_seconds``."""
    gap = timedelta(seconds=gap_seconds)
    result, group = [], []
    for event in _events(history, active):
        if group and (
            event['kind'] != group[-1]['kind']
            or event['label'] != group[-1]['label']
            or event['at'] - group[-1]['at'] > gap
        ):
            result.append(_batch(group))
            group = []
        group.append(event)
    if group:
        result.append(_batch(group))
    return result

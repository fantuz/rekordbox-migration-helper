"""Read-only keeper advice from saved metadata and recent file evidence."""

from storage_sizes import byte_count


def _rating(value):
    if isinstance(value, bool):
        return None
    try:
        rating = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if not 0 <= rating <= 5:
        return None
    return int(rating) if rating.is_integer() else rating


def _memberships(snapshot, ids):
    memberships = {track_id: {} for track_id in ids}
    playlists = snapshot.get('playlists') or []
    for position, playlist in enumerate(playlists):
        if playlist.get('folder'):
            continue
        key = str(playlist['id']) if playlist.get('id') is not None else position
        name = str(playlist.get('name') or '').strip()
        for track_id in playlist.get('tracks') or []:
            track_memberships = memberships.get(str(track_id))
            if track_memberships is not None:
                track_memberships[key] = name
    return memberships


def keeper_inputs(snapshot, tracks):
    """Collect persisted inputs for all members before applying detail pagination."""
    by_id = {str(track['id']): track for track in tracks}
    memberships = _memberships(snapshot, by_id)
    capabilities = snapshot.get('capabilities') or {}
    membership_captured = capabilities.get('playlist_membership', capabilities.get('playlist_order')) is True
    inputs = {}
    for track_id, track in by_id.items():
        memberships_for_track = memberships[track_id]
        names = sorted(filter(None, memberships_for_track.values()), key=str.casefold)
        count = len(memberships_for_track)
        # XML-derived snapshots can retain membership as per-track names.
        if not count:
            names = sorted({name.strip() for name in track.get('playlists') or []
                            if isinstance(name, str) and name.strip()}, key=str.casefold)
            count = len(names)
        known = count > 0 or membership_captured
        inputs[track_id] = {
            'title': track.get('title'),
            'manual_cues': byte_count(track.get('manual_cues')),
            'auto_cues': byte_count(track.get('auto_cues')),
            'rating': _rating(track.get('rating')),
            'play_count': byte_count(track.get('play_count')),
            'playlist_count': count if known else None,
            'playlists': names if known else None,
        }
    return inputs


def _score(inputs, status):
    manual = inputs['manual_cues'] or 0
    return ((100 + min(manual, 10) if manual else 0)
            + (20 if status == 'playable' else 0)
            + round(4 * (inputs['rating'] or 0))
            + min(inputs['play_count'] or 0, 20)
            + 2 * min(inputs['playlist_count'] or 0, 10)
            + min(inputs['auto_cues'] or 0, 10))


def keeper_advice_from_inputs(inputs, accessibility=None):
    """Choose a stable advisory keeper using optional, fresh cached status evidence."""
    records = {}
    accessibility = accessibility or {}
    for track_id, track_inputs in inputs.items():
        observation = accessibility.get(track_id) or {}
        status = observation.get('status')
        records[track_id] = dict(track_inputs, score=_score(track_inputs, status),
                                 accessibility=status, checked_at=observation.get('checked_at'))
        records[track_id].pop('title', None)
    highest = max((row['score'] for row in records.values()), default=0)
    if not highest:
        return {'suggested_track_id': None, 'reason': 'no_evidence', 'records': records}
    leaders = [track_id for track_id, row in records.items() if row['score'] == highest]
    suggested_id = min(leaders)
    if len(leaders) > 1:
        reason = 'tied_score'
    elif records[suggested_id]['manual_cues']:
        reason = 'manual_cues'
    else:
        reason = 'highest_score'
    return {'suggested_track_id': suggested_id, 'suggested_title': inputs[suggested_id].get('title'),
            'reason': reason, 'records': records}


def keeper_advice(snapshot, tracks, accessibility=None):
    return keeper_advice_from_inputs(keeper_inputs(snapshot, tracks), accessibility)

"""Persist explicitly confirmed Beatport IDs outside the captured library."""
import re

from werkzeug.exceptions import Conflict


PROVIDER = 'beatport'
_ID = re.compile(r'[1-9][0-9]{0,18}')


def catalog_id(value, *, optional=False):
    if optional and value in (None, ''):
        return None
    if not isinstance(value, str) or not _ID.fullmatch(value) or int(value) > 2**63 - 1:
        raise ValueError('Enter a positive numeric Beatport catalog ID')
    return value


def catalog_ids_for_tracks(saved, scope_key, track_ids=None):
    """Read confirmed IDs for one scope or a bounded page of track IDs."""
    result = {}
    query = ('SELECT track_id, provider, catalog_track_id, catalog_release_id, revision '
             'FROM catalog_assignments WHERE scope_key=?')

    def collect(rows):
        for track, provider, track_id, release_id, revision in rows:
            result.setdefault(track, {})[provider] = {
                'track_id': track_id, 'release_id': release_id, 'revision': revision,
            }

    with saved.connection() as db:
        if track_ids is None:
            collect(db.execute(query, (scope_key,)))
        else:
            ids = list(dict.fromkeys(track_ids))
            for offset in range(0, len(ids), 500):
                page = ids[offset:offset + 500]
                predicates = ','.join('?' for _ in page)
                collect(db.execute(query + ' AND track_id IN (' + predicates + ')', (scope_key, *page)))
    return result


def catalog_ids(saved, snapshot):
    tracks = snapshot.get('tracks')
    return catalog_ids_for_tracks(saved, snapshot['scope_key'],
                                  (track['id'] for track in tracks) if tracks is not None else None)


def catalog_id_revision(saved, scope_key):
    with saved.connection() as db:
        return db.execute('SELECT coalesce(sum(revision), 0) FROM catalog_assignments WHERE scope_key=?',
                          (scope_key,)).fetchone()[0]


def save_catalog_ids(saved, snapshot, track_id, provider, track_catalog_id, release_catalog_id, expected_revision):
    if not isinstance(track_id, str) or not any(track['id'] == track_id for track in snapshot['tracks']):
        raise ValueError('Choose a track in this snapshot')
    if provider != PROVIDER:
        raise ValueError('Choose Beatport catalog IDs')
    if type(expected_revision) is not int or expected_revision < 0:
        raise ValueError('Review the current catalog IDs before staging')
    track_catalog_id = catalog_id(track_catalog_id)
    release_catalog_id = catalog_id(release_catalog_id, optional=True)
    key = (snapshot['scope_key'], track_id, provider)
    with saved.connection() as db:
        db.execute('BEGIN IMMEDIATE')
        old = db.execute('SELECT catalog_track_id, catalog_release_id, revision FROM catalog_assignments '
                         'WHERE scope_key=? AND track_id=? AND provider=?', key).fetchone()
        revision = old[2] if old is not None else 0
        if revision != expected_revision:
            raise Conflict('The staged catalog IDs changed. Review the current IDs before staging.')
        # A result without a release ID cannot erase a known release for the same track.
        if old is not None and old[0] == track_catalog_id and release_catalog_id is None:
            release_catalog_id = old[1]
        if old is None or tuple(old)[:2] != (track_catalog_id, release_catalog_id):
            revision += 1
            db.execute('INSERT INTO catalog_assignments(scope_key,track_id,provider,catalog_track_id,catalog_release_id,revision) VALUES (?, ?, ?, ?, ?, ?) '
                       'ON CONFLICT(scope_key, track_id, provider) DO UPDATE SET '
                       'catalog_track_id=excluded.catalog_track_id, catalog_release_id=excluded.catalog_release_id, '
                       'revision=excluded.revision', (*key, track_catalog_id, release_catalog_id, revision))
    return {provider: {'track_id': track_catalog_id, 'release_id': release_catalog_id, 'revision': revision}}

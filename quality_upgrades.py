"""Low-bitrate lossy tracks ranked by recorded use, from saved metadata only.

The list answers which files are worth buying or ripping again first. No audio
is read: the format, bitrate, play count, rating and playlists come from the
selected capture or snapshot, and recorded paths are never returned.
"""

import csv
from io import StringIO
import re

from flask import jsonify, request

from collection_sources import resolve
from insights_routes import spreadsheet_cell
from metadata_export import number
from result_cache import cached_collection, signature
from storage_sizes import byte_count

SOURCE = re.compile(r'(?:capture|snapshot):[a-f0-9]{32}')
DEFAULT_MAX_BITRATE = 256
DEFAULT_MIN_PLAYS = 10
BITRATE_BOUNDS = (1, 2000)
PLAYS_BOUNDS = (0, 1_000_000)
RATING_BOUNDS = (1, 5)
PAGE_SIZE = 50
# M4A and MP4 can hold AAC or Apple Lossless, so those tracks are judged by their recorded bitrate.
LOSSLESS_FORMATS = frozenset({'AIF', 'AIFC', 'AIFF', 'ALAC', 'APPLE LOSSLESS', 'FLAC', 'WAV', 'WAVE'})
CSV_COLUMNS = (
    ('id', 'id'),
    ('title', 'title'),
    ('artist', 'artist'),
    ('format', 'format'),
    ('bitrate', 'bitrate_kbps'),
    ('play_count', 'play_count'),
    ('rating', 'rating'),
    ('playlists', 'playlists'),
)


def _descending(value):
    """Order known values from high to low and unknown values after them."""
    return (1, 0) if value is None else (0, -value)


def _playlist_count(track):
    names = track.get('playlists')
    if not isinstance(names, list):
        return None
    return len({str(name).strip() for name in names} - {''})


def upgrade_candidates(tracks, max_bitrate=DEFAULT_MAX_BITRATE, min_plays=DEFAULT_MIN_PLAYS, min_rating=None):
    """Return ranked upgrade candidates and the counts that explain what was left out.

    A candidate is not in a lossless format, has a recorded bitrate of at most
    ``max_bitrate`` kbps, and has at least ``min_plays`` saved plays. With
    ``min_rating``, a track with at least that many stars also qualifies,
    whatever its play count. Candidates are ranked by plays, then rating, then
    the number of playlists. An unknown bitrate is counted and never read as a
    low one; unknown plays and ratings do not qualify a track and rank last.
    """
    candidates = []
    lossless = unknown_bitrate = 0
    for track in tracks:
        audio_format = str(track.get('format') or '').strip().upper()
        if audio_format in LOSSLESS_FORMATS:
            lossless += 1
            continue
        bitrate = number(track.get('bitrate'))
        if not bitrate:
            # A saved zero is a missing value, not a measurement.
            unknown_bitrate += 1
            continue
        if bitrate > max_bitrate:
            continue
        plays = number(track.get('play_count'), 0, 2**53 - 1)
        rating = number(track.get('rating'), 0, 5)
        used = min_plays == 0 or (plays is not None and plays >= min_plays)
        rated = min_rating is not None and rating is not None and rating >= min_rating
        if not (used or rated):
            continue
        candidates.append(
            {
                'id': str(track.get('id') or ''),
                'title': str(track.get('title') or ''),
                'artist': str(track.get('artist') or ''),
                'format': audio_format,
                'bitrate': bitrate,
                'play_count': plays,
                'rating': rating,
                'playlists': _playlist_count(track),
            }
        )
    candidates.sort(
        key=lambda row: (
            _descending(row['play_count']),
            _descending(row['rating']),
            _descending(row['playlists']),
            row['title'].casefold(),
            row['artist'].casefold(),
            row['id'],
        )
    )
    counts = {'considered': len(tracks), 'lossless': lossless, 'unknown_bitrate': unknown_bitrate}
    return {'candidates': candidates, 'counts': counts}


def _whole(raw, bounds, message):
    value = byte_count(raw, minimum=bounds[0]) if isinstance(raw, str) else None
    if value is None or value > bounds[1]:
        raise ValueError(message)
    return value


def checked_thresholds(values):
    """Read the thresholds from request text. A blank or absent value keeps its default."""
    thresholds = {'max_bitrate': DEFAULT_MAX_BITRATE, 'min_plays': DEFAULT_MIN_PLAYS, 'min_rating': None}
    rules = (
        ('max_bitrate', BITRATE_BOUNDS, 'Enter a maximum bitrate from 1 to 2000 kbps'),
        ('min_plays', PLAYS_BOUNDS, 'Enter a minimum play count from 0 to 1000000'),
        ('min_rating', RATING_BOUNDS, 'Enter a minimum rating from 1 to 5 stars'),
    )
    for name, bounds, message in rules:
        raw = values.get(name)
        if raw not in (None, ''):
            thresholds[name] = _whole(raw, bounds, message)
    return thresholds


def checked_offset(raw):
    if raw in (None, ''):
        return 0
    return _whole(raw, (0, 2**53 - 1), 'Enter a whole, non-negative result offset')


def candidates_csv(rows):
    """Write every candidate as CSV. Saved tags that a spreadsheet would run as a formula are kept as text."""
    stream = StringIO(newline='')
    writer = csv.writer(stream)
    writer.writerow(heading for _, heading in CSV_COLUMNS)
    for row in rows:
        writer.writerow(spreadsheet_cell(row[field]) for field, _ in CSV_COLUMNS)
    return '\ufeff' + stream.getvalue()


def register(owner):
    app = owner.app

    def selection():
        """Validate the request before the collection is read, then rank the whole collection."""
        thresholds = checked_thresholds(request.args)
        source = request.args.get('source', '')
        if not SOURCE.fullmatch(source) or signature(owner, source) is None:
            raise ValueError('Choose a saved collection snapshot')
        return source, thresholds, upgrade_candidates(resolve(owner, source)['tracks'], **thresholds)

    @app.get('/api/collection/quality-upgrades')
    @cached_collection(owner, vary=lambda: 'quality-upgrades-v1')
    def quality_upgrades():
        offset = checked_offset(request.args.get('offset'))
        source, thresholds, result = selection()
        rows = result['candidates']
        return jsonify(
            source=source,
            rows=rows[offset : offset + PAGE_SIZE],
            total=len(rows),
            offset=offset,
            page_size=PAGE_SIZE,
            counts=result['counts'],
            **thresholds,
        )

    @app.get('/api/collection/quality-upgrades.csv')
    def quality_upgrades_csv():
        _, _, result = selection()
        headers = {'Content-Disposition': 'attachment; filename="quality-upgrades.csv"'}
        return app.response_class(candidates_csv(result['candidates']), mimetype='text/csv', headers=headers)

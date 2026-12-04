"""Low-bitrate lossy tracks ranked by recorded use, from saved metadata only.

The list answers which files are worth buying or ripping again first. No audio
is read: the format, bitrate, play count, rating and playlists come from the
selected capture or snapshot, and recorded paths are never returned.
"""

from collections import OrderedDict
import csv
from io import StringIO
import re
from threading import Event, RLock

from flask import jsonify, request

from collection_sources import shared
from insights_routes import spreadsheet_cell
from metadata_export import number
from result_cache import signature
from storage_sizes import byte_count

SOURCE = re.compile(r'(?:capture|snapshot):[a-f0-9]{32}')
DEFAULT_MAX_BITRATE = 256
DEFAULT_MIN_PLAYS = 10
BITRATE_BOUNDS = (1, 2000)
PLAYS_BOUNDS = (0, 1_000_000)
RATING_BOUNDS = (1, 5)
PAGE_SIZE = 50
# Ranked lists held in memory, newest last. Pages and the CSV of one list are cut from the same ranking.
RANKINGS_KEPT = 2
LOSSLESS_FORMATS = frozenset({'AIF', 'AIFC', 'AIFF', 'ALAC', 'APPLE LOSSLESS', 'FLAC', 'WAV', 'WAVE'})
# M4A and MP4 can hold AAC or Apple Lossless. AAC is not stored above this rate, so a higher one is lossless.
LOSSLESS_CONTAINERS = frozenset({'M4A', 'MP4'})
AAC_CEILING = 512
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


def _playlist_count(track, membership):
    names = track.get('playlists')
    if not isinstance(names, list):
        return None
    count = len({str(name).strip() for name in names} - {''})
    # Without captured membership an empty list says nothing; saved names still count.
    return count if count or membership else None


def membership_captured(library):
    """Whether the library recorded playlist membership, by the rule of the statistics counters."""
    capabilities = library.get('capabilities') or {}
    return capabilities.get('playlist_membership', capabilities.get('playlist_order')) is True


def upgrade_candidates(
    tracks, max_bitrate=DEFAULT_MAX_BITRATE, min_plays=DEFAULT_MIN_PLAYS, min_rating=None, membership=True
):
    """Return ranked upgrade candidates and the counts that explain what was left out.

    A candidate is not in a lossless format, has a recorded bitrate of at most
    ``max_bitrate`` kbps, and has at least ``min_plays`` saved plays. With
    ``min_rating``, a track with at least that many stars also qualifies,
    whatever its play count. Candidates are ranked by plays, then rating, then
    the number of playlists. An unknown bitrate is counted and never read as a
    low one; unknown plays and ratings do not qualify a track and rank last.
    An M4A or MP4 record above ``AAC_CEILING`` kbps is counted as lossless,
    whatever the limit; at or below it the record is judged by its bitrate.
    With ``membership`` false, a track without saved playlist names has an
    unknown playlist count, not zero.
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
        if audio_format in LOSSLESS_CONTAINERS and bitrate > AAC_CEILING:
            lossless += 1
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
                'playlists': _playlist_count(track, membership),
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
    rankings = OrderedDict()
    # Lists being ranked, each with the event that other requests for the same list wait for.
    ranking = {}
    generation = 0
    guard = RLock()

    def clear_cache():
        nonlocal generation
        with guard:
            rankings.clear()
            generation += 1

    owner.clear_quality_upgrade_cache = clear_cache

    def selection():
        """Validate the request before the collection is read, then rank the whole collection once.

        Every page and the CSV of one list are cut from the same ranking, so paging does not decode the
        collection again. The ranking is kept in memory under the state of the saved collection and the
        limits; pages are not written to the shared collection result cache, where a long list would push
        out other results. The lock is held only to read and store rankings, so a page of a kept list and
        cache clearing do not wait while another list is read. Requests for a list that is being ranked
        wait for that ranking instead of ranking it again.
        """
        thresholds = checked_thresholds(request.args)
        source = request.args.get('source', '')
        stamp = signature(owner, source) if SOURCE.fullmatch(source) else None
        if stamp is None:
            raise ValueError('Choose a saved collection snapshot')
        key = (str(owner.DATA.resolve()), source, repr(stamp), *thresholds.values())
        while True:
            with guard:
                result = rankings.get(key)
                if result is not None:
                    rankings.move_to_end(key)
                    return source, thresholds, result, True
                pending = ranking.get(key)
                if pending is None:
                    pending = ranking[key] = Event()
                    started = generation
                    break
            # Take the other request's ranking once it is kept, or rank here if it was not kept.
            pending.wait()
        try:
            # Ranking only reads the tracks, so it uses the library the other views share.
            library = shared(owner, source)
            result = upgrade_candidates(library['tracks'], membership=membership_captured(library), **thresholds)
            # A collection replaced while it was read, or a ranking begun before the caches were cleared, is
            # not kept; the next request ranks it again.
            current = signature(owner, source) == stamp
            with guard:
                if current and started == generation:
                    rankings[key] = result
                    while len(rankings) > RANKINGS_KEPT:
                        rankings.popitem(last=False)
        finally:
            with guard:
                del ranking[key]
            pending.set()
        return source, thresholds, result, False

    @app.get('/api/collection/quality-upgrades')
    def quality_upgrades():
        offset = checked_offset(request.args.get('offset'))
        source, thresholds, result, held = selection()
        rows = result['candidates']
        response = jsonify(
            source=source,
            rows=rows[offset : offset + PAGE_SIZE],
            total=len(rows),
            offset=offset,
            page_size=PAGE_SIZE,
            counts=result['counts'],
            **thresholds,
        )
        response.headers['X-Workbench-Cache'] = 'hit' if held else 'miss'
        return response

    @app.get('/api/collection/quality-upgrades.csv')
    def quality_upgrades_csv():
        _, _, result, _ = selection()
        headers = {'Content-Disposition': 'attachment; filename="quality-upgrades.csv"'}
        return app.response_class(candidates_csv(result['candidates']), mimetype='text/csv', headers=headers)

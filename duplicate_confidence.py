"""Rank duplicate candidates using recorded metadata without accessing files."""
import unicodedata

from reference_views import recorded_path
from track_flags import missing_tag


CONFIDENCE_TIERS = (
    'same_path', 'normalized_path_size', 'metadata_duration', 'limited', 'conflicting',
)
CONFIDENCE_CONFLICT_EVIDENCE = ('size_differs', 'duration_differs', 'isrc_differs')


def _current_file(value):
    if not isinstance(value, str) or value.endswith(('/', '\\')):
        return None
    path = recorded_path(value)
    return path if path is not None and path.name else None


def _normalized_label(value):
    if not isinstance(value, str):
        return ''
    return ' '.join(unicodedata.normalize('NFKC', value).casefold().split())


def _artist_title(track):
    return tuple('' if missing_tag(track, field) else _normalized_label(track.get(field))
                 for field in ('artist', 'title'))


def confidence_tier(tracks, comparison):
    """Classify the full candidate group from strongest agreement to conflict.

    Known conflicting sizes, durations or ISRCs override path agreement.
    Canonical path agreement requires a saved size for every record. The
    weaker metadata tier requires complete duration evidence and labels.
    """
    if len(tracks) < 2:
        return 'limited'

    evidence = comparison['evidence']
    if any(evidence[key] for key in CONFIDENCE_CONFLICT_EVIDENCE):
        return 'conflicting'

    first = tracks[0]
    first_value = first.get('current_path')
    path = _current_file(first_value)
    if path is not None:
        if all(track.get('current_path') == first_value for track in tracks[1:]):
            return 'same_path'
        if evidence['size_agrees'] and all(
                _current_file(track.get('current_path')) == path for track in tracks[1:]):
            return 'normalized_path_size'

    if evidence['duration_close']:
        labels = _artist_title(first)
        if all(labels) and all(_artist_title(track) == labels for track in tracks[1:]):
            return 'metadata_duration'
    return 'limited'

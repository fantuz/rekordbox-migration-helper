"""Advisory captured metadata flags, independent of live audio availability."""
from unicodedata import normalize

from cloud_file_status import PATH_FIELDS
from metadata_export import number
from reference_views import recorded_path

GAP_FIELDS = {'artist': 'missing_artist', 'album': 'missing_album'}
PLACEHOLDER_TAGS = {field: frozenset(('unknown', 'unknown ' + field, 'unknown' + field))
                    for field in (*GAP_FIELDS, 'title', 'genre')}
FLAGS = {'zero_duration': 'Zero duration', 'zero_size': 'Zero recorded size',
         'missing_artist': 'Missing artist', 'missing_album': 'Missing album',
         'placeholder': 'Placeholder tag or folder'}
INTEGRITY_GAP_FLAGS = ('missing_genre', 'missing_year')


def _label(value):
    return ' '.join(normalize('NFKC', value).casefold().split()) if isinstance(value, str) else ''


def missing_tag(track, field):
    """Use saved tags alone when deciding whether metadata can corroborate identity."""
    label = _label(track.get(field))
    return not label or label in PLACEHOLDER_TAGS[field]


def _placeholder_folders(track):
    for field in PATH_FIELDS:
        value = track.get(field)
        if not isinstance(value, str) or ('unknown' not in value.casefold() and '%' not in value):
            continue
        path = recorded_path(value)
        if path is None:
            continue
        dirs = path.parts[1:-1]
        # Export paths place artist and album immediately before the filename.
        if len(dirs) >= 2 and _label(dirs[-2]) in ('unknown artist', 'unknownartist'):
            return True
        if dirs and _label(dirs[-1]) in ('unknown album', 'unknownalbum'):
            return True
    return False


def metadata_gaps(track):
    result = []
    placeholder = False
    for field, key in GAP_FIELDS.items():
        label = _label(track.get(field))
        is_placeholder = label in PLACEHOLDER_TAGS[field]
        placeholder |= is_placeholder
        if not label or is_placeholder:
            result.append(key)
    if placeholder or _placeholder_folders(track):
        result.append('placeholder')
    return result


def integrity_metadata_gaps(track):
    """Additional saved tag checks used by the integrity checklist and DJ Insights."""
    result = []
    if missing_tag(track, 'genre'):
        result.append('missing_genre')
    if number(track.get('year'), 1000, 2999) is None:
        result.append('missing_year')
    return result


def flags(track, *, gaps=None):
    result = []
    duration=track.get('duration',track.get('duration_seconds'))
    size=track.get('size',track.get('size_bytes'))
    # bools, blanks and unknown values are not recorded numeric zero.
    for key,value in (('zero_duration',duration),('zero_size',size)):
        if value is not None and not isinstance(value,bool) and str(value).strip() and number(value)==0:
            result.append(key)
    result.extend(metadata_gaps(track) if gaps is None else gaps)
    return result


def checked_flag(value):
    if value not in ('',*FLAGS):raise ValueError('Choose a supported metadata flag.')
    return value

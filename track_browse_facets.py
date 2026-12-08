"""Read-only row facets for browse views; never open media or contact a provider."""
from collections import Counter
import json
from pathlib import PurePath

import cloud_analysis

ACCESS = ('accessible', 'unavailable', 'unverified', 'unchecked', 'online_only')
STARS = ('rated', '0', '1', '2', '3', '4', '5', 'unknown')
BROWSER_AUDIO = ('mp3','wav','wave','flac','ogg','opus','m4a','aac')
FACETS = {'access': ACCESS, 'audition': ('browser_candidate', 'not_verified'),
          'location': cloud_analysis.OPTIONS[1:], 'stars': STARS}


def filters(values):
    result = {}
    for name, allowed in FACETS.items():
        value = values.get('browse_' + name, '')
        mode = values.get('browse_' + name + '_mode', 'keep')
        if value not in ('', *allowed) or mode not in ('keep', 'exclude'):
            raise ValueError('Choose a supported track browse filter')
        if value:
            result[name] = (value, mode)
    return result


def browser_formats(values):
    raw=values.get('browse_formats','')
    if not isinstance(raw,str) or len(raw)>80:
        raise ValueError('Choose supported browser audio types')
    formats=set(raw.split(',')) if raw else set()
    if formats-set(BROWSER_AUDIO):
        raise ValueError('Choose supported browser audio types')
    return formats


def evidence(store, source, scope):
    """One read snapshot. Path availability is tied to this exact scanned source."""
    with store.connection() as db:
        db.execute('BEGIN')
        local = {row['track_id']: (row['status'], row['cloud_state'], row['filename'], row['providers']) for row in db.execute(
            'SELECT track_id,status,cloud_state,filename,providers FROM file_health_records WHERE source=?', (source,))}
        ratings = {row['track_id']: json.loads(row['value']) for row in db.execute(
            "SELECT track_id,value FROM overrides WHERE scope_key=? AND field='rating'", (scope,))}
    return local, ratings


def access_flags(record):
    if record is None:
        return ('unchecked',)
    status, cloud_state, _, _ = record
    if cloud_state == 'online_only':
        return ('unavailable', 'online_only')
    if cloud_state == 'not_local' or status in ('missing', 'inaccessible'):
        return ('unavailable',)
    return ('accessible',) if status == 'playable' else ('unverified',)


def audition_flags(record, formats):
    """Prediction for direct browser audition, never decoder or FFmpeg evidence."""
    if record:
        status, cloud_state, filename, providers=record
        if (status=='playable' and cloud_state=='local' and not providers and filename and
                PurePath(filename).suffix[1:].casefold() in formats):
            return ('browser_candidate',)
    return ('not_verified',)


def rating_flags(value):
    if type(value) not in (int, float) or value not in range(6):
        return ('unknown',)
    return (str(int(value)), 'rated') if value else ('0',)


def location_flags(row):
    if not row.get('provider_checked'):
        return ('unknown',)
    mask = row.get('providers', 0)
    return tuple(name for name, bit in (('dropbox', 1), ('google_drive', 2)) if mask & bit) or ('other',)


def apply(rows, values, local, ratings, identity, cloud_rows=None):
    """Return filtered rows and counterfactual counts per dimension.

    A facet's count includes rows satisfying all other dimensions; changing one
    control does not silently change what its own options are counting.
    Playlist repeats are rows, not deduplicated tracks.
    """
    selected = filters(values)
    formats = browser_formats(values)
    counts = {name: Counter() for name in FACETS}
    result = []
    for row in rows:
        key = str(row[identity])
        flags = {
            'access': access_flags(local.get(key)),
            'audition': audition_flags(local.get(key),formats),
            'location': location_flags(row if cloud_rows is None else cloud_rows.get(key, {})),
            'stars': rating_flags(ratings.get(key, row.get('rating'))),
        }
        mismatched = [name for name, (value, mode) in selected.items()
                      if (value in flags[name]) != (mode == 'keep')]
        if not mismatched:
            result.append(row)
            for name, counter in counts.items():
                counter.update(flags[name])
        elif len(mismatched) == 1:
            name = mismatched[0]
            counts[name].update(flags[name])
    return result, {name: {key: counts[name][key] for key in keys} for name, keys in FACETS.items()}


def browse_result(owner, store, snapshot, source, result, values):
    """Attach facets before an intelligence or history list is paginated."""
    from result_order import scan_statuses

    if values.get('track_facets')!='1' and not filters(values):
        return result, scan_statuses(store,snapshot)
    if source=='workspace':source=snapshot['scope_key']
    if not source.startswith(('capture:','snapshot:','session:')):source='snapshot:'+source
    local,ratings=evidence(store,source,snapshot['scope_key'])
    locate=cloud_analysis.classifier(cloud_analysis.context(owner,source,snapshot,store))
    wanted={str(row['track_id']) for row in result['rows']}
    cloud={str(t['id']):locate(t) for t in snapshot['tracks'] if str(t['id']) in wanted}
    rows,counts=apply(result['rows'],values,local,ratings,'track_id',cloud)
    return {**result,'rows':rows,'browse_facets':counts}, {key:state[0] for key,state in local.items()}

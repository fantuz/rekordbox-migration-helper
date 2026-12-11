"""Read-only statistics, candidate groups and references for saved collections."""
from collections import Counter, defaultdict
from functools import lru_cache
from hashlib import sha256
from threading import Semaphore
import math
import ntpath
import re
import unicodedata

from result_cache import cached_collection, signature as collection_signature
from flask import g, jsonify, request
from werkzeug.exceptions import Conflict

from collection_sources import shared, source_report, stamp as source_stamp
from duplicate_analysis import analysis_evidence, analysis_folder_key, analysis_inputs
from duplicate_confidence import CONFIDENCE_TIERS, confidence_tier
from duplicate_evidence import EVIDENCE_KEYS, RECORDED_SIZE_FIELDS, isrc_key, recorded_comparisons
import duplicate_hash
from duplicate_keeper import keeper_advice_from_inputs, keeper_inputs
from duplicate_paths import relative_groups, review_path_reader, validate_review_roots
from duplicate_usb import usb_candidates, usb_record_links
from file_status_cache import cached_statuses_for_keys, fingerprint, provider_context as playback_roots
from file_health import local_request
from history_browser import added_years
from onetagger_catalog_ids import catalog_id_revision, catalog_ids_for_tracks
from reference_views import recorded_path
from track_flags import missing_tag
from track_identity import beatport_filename_hint, beatport_id_query, library_id_query
from workbench_store import Store, encoded
from chart_views import collection_charts,hide_unknown
import cloud_analysis
import collection_storage
import key_notation
import metadata_sidecars
import shared_library
from storage_sizes import byte_count


def normalized(value):
    return ' '.join(unicodedata.normalize('NFKC', str(value or '')).casefold().split())


def path_key(value):
    value = str(value or '').replace('\\', '/')
    # Case is significant on POSIX. Windows drive/UNC paths compare case-insensitively.
    return ntpath.normpath(value).casefold() if re.match(r'^[A-Za-z]:/', value) or value.startswith('//') else value


def length_bounds(values):
    minimum = float(values.get('min') or 0) * 60
    maximum = float(values['max']) * 60 if values.get('max') else math.inf
    if values.get('max') and not math.isfinite(maximum):
        raise ValueError('Enter a finite maximum length')
    return minimum, maximum


def tracks_by_length(tracks, minimum, maximum):
    if not math.isfinite(minimum) or minimum < 0 or maximum < minimum or math.isnan(maximum):
        raise ValueError('Enter a finite, non-negative length range')
    return [track for track in tracks if
            (track.get('duration') is None and minimum == 0 and maximum == math.inf) or
            (track.get('duration') is not None and minimum <= track['duration'] <= maximum)]


def statistics_cohort(snapshot,minimum,maximum,provider,cloud_context,hide_sidecars):
    tracks = tracks_by_length(snapshot['tracks'], minimum, maximum)
    tracks,sidecars=metadata_sidecars.select(tracks,hide_sidecars)
    selected,cloud=cloud_analysis.select_with_evidence(tracks,provider,cloud_context)
    return selected,sidecars,cloud


def statistics(snapshot, minimum=0, maximum=math.inf, report=None, hide=False, provider="all",
               cloud_context=None, hide_sidecars=False, *, owner=None, source=''):
    hide=hide_unknown(hide)
    selected,sidecars,cloud=statistics_cohort(snapshot,minimum,maximum,provider,cloud_context,hide_sidecars)
    tracks = [track for track, _ in selected]
    storage = collection_storage.recorded_storage(selected)
    storage['observed'] = collection_storage.observed_storage(
        owner, source, tracks, (cloud_context or {}).get('mappings', []))
    def count(fields, predicate):
        return None if any(any(t.get(f) is None for f in fields) for t in tracks) else sum(predicate(t) for t in tracks)
    counters = {'total': len(tracks), 'dropbox_paths':cloud['selected_counts']['dropbox'],
                'google_drive_paths':cloud['selected_counts']['google_drive'],
                'analysed': count(['analysed'], lambda t: bool(t['analysed'])),
                'rated': count(['rating'], lambda t: t['rating'] > 0),
                'full_manual': count(['manual_cues', 'auto_cues'], lambda t: t['manual_cues'] > 0 and t['auto_cues'] == 0),
                'mixed': count(['manual_cues', 'auto_cues'], lambda t: t['manual_cues'] > 0 and t['auto_cues'] > 0),
                'only_auto': count(['manual_cues', 'auto_cues'], lambda t: t['manual_cues'] == 0 and t['auto_cues'] > 0),
                'no_cues': count(['manual_cues', 'auto_cues'], lambda t: t['manual_cues'] + t['auto_cues'] == 0),
                'no_cues_no_plays': count(['manual_cues', 'auto_cues', 'play_count'], lambda t: t['manual_cues'] + t['auto_cues'] == 0 and t['play_count'] == 0)}
    for name, field in [('albums', 'album'), ('authors', 'artist'), ('composers', 'composer')]:
        counters[name] = len({str(t.get(field) or '').strip().casefold() for t in tracks if str(t.get(field) or '').strip()})
    playlists = [p for p in snapshot.get('playlists', []) if not p.get('folder')]
    ids = {t['id'] for t in tracks}
    capabilities=snapshot.get('capabilities', {})
    known_playlists = capabilities.get('playlist_membership', capabilities.get('playlist_order', False)) is True
    counters.update(total_playlists=len(playlists) if known_playlists else None,
                    playlists=sum(bool(ids.intersection(p['tracks'])) for p in playlists) if known_playlists else None,
                    broken_xml_targets=None, broken_database_links=None, orphan_analysis_folders=None,
                    missing_media=None, orphan_media=None)
    # An XML-only report records its database as None; it has no link health.
    health = ((report or {}).get('database') or {}).get('health') or {}
    counters['broken_database_links'] = health.get('broken_track_links')
    counters['orphan_analysis_folders'] = health.get('unlinked_analysis_folders')
    bins = [(30, '< 30 sec'), (60, '30–60 sec'), (180, '1–3 min'), (300, '3–5 min'),
            (600, '5–10 min'), (1800, '10–30 min'), (3600, '30–60 min'), (math.inf, '> 60 min')]
    counts = [0] * len(bins)
    for t in tracks:
        if t.get('duration') is None:
            continue
        for n, (limit, _) in enumerate(bins):
            if t['duration'] < limit:
                counts[n] += 1
                break
    histogram=[{'label': label, 'count': n} for (_, label), n in zip(bins, counts)]
    additions=added_years(tracks)
    return {'counters': counters, 'sidecars':sidecars,'cloud':cloud,'storage':storage,'histogram':histogram,
            'addition_dates':additions,'charts':collection_charts(tracks,histogram,additions,hide),'hide_unknown':hide,
            'unknown_duration': sum(t.get('duration') is None for t in tracks),
            'scope': 'captured', 'note': 'Captured metadata; unknown fields stay unverified. Relationship counts cover the full source. Audio availability requires a local scan.'}


REFERENCE_PAGE_SIZE = 100
# Everything a File references request says except its page, with the value used when it says nothing.
REFERENCE_ARGUMENTS = (('mode', 'all'), ('group_by', 'none'), ('q', ''), ('key', ''), ('provider', 'all'),
                       ('hide_metadata_sidecars', False), ('sort', 'title'), ('direction', 'asc'))
PATH_REVIEW_BASES = ('relative_path', 'usb_export')
DUPLICATE_BASES = ('path', 'metadata', 'isrc', 'catalog_id', 'filename_id', 'stale_path', *PATH_REVIEW_BASES)
READ_ONLY_BASES = ('stale_path', *PATH_REVIEW_BASES)
DUPLICATE_REVIEW_STATES = ('unreviewed', 'keep_separate', 'candidate')


def duplicate_buckets(tracks, basis, catalog):
    buckets = defaultdict(list)
    stale_paths = collection_storage.current_path_conflicts(tracks) if basis == 'stale_path' else None
    for track in tracks:
        if stale_paths is not None:
            path = recorded_path(track.get('current_path'))
            if path in stale_paths:
                buckets[path].append(track)
            continue
        if basis == 'catalog_id':
            for provider, record in catalog.get(track['id'], {}).items():
                if record['track_id']:
                    buckets[provider, record['track_id']].append(track)
            continue
        if basis == 'filename_id':
            hint = beatport_filename_hint(track)
            if hint:
                buckets['beatport', hint].append(track)
            continue
        if basis == 'path':
            key = path_key(track.get('current_path'))
        elif basis == 'isrc':
            key = isrc_key(track.get('isrc'))
        else:
            if missing_tag(track, 'artist') or missing_tag(track, 'title'):
                continue
            fields = (normalized(track.get('artist')), normalized(track.get('title')))
            key = fields if all(fields) else None
        if key:
            buckets[key].append(track)
    return buckets


def duplicate_entries(tracks, basis, catalog, roots, read_path):
    if basis == 'relative_path':
        for key, members in relative_groups(tracks, roots, read_path=read_path):
            yield key, members, {}, 'group'
    elif basis == 'usb_export':
        for key, members, rules in usb_candidates(tracks):
            yield key, members, rules, 'group'
        for track, rules in usb_record_links(tracks):
            yield track['id'], [track], {track['id']: rules}, 'reference'
    else:
        for key, members in duplicate_buckets(tracks, basis, catalog).items():
            if len(members) >= 2:
                yield key, members, {}, 'group'


def duplicate_identity(basis, key, member_ids, entry_kind):
    parts = [basis]
    if basis in ('catalog_id', 'filename_id'):
        parts.extend(key)
    if entry_kind == 'reference':
        parts.append(entry_kind)
    parts.extend(member_ids)
    return sha256('\0'.join(parts).encode()).hexdigest()[:32]


def duplicate_groups(snapshot, basis='path', catalog=None, roots=(), *, read_path=None):
    if basis not in DUPLICATE_BASES:
        raise ValueError('Choose a supported duplicate grouping basis')
    result = []
    for key, members, rules, entry_kind in duplicate_entries(snapshot['tracks'], basis, catalog or {}, roots, read_path):
        members = sorted(members, key=lambda track: track['id'])
        evidence = None
        if basis in ('catalog_id', 'filename_id'):
            provider, track_id = key
            evidence = {'provider': provider, 'track_id': track_id, 'confirmed': basis == 'catalog_id'}
        identity = duplicate_identity(basis, key, (track['id'] for track in members), entry_kind)
        result.append({'id': identity, 'basis': basis, 'tracks': members, 'count': len(members),
                       'entry_kind': entry_kind, 'catalog_evidence': evidence,
                       'member_path_rules': rules,
                       'path_rules': sorted({rule for values in rules.values() for rule in values}),
                       **recorded_comparisons(members)})
    return sorted(result, key=lambda group: (-group['count'], group['id']))


def review_paths(tracks, read_path):
    for track in tracks:
        value = track.get('current_path')
        if isinstance(value, str) and value and (path := read_path(value)) is not None:
            yield path


def root_labels(paths, *, stripped=False):
    values = {path.stripped_root if stripped else path.root for path in paths}
    return sorted((value.as_posix() for value in values), key=lambda label: (label.casefold(), label))


def track_search(raw_query, catalog, fields, *, compare_isrc=False):
    library_id = library_id_query(raw_query)
    beatport_id = beatport_id_query(raw_query)
    query = normalized(raw_query).replace('\\', '/')
    identifier = isrc_key(query) if compare_isrc else None

    def matches(track):
        if library_id is not None:
            return track['id'] == library_id
        confirmed = catalog.get(track['id'], {}).get('beatport', {}).get('track_id')
        if beatport_id is not None:
            return bool(beatport_id and confirmed == beatport_id)
        return (not query or query == confirmed
                or bool(identifier and identifier == isrc_key(track.get('isrc')))
                or query in normalized(' '.join(str(track.get(f) or '') for f in fields)).replace('\\', '/'))

    return matches


def duplicate_review_keys(source, scope):
    """Workspace decisions used one shared key before review ownership was captured."""
    keys = ['duplicate_reviews:' + source]
    if source == 'workspace' and scope.startswith('session:'):
        keys.append('duplicate_reviews:' + scope)
    return keys


def sidecar_groups(groups, hide=False):
    """Retain candidate identities/review notes while hiding sidecar members."""
    hiding=metadata_sidecars.enabled(hide)
    members=[t for group in groups for t in group['tracks']]
    _,summary=metadata_sidecars.select(members,hiding)
    if not hiding:return groups,summary
    result=[]
    for group in groups:
        tracks=[t for t in group['tracks'] if not metadata_sidecars.is_sidecar(t)]
        if len(tracks)<2:continue
        result.append({**group, 'tracks':tracks, 'count':len(tracks), **recorded_comparisons(tracks)})
    return result,summary


def duplicate_path_facets(tracks, hide_sidecars, saved_reviews):
    """Count visible path groups while looking up reviews by their original membership."""
    groups = 0
    missing_artist = Counter()
    for key, members, _, kind in duplicate_entries(tracks, 'path', {}, (), None):
        visible = [track for track in members if not metadata_sidecars.is_sidecar(track)] if hide_sidecars else members
        if len(visible) < 2:
            continue
        groups += 1
        if any(missing_tag(track, 'artist') for track in visible):
            status = 'unreviewed'
            if saved_reviews:
                identity = duplicate_identity('path', key, sorted(track['id'] for track in members), kind)
                status = saved_reviews.get(identity, status)
            missing_artist[status] += 1
    return groups, {'': missing_artist.total(), **{status: missing_artist[status] for status in DUPLICATE_REVIEW_STATES}}


def advisory_preset_counts(count):
    return {'': count, 'unreviewed': count, 'keep_separate': 0, 'candidate': 0}


def duplicate_record_limit(raw):
    if raw == '':
        return None
    value = byte_count(raw, minimum=2)
    if value is None:
        raise ValueError('Enter a whole number of at least two records')
    return value


def duplicate_size_limit(mode, raw):
    if not mode and raw == '':
        return None
    if mode not in ('within_bytes', 'within_percent', 'above_percent'):
        raise ValueError('Choose a supported recorded size tolerance')
    if mode == 'within_bytes':
        limit = byte_count(raw)
    else:
        try:
            limit = float(raw)
        except ValueError:
            limit = None
    if limit is None or not math.isfinite(limit) or limit < 0:
        raise ValueError('Enter a non-negative recorded size tolerance')
    return limit


def matches_duplicate_size(group, mode, limit):
    if limit is None:
        return True
    delta = group['recorded_size_delta']
    if delta is None:
        return False
    if mode == 'above_percent':
        return group['recorded_size_delta_percent'] > limit
    if group['recorded_size_known'] != group['count']:
        return False
    return (delta if mode == 'within_bytes' else group['recorded_size_delta_percent']) <= limit


def duplicate_record_counts(rows):
    sizes = Counter(row['count'] for row in rows)
    return {'2': sizes[2], **{str(limit): sum(groups for count, groups in sizes.items() if count >= limit)
                             for limit in (3, 5, 10)}}


def sort_collection_rows(rows, view, field, direction):
    """Sort the complete filtered result before taking a page."""
    allowed = {'duplicates': {'title', 'count', 'root_count', 'duration_spread', 'recorded_size_delta',
                              'confidence_tier', 'review'},
               'references': {'title', 'tonality', 'current_path', 'original_path', 'analysis_path', 'size'}}
    if field not in allowed[view] or direction not in ('asc', 'desc'):
        raise ValueError('Choose a supported collection sort column and direction')
    # Stable tie-breaker makes consecutive pages repeatable across requests.
    ordered = sorted(rows, key=lambda row: str(row.get('id') or ''))
    present, unknown = [], []
    review_rank = {'unreviewed': 0, 'candidate': 1, 'keep_separate': 2}
    for row in ordered:
        value = row.get(field)
        if field == 'tonality':
            value = key_notation.camelot_sort_key(value)
        elif field == 'size' and (type(value) is not int or value < 0):
            value = None
        elif field == 'review' and value:
            value = review_rank.get(value, 99)
        elif field == 'confidence_tier':
            value = CONFIDENCE_TIERS.index(value) if value in CONFIDENCE_TIERS else None
        elif field not in ('count', 'root_count', 'duration_spread', 'recorded_size_delta', 'size'):
            value = normalized(value) or None
        if value is None:
            unknown.append(row)
        else:
            present.append((value, row))
    present.sort(key=lambda item: item[0], reverse=direction == 'desc')
    return [row for _, row in present] + unknown


def register(owner):
    app = owner.app
    hash_slot = Semaphore(1)
    # Classified and sorted File references for the two most recent sets of arguments, so that a later
    # page is a slice. Rows hold the shared library's values: about 35 MB at 100,000 tracks, up to
    # about 80 MB when grouped. A list is only read once it is built.
    reference_lists = shared_library.Recent(2)
    def source():
        # Every view here only reads the library, so requests share one decoded copy of it.
        value = request.args.get('source', '')
        return value, shared(owner, value)
    def page(rows, size=50):
        offset = max(0, int(request.args.get('offset', 0)))
        return {'rows': rows[offset:offset + size], 'total': len(rows), 'offset': offset}
    def reviews(key,snapshot):
        saved = Store(owner.DATA / 'workbench-sidecar.sqlite3')
        values = {}
        for name in duplicate_review_keys(key,snapshot.get('scope_key','')):
            values.update(saved.setting(name, {}))
        return values

    def cloud_context():return cloud_analysis.context(owner,request.args.get('source',''))
    def cloud_signature():return cloud_analysis.signature(cloud_context())
    def catalog_signature():
        key = request.args.get('source', '')
        saved = Store(owner.DATA / 'workbench-sidecar.sqlite3')
        if key.startswith('snapshot:'):
            with saved.connection() as db:
                row = db.execute('SELECT scope_key FROM snapshots WHERE id=?', (key[9:],)).fetchone()
            key = row['scope_key'] or '' if row else ''
        return ['catalog-identities-v1', cloud_signature(), catalog_id_revision(saved, key)]
    def duplicate_root_options():
        if 'duplicate_root_options' not in g:
            saved = Store(owner.DATA / 'workbench-sidecar.sqlite3')
            g.duplicate_root_options = saved.setting('duplicate_roots:' + request.args.get('source', ''), [])
        return g.duplicate_root_options

    def duplicate_signature():
        return ['duplicate-advisory-v4', catalog_signature(), duplicate_root_options()]

    def duplicate_facets_signature():
        key = request.args.get('source', '')
        saved = Store(owner.DATA / 'workbench-sidecar.sqlite3')
        return [duplicate_signature(), saved.setting('duplicate_reviews:' + key, {})]

    def keeper_file_context():
        if 'keeper_file_context' not in g:
            g.keeper_file_context = (cloud_context()['mappings'], playback_roots())
        return g.keeper_file_context

    def duplicate_detail_signature():
        return [duplicate_signature(), keeper_file_context()]
    def catalog_lookup(snapshot, track_ids=None):
        return catalog_ids_for_tracks(Store(owner.DATA / 'workbench-sidecar.sqlite3'),
                                      snapshot.get('scope_key') or '', track_ids)
    def statistics_signature():
        return ['storage-formats-and-coverage-v2', cloud_signature(),
                collection_storage.observation_signature(owner, request.args.get('source',''))]

    def stale_path_groups(snapshot, provider, configuration):
        minimum, maximum = length_bounds(request.args)
        selected, sidecars, _ = statistics_cohort(snapshot, minimum, maximum, provider, configuration,
                                                  request.args.get('hide_metadata_sidecars',False))
        return duplicate_groups({'tracks': [track for track, _ in selected]}, 'stale_path'), sidecars

    @app.get('/api/collection/statistics')
    @cached_collection(owner,vary=statistics_signature)
    def collection_statistics():
        key, snapshot = source()
        minimum, maximum = length_bounds(request.args)
        return jsonify(source=key, **statistics(
            snapshot, minimum, maximum, source_report(owner, snapshot),
            request.args.get('hide_unknown',False), request.args.get('provider','all'),
            cloud_context(), request.args.get('hide_metadata_sidecars',False), owner=owner, source=key))

    def filtered_duplicate_groups(snapshot, basis, catalog, roots, read_path):
        hidden = request.args.get('hide_metadata_sidecars', False)
        if basis in PATH_REVIEW_BASES:
            tracks, sidecars = metadata_sidecars.select(snapshot['tracks'], hidden)
            groups = duplicate_groups({'tracks': tracks}, basis, catalog, roots, read_path=read_path)
            return groups, groups, sidecars
        original = duplicate_groups(snapshot, basis, catalog)
        groups, sidecars = sidecar_groups(original, hidden)
        return original, groups, sidecars

    @app.post('/api/collection/duplicate-roots')
    def save_duplicate_roots():
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            raise ValueError('Supply a JSON object')
        key = body.get('source')
        if not isinstance(key, str) or not re.fullmatch(r'(?:capture|snapshot):[a-f0-9]{32}', key):
            raise ValueError('Choose a saved collection snapshot')
        roots = validate_review_roots(body.get('roots'))
        with owner.lock:
            shared(owner, key)
            saved = Store(owner.DATA / 'workbench-sidecar.sqlite3')
            saved.set_setting('duplicate_roots:' + key, roots)
        response = jsonify(saved=True, roots=roots)
        response.headers['Cache-Control'] = 'no-store'
        return response

    @app.get('/api/collection/duplicate-facets')
    @cached_collection(owner, vary=duplicate_facets_signature)
    def collection_duplicate_facets():
        key, snapshot = source()
        roots = duplicate_root_options()
        catalog = catalog_lookup(snapshot)
        counts = {}
        presets = {}
        # Every basis groups the whole library once. The groups are counted and dropped, and the cycle
        # collector would walk them and the kept library many times over while they are built.
        with shared_library.collector_paused():
            tracks, sidecars = metadata_sidecars.select(snapshot['tracks'], request.args.get('hide_metadata_sidecars', False))
            for basis in DUPLICATE_BASES:
                if basis == 'path':
                    counts[basis], presets['missing_artist'] = duplicate_path_facets(snapshot['tracks'], sidecars['enabled'], reviews(key, snapshot))
                elif basis == 'usb_export':
                    counts[basis] = sum(1 for _ in usb_candidates(tracks))
                    presets[basis] = advisory_preset_counts(counts[basis] + sum(1 for _ in usb_record_links(tracks)))
                else:
                    cohort = tracks_by_length(tracks, 0, math.inf) if basis == 'stale_path' else tracks
                    counts[basis] = sum(1 for _ in duplicate_entries(cohort, basis, catalog, roots, None))
                    if basis in ('relative_path', 'stale_path'):
                        # Relative groups already require two distinct roots, and stale groups
                        # require at least two different saved sizes at one current path.
                        presets[basis] = advisory_preset_counts(counts[basis])
        return jsonify(source=key, basis_counts=counts, preset_counts=presets)

    @app.get('/api/collection/analysis-inventory')
    @cached_collection(owner)
    def collection_analysis_inventory():
        key, snapshot = source()
        inventory = snapshot.get('analysis_folder_bytes')
        references = snapshot.get('asset_references')
        if (snapshot.get('capabilities', {}).get('analysis_references') is not True
                or not isinstance(inventory, dict) or not isinstance(references, list)):
            return jsonify(source=key, count=None, rows=[], offset=0, limit=REFERENCE_PAGE_SIZE)
        linked = {analysis_folder_key(path) for path in references}
        linked.update(analysis_folder_key(track.get('analysis_path')) for track in snapshot['tracks'])
        unlinked = [{'folder': folder, 'bytes': byte_count(inventory[folder])}
                    for folder in sorted(inventory.keys() - linked)]
        result = page(unlinked, REFERENCE_PAGE_SIZE)
        return jsonify(source=key, count=result['total'], rows=result['rows'],
                       offset=result['offset'], limit=REFERENCE_PAGE_SIZE)

    @cached_collection(owner,vary=duplicate_signature)
    def duplicate_list_data():
        from track_flags import flags,checked_flag,FLAGS
        flag = checked_flag(request.args.get('flag', ''))
        criterion = request.args.get('criterion', '')
        review_filter = request.args.get('review_status', '')
        confidence = request.args.get('confidence', '')
        if confidence and confidence not in CONFIDENCE_TIERS:
            raise ValueError('Choose a supported confidence tier')
        minimum = duplicate_record_limit(request.args.get('min_records', ''))
        exact = duplicate_record_limit(request.args.get('exact_records', ''))
        root_filter = request.args.get('min_roots', '')
        if root_filter not in ('', '2', '3'):
            raise ValueError('Choose a supported minimum of distinct recorded roots')
        minimum_roots = int(root_filter) if root_filter else None
        if minimum is not None and exact is not None:
            raise ValueError('Choose a minimum or an exact record count')
        size_mode = request.args.get('size_delta_mode', '')
        size_limit = duplicate_size_limit(size_mode, request.args.get('size_delta_limit', ''))
        if criterion and criterion not in EVIDENCE_KEYS:
            raise ValueError('Choose a supported duplicate evidence criterion')
        if review_filter and review_filter not in DUPLICATE_REVIEW_STATES:
            raise ValueError('Choose a supported review status')
        key, snapshot = source()
        basis = request.args.get('basis', 'path')
        query = request.args.get('q', '')
        catalog = catalog_lookup(snapshot) if query or basis == 'catalog_id' else {}
        provider=cloud_analysis.checked_provider(request.args.get('provider','all'));configuration=cloud_context()
        custom_roots = duplicate_root_options()
        read_path = lru_cache(maxsize=50_000)(review_path_reader(custom_roots))
        if basis == 'stale_path':
            groups,sidecars = stale_path_groups(snapshot,provider,configuration)
            original_groups = groups
        else:
            original_groups, groups, sidecars = filtered_duplicate_groups(snapshot, basis, catalog, custom_roots, read_path)
        def provider_match(track):return cloud_analysis.matches(cloud_analysis.classify(track,configuration),provider)
        matches = track_search(query, catalog, (
            'id', 'title', 'artist', 'album', 'isrc', 'current_path', 'original_path', 'analysis_path'), compare_isrc=True)
        saved = {} if basis in READ_ONLY_BASES else reviews(key,snapshot)
        sorting = request.args.get('sort', 'count')
        direction = request.args.get('direction', 'desc')
        need_root_count = minimum_roots is not None or sorting == 'root_count'
        need_confidence = bool(confidence) or sorting == 'confidence_tier'

        def count_roots(tracks):
            return len({path.root for path in review_paths(tracks, read_path)})

        rows = []
        for group in groups:
            review = saved.get(group['id'], 'unreviewed')
            tracks = group['tracks']
            if review_filter and review != review_filter or criterion and not group['evidence'][criterion]:
                continue
            if (not matches_duplicate_size(group, size_mode, size_limit)
                    or not any(matches(t) for t in tracks)
                    or (basis != 'stale_path' and not any(provider_match(t) for t in tracks))):
                continue
            root_count = count_roots(tracks) if need_root_count else None
            if minimum_roots is not None and root_count < minimum_roots:
                continue
            tier = confidence_tier(tracks, group) if need_confidence else None
            if confidence and tier != confidence:
                continue
            rows.append({'id': group['id'], 'basis': group['basis'], 'count': group['count'],
                         'root_count': root_count, 'entry_kind': group['entry_kind'], 'path_rules': group['path_rules'],
                         'confidence_tier': tier,
                         'duration_spread': group['duration_spread'], 'evidence': group['evidence'],
                         'title': tracks[0].get('title'), 'artist': tracks[0].get('artist'),
                         'catalog_evidence': group['catalog_evidence'], 'review': review,
                         'flags': sorted({f for t in tracks for f in flags(t)}),
                         **{key: group[key] for key in RECORDED_SIZE_FIELDS}})
        record_counts = duplicate_record_counts(r for r in rows if not flag or flag in r['flags'])
        if minimum is not None:
            rows = [r for r in rows if r['count'] >= minimum]
        elif exact is not None:
            rows = [r for r in rows if r['count'] == exact]
        flag_counts={key:sum(key in r['flags'] for r in rows) for key in FLAGS}
        if flag:rows=[r for r in rows if flag in r['flags']]
        rows = sort_collection_rows(rows, 'duplicates', sorting, direction)
        result_page = page(rows)
        page_ids = {row['id'] for row in result_page['rows']}
        groups_by_id = {group['id']: group for group in groups if group['id'] in page_ids}
        for row in result_page['rows']:
            group = groups_by_id[row['id']]
            if not need_root_count:
                row['root_count'] = count_roots(group['tracks'])
            if not need_confidence:
                row['confidence_tier'] = confidence_tier(group['tracks'], group)
            if row['entry_kind'] == 'group':
                row['analysis_evidence'] = analysis_evidence(analysis_inputs(group['tracks']))
                if duplicate_hash.SOURCE.fullmatch(key):
                    row['_hash_key'] = duplicate_hash.proof_key(group['id'], group['tracks'], configuration['mappings'])
        group_rows = [row for row in rows if row['entry_kind'] == 'group']
        source_groups = [group for group in original_groups if group['entry_kind'] == 'group']
        return jsonify(source=key, **result_page, sidecars=sidecars,sort=sorting, direction=direction, flag=flag,flag_counts=flag_counts,
                       criterion=criterion, review_status=review_filter, confidence=confidence,
                       record_counts=record_counts, custom_roots=custom_roots,
                       read_only=basis in READ_ONLY_BASES, reference_count=len(rows)-len(group_rows),
                       groups=len(group_rows), tracks=sum(r['count'] for r in group_rows),source_groups=len(source_groups),
                       source_tracks=sum(g['count'] for g in source_groups),provider=provider,cloud_note=cloud_analysis.NOTE,
                       note='Candidates only. Paths and matching tags do not prove identical audio; versions, durations and cues need review. No merge or source write is performed.')

    def add_byte_evidence(key, rows):
        keys = [row.pop('_hash_key', None) for row in rows]
        if any(keys):
            saved = Store(owner.DATA / 'workbench-sidecar.sqlite3')
            results = duplicate_hash.saved_hash_results(saved, key, (value for value in keys if value))
            for row, value in zip(rows, keys):
                if value is not None:
                    row['content_hash'] = results.get(value)

    def with_cache_header(result, cached):
        response = jsonify(result)
        if 'X-Workbench-Cache' in cached.headers:
            response.headers['X-Workbench-Cache'] = cached.headers['X-Workbench-Cache']
        return response

    @app.get('/api/collection/duplicates')
    def collection_duplicates():
        cached = duplicate_list_data()
        result = cached.get_json()
        add_byte_evidence(result['source'], result['rows'])
        return with_cache_header(result, cached)

    def duplicate_group_context(identity):
        key, snapshot = source()
        basis = request.args.get('basis', 'path')
        custom_roots = duplicate_root_options()
        read_path = lru_cache(maxsize=50_000)(review_path_reader(custom_roots))
        if basis == 'stale_path':
            groups,sidecars = stale_path_groups(snapshot,request.args.get('provider','all'),cloud_context())
        else:
            catalog_ids = catalog_lookup(snapshot) if basis == 'catalog_id' else None
            _, groups, sidecars = filtered_duplicate_groups(snapshot, basis, catalog_ids, custom_roots, read_path)
        group = next((g for g in groups if g['id'] == identity), None)
        if group is None:
            raise ValueError('This candidate group is no longer available')
        return key, snapshot, basis, sidecars, read_path, group

    @cached_collection(owner, vary=duplicate_detail_signature)
    def duplicate_detail_data(identity):
        key, snapshot, basis, sidecars, read_path, group = duplicate_group_context(identity)
        from track_flags import flags
        result = page(group['tracks'])
        catalog = catalog_lookup(snapshot, [t['id'] for t in result['rows']])
        smallest = group['recorded_size_min']
        detail_rows = []
        for track in result['rows']:
            size = collection_storage.captured_size(track)
            detail_rows.append({**track, 'flags': flags(track), 'catalog_ids': catalog.get(track['id'], {}),
                                'path_rules': group['member_path_rules'].get(track['id'], []),
                                'recorded_size': size,
                                'recorded_size_delta_from_min': size - smallest if size is not None else None})
        result['rows'] = detail_rows
        paths = list(review_paths(group['tracks'], read_path))
        roots = root_labels(paths)
        inputs, lookup_keys, analysis, hash_key = {}, {}, None, None
        if group['entry_kind'] == 'group':
            inputs = keeper_inputs(snapshot, group['tracks'])
            analysis = analysis_inputs(group['tracks'], snapshot)
            mappings, providers = keeper_file_context()
            lookup_keys = {track['id']: fingerprint(track, mappings, providers) for track in group['tracks']}
            if duplicate_hash.SOURCE.fullmatch(key):
                hash_key = duplicate_hash.proof_key(group['id'], group['tracks'], mappings)
        return jsonify(source=key, sidecars=sidecars, id=identity, count=group['count'],
                       **{key: group[key] for key in RECORDED_SIZE_FIELDS},
                       _keeper_inputs=inputs, _keeper_file_keys=lookup_keys, _analysis_inputs=analysis, _hash_key=hash_key,
                       confidence_tier=confidence_tier(group['tracks'], group), evidence=group['evidence'],
                       catalog_evidence=group['catalog_evidence'], read_only=basis in READ_ONLY_BASES,
                       entry_kind=group['entry_kind'], path_rules=group['path_rules'], roots=roots, root_count=len(roots),
                       stripped_roots=root_labels(paths, stripped=True) if basis == 'relative_path' else [],
                       review='unreviewed' if basis in READ_ONLY_BASES else reviews(key,snapshot).get(identity, 'unreviewed'), **result)

    @app.get('/api/collection/duplicates/<identity>')
    def collection_duplicate(identity):
        # The cached data contains only captured inputs and file evidence digests.
        # Re-evaluate cached availability on every response so expiry is respected.
        cached = duplicate_detail_data(identity)
        result = cached.get_json()
        inputs = result.pop('_keeper_inputs')
        keys = result.pop('_keeper_file_keys')
        analysis = result.pop('_analysis_inputs')
        if inputs:
            saved = Store(owner.DATA / 'workbench-sidecar.sqlite3')
            advice = keeper_advice_from_inputs(inputs, cached_statuses_for_keys(saved, keys))
            records = advice.pop('records')
            result['keeper'] = advice
            result['analysis_evidence'] = analysis_evidence(analysis, advice['suggested_track_id'])
            for row in result['rows']:
                row['keeper_inputs'] = records[row['id']]
        add_byte_evidence(result['source'], [result])
        if 'content_hash' in result and local_request():
            result['content_hash_options'] = {'budget_mib': duplicate_hash.HASH_BUDGET_MIB,
                                              'default_budget_mib': duplicate_hash.DEFAULT_HASH_BUDGET_MIB}
        return with_cache_header(result, cached)

    @app.post('/api/collection/duplicates/<identity>/verify-bytes')
    def verify_duplicate_bytes(identity):
        if not local_request():
            return jsonify(error='Audio byte comparison is available only on the computer running Library Workbench.'), 403
        source_key = request.args.get('source', '')
        if not duplicate_hash.SOURCE.fullmatch(source_key):
            raise ValueError('Choose a saved collection snapshot.')
        body = request.get_json(silent=True)
        if not isinstance(body, dict) or set(body) != {'budget_mib'}:
            raise ValueError('Choose a supported audio read budget.')
        budget = duplicate_hash.hash_budget(body['budget_mib'])
        initial_stamp = collection_signature(owner, source_key)
        if initial_stamp is None:
            raise ValueError('Choose a saved collection snapshot.')
        key, snapshot, _, _, _, group = duplicate_group_context(identity)
        if group['entry_kind'] != 'group':
            raise ValueError('Choose a duplicate group with at least two records.')
        tracks = group['tracks']
        mappings, roots = keeper_file_context()
        proof = duplicate_hash.proof_key(group['id'], tracks, mappings)

        def work(progress):
            result = duplicate_hash.verify_audio_bytes(tracks, mappings, roots, budget, progress)
            progress(99, 'Saving the comparison with this snapshot')
            with owner.lock:
                saved = Store(owner.DATA / 'workbench-sidecar.sqlite3')
                current = cloud_analysis.context(owner, key, snapshot=snapshot, saved=saved)
                if collection_signature(owner, key) != initial_stamp or current['mappings'] != mappings:
                    raise ValueError('The collection or audio mapping changed. Start the comparison again.')
                duplicate_hash.save_hash_result(saved, key, proof, result)
            return result

        if not hash_slot.acquire(blocking=False):
            raise Conflict('An audio byte comparison is already running.')
        try:
            job = owner.launch(work, 'Checking local audio files for comparison', local_only=True, read_only=True,
                               on_finished=lambda _: hash_slot.release())
        except Exception:
            hash_slot.release()
            raise
        return jsonify(job=job)

    @app.post('/api/collection/duplicates/<identity>/review')
    def review_duplicate(identity):
        b = request.get_json(silent=True)
        if not isinstance(b, dict):
            raise ValueError('Supply a JSON object')
        key = b.get('source', '')
        status = b.get('status')
        if status not in DUPLICATE_REVIEW_STATES:
            raise ValueError('Choose a supported review status')
        basis = b.get('basis', 'path')
        if basis == 'stale_path':
            raise ValueError('Recorded path size conflicts are read-only.')
        if basis in PATH_REVIEW_BASES:
            raise ValueError('Recorded path evidence is read-only.')
        snapshot = shared(owner, key)
        catalog = catalog_lookup(snapshot) if basis == 'catalog_id' else None
        if not any(g['id'] == identity for g in duplicate_groups(snapshot, basis, catalog)):
            raise ValueError('This candidate group is no longer available')
        with owner.lock:
            store = Store(owner.DATA / 'workbench-sidecar.sqlite3')
            name = duplicate_review_keys(key,snapshot.get('scope_key',''))[-1]
            saved = store.setting(name,{})
            saved[identity] = status
            store.set_setting(name,saved)
        return jsonify(saved=True, source_writes=False)

    def reference_signature():
        return ['reference-groups-v3', catalog_signature()]

    def reference_list(key, snapshot, arguments):
        """Classify, sort and group every matching reference for a request's arguments, whatever its page."""
        from reference_views import group_references, reference_rows

        mode = arguments['mode']
        grouping = arguments['group_by']
        raw_query = arguments['q'].strip()
        prefix, _, value = raw_query.partition(':')
        shortcut = key_notation.parse(value) if prefix.casefold() == 'key' else None
        selected_key = shortcut or arguments['key']
        if selected_key:
            selected_key = key_notation.selected_group(selected_key)
        search_query = '' if shortcut else raw_query
        catalog = catalog_lookup(snapshot) if search_query else {}
        search = track_search(search_query, catalog,
                              ('id', 'title', 'artist', 'current_path', 'original_path', 'analysis_path', 'xml_location'))

        sorting = arguments['sort']
        direction = arguments['direction']
        # A row is built for every matching track and all of them stay, so the cycle collector waits.
        with shared_library.collector_paused():
            rows, counts, sidecars, cloud, key_counts = reference_rows(
                snapshot, search, mode, grouping, arguments['provider'],
                cloud_context(), arguments['hide_metadata_sidecars'], selected_key
            )
            rows = group_references(sort_collection_rows(rows, 'references', sorting, direction), grouping)
        return {'rows': rows,
                'summary': dict(source=key, sidecars=sidecars, sort=sorting,
                                direction=direction, mode=mode, group_by=grouping, counts=counts, tracks=len(rows),
                                key=selected_key, key_counts=key_counts, key_query=bool(shortcut),
                                source_tracks=len(snapshot['tracks']), cloud=cloud,
                                changed=sum('changed' in row['flags'] for row in rows),
                                missing_path=sum('missing_path' in row['flags'] for row in rows))}

    @app.get('/api/collection/references')
    @cached_collection(owner, vary=reference_signature)
    def collection_references():
        def mark():
            evidence = source_stamp(owner, request.args.get('source', ''))
            return None if evidence is None else encoded([evidence, reference_signature()])
        # Read the mark before the library: a list is kept only if the mark is the same after it is built.
        kept = mark()
        key, snapshot = source()
        # A list is built from these values and kept under them, so it can only answer a request that reads the same.
        arguments = {name: request.args.get(name, default) for name, default in REFERENCE_ARGUMENTS}
        if kept is None:
            # The loaded workspace and unidentified evidence have no mark to hold a list against.
            listed = reference_list(key, snapshot, arguments)
        else:
            listed = reference_lists.fetch((str(owner.DATA), key, encoded(arguments)), kept,
                                           lambda: reference_list(key, snapshot, arguments), mark)
        result = page(listed['rows'], REFERENCE_PAGE_SIZE)
        # Confirmed catalogue IDs are read for the page alone; a change to them is part of the mark.
        catalog = catalog_lookup(snapshot, [row['id'] for row in result['rows']])
        result['rows'] = [{**row, 'catalog_ids': catalog.get(row['id'], {})} for row in result['rows']]
        return jsonify(**result, **listed['summary'], page_size=REFERENCE_PAGE_SIZE,
                       note='Recorded current, original and analysis paths. An empty path is not proof of a missing audio file. Playback checks availability on this computer only.')

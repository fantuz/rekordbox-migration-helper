"""Collection storage totals from saved sizes and explicit File health scans."""
from collections import defaultdict

from audio_paths import signature as mapping_signature
from cloud_file_status import PATH_FIELDS
from reference_views import recorded_path
from result_cache import signature as source_signature
from stems_eligibility import provider as track_provider
from storage_sizes import byte_count
from workbench_store import Store, encoded


OBSERVED_LOCATIONS = ('current', 'alternate', 'mapped', 'placeholder')
LOCAL_STATES = ('playable', 'missing', 'inaccessible', 'unverified', 'cloud_only')
STREAMING = {'apple_music', 'spotify', 'other_streaming'}
FORMATS = {'AAC', 'AIFC', 'AIFF', 'ALAC', 'FLAC', 'M4A', 'MP3', 'MP4', 'OGG', 'OPUS', 'WAV', 'WMA'}
FORMAT_ALIASES = {'AIF': 'AIFF', 'WAVE': 'WAV', 'APPLE LOSSLESS': 'ALAC'}


def captured_size(track):
    # A saved zero cannot establish an expected recording size.
    return byte_count(track.get('size', track.get('size_bytes')), minimum=1)


class CurrentPathSizeConflicts:
    """Collect canonical current paths with at least two distinct saved sizes."""

    def __init__(self):
        self.first_size = {}
        self.paths = set()

    def observe(self, path, size):
        if path is not None and size is not None and self.first_size.setdefault(path, size) != size:
            self.paths.add(path)


def current_path_conflicts(tracks):
    result = CurrentPathSizeConflicts()
    for track in tracks:
        result.observe(recorded_path(track.get('current_path')), captured_size(track))
    return result.paths


def measure(values):
    known = [size for size in values if size is not None]
    return {'bytes': sum(known) if known or not values else None,
            'known': len(known), 'total': len(values)}


def recorded_storage(selected):
    recorded, cloud, streaming = [], [], []
    paths = defaultdict(set)
    current_conflicts = CurrentPathSizeConflicts()
    formats = defaultdict(list)
    for track, evidence in selected:
        size = captured_size(track)
        recorded.append(size)
        value = next((track[field] for field in PATH_FIELDS if track.get(field)), None)
        path = recorded_path(value)
        extension = path.suffix[1:] if path is not None else ''
        format_name = str(extension or track.get('format') or '').strip().upper()
        format_name = FORMAT_ALIASES.get(format_name, format_name)
        if format_name and format_name not in FORMATS:
            format_name = 'other'
        formats[format_name or 'unknown'].append(size)
        if path is not None:
            sizes = paths[path]
            if size is not None:
                sizes.add(size)
                if track.get('current_path'):
                    current_conflicts.observe(path, size)
        if evidence['providers']:
            cloud.append(size)
        source_details = track.get('source_evidence')
        if not isinstance(source_details, dict) and (source_details is not None or track.get('service_id') is not None):
            track = {**track, 'source_evidence': {'service_id': track.get('service_id')}}
        if track_provider(track, {})[0] in STREAMING:
            streaming.append(size)
    unique = measure([next(iter(sizes)) if len(sizes) == 1 else None for sizes in paths.values()])
    unique['conflicts'] = sum(len(sizes) > 1 for sizes in paths.values())
    by_format = [{'format': name, **measure(sizes)} for name, sizes in formats.items()]
    by_format.sort(key=lambda row: (row['format'] not in FORMATS, -(row['bytes'] or 0),
                                    -row['total'], row['format']))
    return {'recorded': measure(recorded), 'unique_paths': unique,
            'current_path_conflicts': len(current_conflicts.paths),
            'cloud': measure(cloud), 'streaming': measure(streaming), 'formats': by_format}


def capture_revision(owner, source):
    return encoded(source_signature(owner, source))


def scan_row(db, source):
    return db.execute(
        'SELECT state, checked_at, mapping_revision, source_revision, evidence_revision '
        'FROM file_health_scans WHERE source=?', (source,)).fetchone()


def observation_signature(owner, source):
    saved = Store(owner.DATA / 'workbench-sidecar.sqlite3')
    with saved.connection() as db:
        row = scan_row(db, source)
        return tuple(row) if row is not None else None


def observed_storage(owner, source, tracks, mappings):
    unavailable = {'state': 'workspace' if source == 'workspace' else 'not_started'}
    if not owner or not source or source == 'workspace':
        return unavailable
    saved = Store(owner.DATA / 'workbench-sidecar.sqlite3')
    recorded = {str(track['id']): captured_size(track) for track in tracks}
    revision = capture_revision(owner, source)
    with saved.connection() as db:
        # Read one committed scan revision and its observations, even while a
        # new batch is being written by the explicit File health worker.
        db.execute('BEGIN')
        scan = scan_row(db, source)
        if scan is None:
            return unavailable
        if scan['source_revision'] is None or scan['mapping_revision'] is None:
            return {'state': 'legacy'}
        if scan['mapping_revision'] != mapping_signature(mappings):
            return {'state': 'mapping_changed'}
        if scan['source_revision'] != revision:
            return {'state': 'legacy'}

        results = {kind: {'bytes': None, 'recorded_bytes': None, 'entries': 0,
                          'paired': 0, 'paired_bytes': None, 'mismatches': 0}
                   for kind in OBSERVED_LOCATIONS}
        states = dict.fromkeys(LOCAL_STATES, 0)
        for row in db.execute(
            'SELECT track_id, logical_size, observed_location, cloud_state, status '
            'FROM file_health_records WHERE source=?', (source,)
        ):
            if row['track_id'] not in recorded:
                continue
            placeholder = row['cloud_state'] == 'online_only'
            state = 'cloud_only' if placeholder else row['status']
            states[state if state in states else 'unverified'] += 1
            actual = byte_count(row['logical_size'])
            kind = 'placeholder' if placeholder else row['observed_location']
            if actual is None or kind not in results:
                continue
            result = results[kind]
            result['entries'] += 1
            result['bytes'] = (result['bytes'] or 0) + actual
            expected = recorded[row['track_id']]
            if expected is not None:
                result['paired'] += 1
                result['recorded_bytes'] = (result['recorded_bytes'] or 0) + expected
                result['paired_bytes'] = (result['paired_bytes'] or 0) + actual
                result['mismatches'] += actual != expected
    checked = sum(states.values())
    states['unchecked'] = len(tracks) - checked
    return {'state': scan['state'], 'checked_at': scan['checked_at'], 'statuses': states,
            'checked': checked, 'total': len(tracks), 'locations': results}

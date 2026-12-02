"""Scoped, read-only evidence for the Library integrity check checklist."""
from collections import Counter
import json
from math import inf

from audio_paths import mappings_for, signature as mapping_signature
from collection_storage import capture_revision, scan_row
from collection_views import DUPLICATE_BASES, duplicate_entries, tracks_by_length
from duplicate_analysis import analysis_folder_key
from duplicate_usb import usb_candidates
from reference_views import recorded_path, reference_flags
from track_flags import INTEGRITY_GAP_FLAGS, integrity_metadata_gaps, missing_tag


METADATA = (*INTEGRITY_GAP_FLAGS, 'missing_artist')


def captured_counts(snapshot, catalog, roots, report):
    tracks = snapshot['tracks']
    references = Counter()
    gaps = Counter()
    no_shared_paths = Counter()
    for track in tracks:
        references.update(reference_flags(track, recorded_path(track.get('current_path')), no_shared_paths, False))
        gaps.update(integrity_metadata_gaps(track))
        gaps['missing_artist'] += missing_tag(track, 'artist')
    duplicates = {}
    for basis in DUPLICATE_BASES:
        if basis == 'usb_export':
            duplicates[basis] = sum(1 for _ in usb_candidates(tracks))
        else:
            cohort = tracks_by_length(tracks, 0, inf) if basis == 'stale_path' else tracks
            duplicates[basis] = sum(1 for _ in duplicate_entries(cohort, basis, catalog, roots, None))

    measured = snapshot.get('analysis_folder_bytes')
    asset_paths = snapshot.get('asset_references')
    if (isinstance(measured, dict) and isinstance(asset_paths, list)
            and snapshot.get('capabilities', {}).get('analysis_references') is True):
        linked = {analysis_folder_key(path) for path in asset_paths}
        linked.update(analysis_folder_key(track.get('analysis_path')) for track in tracks)
        unlinked = len(measured.keys() - linked)
    else:
        unlinked = ((report.get('database') or {}).get('health') or {}).get('unlinked_analysis_folders')
    return {
        'references': {key: references[key] for key in ('missing_path', 'cross_platform')},
        'duplicates': duplicates,
        'unlinked_analysis_folders': unlinked,
        'metadata': {key: gaps[key] for key in METADATA},
    }


def file_evidence(owner, saved, source, scope, total):
    result = {'unchecked': total, 'unverified': 0, 'missing': 0, 'inaccessible': 0, 'checked_at': None}
    if source == 'workspace':
        return result
    revision = capture_revision(owner, source)
    mappings = mapping_signature(mappings_for(saved, {'scope_key': scope}))
    with saved.connection() as db:
        db.execute('BEGIN')
        scan = scan_row(db, source)
        if scan is None or scan['source_revision'] != revision or scan['mapping_revision'] != mappings:
            return result
        counts = dict(db.execute(
            'SELECT status,count(*) FROM file_health_records WHERE source=? GROUP BY status', (source,)))
    result.update({key: counts.get(key, 0) for key in ('unverified', 'missing', 'inaccessible')})
    result.update(unchecked=max(0, total - sum(counts.values())), checked_at=scan['checked_at'])
    return result


def latest_report(saved, snapshot_id, kind):
    if not snapshot_id:
        return None
    with saved.connection() as db:
        row = db.execute(
            "SELECT id,created,summary FROM reports WHERE kind=? AND EXISTS "
            "(SELECT 1 FROM json_each(reports.sources) WHERE value=?) ORDER BY created DESC,id DESC LIMIT 1",
            (kind, snapshot_id)).fetchone()
    return {**dict(row), 'summary': json.loads(row['summary'])} if row else None


def backup_confirmation(plans, source):
    # A legacy workspace plan has no immutable source ID.
    if source == 'workspace':
        return None
    checks = (plan.get('steps', {}).get('backup', {}) for plan in plans if plan.get('source') == source)
    return max((step['updated'] for step in checks
                if step.get('status') == 'confirmed' and step.get('updated')), default=None)

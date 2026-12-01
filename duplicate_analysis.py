"""Describe saved Rekordbox analysis-folder evidence without inspecting files."""
from collections import Counter, defaultdict

from analyzer import analysis_folder
from export_references import decoded_path
from storage_sizes import byte_count


def analysis_folder_key(value):
    """Read a native USBANLZ member as a logical folder key on any host."""
    if not isinstance(value, str) or not value:
        return None
    if value.casefold().startswith('file:'):
        try:
            value = decoded_path(value)
        except ValueError:
            return None
    value = value.replace('\\', '/')
    if value.endswith('/') or '://' in value or any(ord(char) < 32 for char in value):
        return None
    parts = [part for part in value.split('/') if part not in ('', '.')]
    if '..' in parts:
        return None
    for index, part in enumerate(parts[:-2]):
        if part.casefold() == 'usbanlz':
            return analysis_folder('/'.join(parts[index:]))
    return None


def analysis_inputs(tracks, snapshot=None):
    """Prepare JSON-safe recorded evidence and any eligible measured folders."""
    folders = {}
    for track in tracks:
        key = analysis_folder_key(track.get('analysis_path'))
        if key is not None:
            folders[str(track['id'])] = key
    group_owners = Counter(folders.values())
    distinct = None
    if len(group_owners) < len(folders):
        distinct = False
    elif len(tracks) > 1 and len(folders) == len(tracks):
        distinct = True

    sizes = {}
    measured = (snapshot or {}).get('analysis_folder_bytes')
    if isinstance(measured, dict):
        sizes = {key: size for key in group_owners if (size := byte_count(measured.get(key))) is not None}

    eligible_sizes = {}
    if sizes and snapshot.get('capabilities', {}).get('analysis_references') is True:
        # The full snapshot, including tracks outside the filtered group,
        # supplies the active ownership cohort. Reference-only folders do
        # not enter this index. A native capture can mark unresolved or
        # additional contentFile owners separately.
        blocked = set(snapshot.get('analysis_shared_or_unknown_folders') or ())
        candidates = {key for key in sizes if group_owners[key] == 1 and key not in blocked}
        owners = defaultdict(set)
        if candidates:
            for track in snapshot.get('tracks', ()):
                key = analysis_folder_key(track.get('analysis_path'))
                if key in candidates:
                    owners[key].add(str(track['id']))
            eligible_sizes = {identity: sizes[key] for identity, key in folders.items()
                              if owners[key] == {identity}}

    return {
        'summary': {'distinct_per_record': distinct, 'records_with_folder': len(folders),
                    'folder_count': len(group_owners), 'folders_with_size': len(sizes)},
        'folders_by_track': folders,
        'eligible_sizes': eligible_sizes,
    }


def analysis_evidence(inputs, keeper_id=None):
    """Return an advisory logical-byte subtotal around a known group keeper."""
    keeper = str(keeper_id) if keeper_id is not None else None
    folders = inputs['folders_by_track']
    estimate = None
    if keeper in folders and len(folders) > 1:
        sizes = [size for identity, size in inputs['eligible_sizes'].items() if identity != keeper]
        if sizes:
            estimate = byte_count(sum(sizes))
    return {**inputs['summary'], 'estimated_bytes': estimate}

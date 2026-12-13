"""Whether a removed cloud entry's file is still in Dropbox, from metadata only (design 2026-12-13)."""

from workbench_store import Store

NOT_CHECKED, PRESENT, GONE = 'not_checked', 'present', 'gone'


def dropbox_state(owner, removed, *, connection=None, progress=None):
    """``{entry id: 'present'|'gone'|'not_checked'}`` for removed entries.

    Uses the attached Dropbox folder and a targeted metadata listing; no file content is
    read. Without an attachment, a connection or a conclusive listing, entries stay
    ``not_checked``.
    """
    import dropbox_files

    state = {str(entry['id']): NOT_CHECKED for entry in removed}
    cloud = [entry for entry in removed if entry.get('service') == 'dropbox' and entry.get('folder_path')]
    if not cloud:
        return state
    saved = Store(owner.DATA / 'workbench-sidecar.sqlite3')
    mapping = saved.setting('dropbox_mapping', None)
    if not isinstance(mapping, dict) or not isinstance(mapping.get('remote_root'), str):
        return state
    if connection is None:
        import dropbox_connector

        connection = dropbox_connector.connection(owner)
    if not connection.status().get('connected'):
        return state
    audio = saved.setting('audio_paths:' + str(mapping.get('scope_key') or ''), [])
    tracks = [
        {
            'id': str(entry['id']),
            'title': entry.get('title'),
            'current_path': entry['folder_path'],
            'original_path': entry.get('org_path'),
            'size': entry.get('size'),
        }
        for entry in cloud
    ]
    report = progress or (lambda *_: None)
    from dropbox_http import DropboxError

    try:
        targets = dropbox_files.map_targets(tracks, mapping, audio if isinstance(audio, list) else [], report)
        wanted = {track['id']: row['remote_path'] for track, row in zip(tracks, targets) if row}
        if not wanted:
            return state
        entries, complete = dropbox_files.inventory(connection, mapping, report, targets=set(wanted.values()))
    except (ValueError, OSError, DropboxError):
        # A mapping that no longer fits, or a listing Dropbox refused, leaves every entry unchecked.
        return state
    for identity, path in wanted.items():
        if dropbox_files.path_key(path) in entries:
            state[identity] = PRESENT
        elif complete:
            state[identity] = GONE
    return state

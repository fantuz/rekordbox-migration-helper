"""Dropbox path mapping and bounded metadata inventory; never read audio content."""
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat
import unicodedata
from urllib.parse import urlsplit

from cloud_candidates import CONTENT_FOLDER, recorded_content_prefix, recommend_recorded_root as captured_prefix
from cloud_file_status import PATH_FIELDS, lexical_path
from cloud_locations import provider_roots
from dropbox_http import DropboxError
from media import cloud_placeholder
from track_playback import AUDIO_EXTENSIONS

MAX_ENTRIES=250000
MAX_PAGES=150
MAX_TARGET_SCOPES=32
MAX_PREFIX_SAMPLE=6


def detected_roots():
    return [r for r in provider_roots(include_unavailable=True) if r.get('kind')=='dropbox' and r.get('provider_verified')]


def ordinary_chain(path):
    try:
        for item in (path,*path.parents):
            info=item.lstat()
            if item.is_symlink() or item.is_junction() or cloud_placeholder(info) or not stat.S_ISDIR(info.st_mode):
                raise ValueError('Choose an existing local Dropbox folder without links or online-only directories.')
    except OSError as error:
        raise ValueError('Connect the existing local Dropbox folder before checking its mapping.') from error


def remote_path(value):
    message='Enter a Dropbox folder path beginning with /, or leave it blank to use the selected namespace root.'
    if not isinstance(value,str) or not _supported_remote_path(value):
        raise ValueError(message)
    if value=='/':return ''
    if value.endswith('/'):value=value[:-1]
    if value and (not value.startswith('/') or any(p in ('','.','..') for p in value[1:].split('/'))):
        raise ValueError(message)
    return value


def visible_name(value):
    """A path with control characters and surrogates written out, for messages."""
    named={'\r':'\\r','\n':'\\n','\t':'\\t'}
    def shown(c):
        if c in named:return named[c]
        if unicodedata.category(c) in ('Cc','Cs'):return '\\x%02x'%ord(c) if ord(c)<256 else '\\u%04x'%ord(c)
        return c
    return ''.join(shown(c) for c in value[:512])


def _supported_remote_path(value):
    return len(value)<=4096 and '\\' not in value and not any(unicodedata.category(c) in ('Cc','Cs') for c in value)


def path_key(value):return unicodedata.normalize('NFC',value).lower()


def mapping_record(connection,local_root,remote_root,namespace=None,*,owner=None,sync_mode=None,recorded_root=None):
    if owner is not None and sync_mode in ('selected','all'):
        from cloud_attachments import local_mapping
        result=local_mapping(owner,local_root,'dropbox',sync_mode,recorded_root)
        state=connection.status();account=state.get('account') or {}
        if not state.get('connected'):raise ValueError('Connect Dropbox before mapping a folder.')
        namespace=namespace or account.get('root_namespace_id')
        if not isinstance(namespace,str) or not re.fullmatch(r'\d{1,40}',namespace):
            raise ValueError('Choose a valid Dropbox namespace.')
        remote_root=remote_path(remote_root);root={'.tag':'namespace_id','namespace_id':namespace}
        if remote_root:
            remote=connection.rpc('files/get_metadata',{'path':remote_root},path_root=root)
            if remote.get('.tag')!='folder':raise ValueError('Choose a Dropbox folder, not a file.')
        else:connection.rpc('files/list_folder',{'path':'','limit':1,'recursive':False},path_root=root)
        return {**result,'remote_root':remote_root,'namespace':namespace,'account_id':account.get('account_id')}
    if not isinstance(local_root,str) or any(ord(c)<32 for c in local_root):raise ValueError('Choose a detected Dropbox folder.')
    managed=[]
    for row in detected_roots():
        root=Path(row['root'])
        try:
            ordinary_chain(root)
            boundary=root.resolve(strict=True)
            managed.append(boundary)
        except (OSError,RuntimeError,ValueError):continue
    if not managed:
        raise ValueError('Choose a folder inside a Dropbox root detected from local provider configuration.')
    # Use the same component-boundary sanitizer as local audio mappings before
    # constructing or inspecting any request-derived Path. Provider roots are
    # selected by the server, never by the browser's mapping request.
    from audio_paths import confined_folder
    canonical=confined_folder(local_root,managed)
    expanded=os.path.normcase(os.path.abspath(os.path.expanduser(local_root)))
    if expanded!=os.path.normcase(str(canonical)):
        raise ValueError('Choose an existing local Dropbox folder without links.')
    ordinary_chain(canonical)
    managed=[root for root in managed if canonical.is_relative_to(root)]
    # Use the outermost managed root: staging in an ancestor of the selected
    # music subfolder must still not create a partially synced Dropbox file.
    managed_root=min(managed,key=lambda p:len(p.parts))
    managed_info=managed_root.stat()
    state=connection.status();account=state.get('account') or {}
    if not state.get('connected'):raise ValueError('Connect Dropbox before mapping a folder.')
    namespace=namespace or account.get('root_namespace_id')
    if not isinstance(namespace,str) or not re.fullmatch(r'\d{1,40}',namespace):raise ValueError('Choose a valid Dropbox namespace.')
    remote_root=remote_path(remote_root)
    root={'.tag':'namespace_id','namespace_id':namespace}
    if remote_root:
        info=connection.rpc('files/get_metadata',{'path':remote_root},path_root=root)
        if info.get('.tag')!='folder':raise ValueError('Choose a Dropbox folder, not a file.')
    else:connection.rpc('files/list_folder',{'path':'','limit':1,'recursive':False},path_root=root)
    info=canonical.stat()
    return {'local_root':str(canonical),'remote_root':remote_root,'namespace':namespace,
            'account_id':account.get('account_id'),'device':info.st_dev,'inode':info.st_ino,
            'managed_root':str(managed_root),'managed_device':managed_info.st_dev,'managed_inode':managed_info.st_ino}


def validate_mapping(connection,mapping):
    state=connection.status();account=state.get('account') or {}
    if not state.get('connected') or not mapping or account.get('account_id')!=mapping.get('account_id'):
        raise ValueError('Connect the matching Dropbox account and verify its folder mapping.')
    try:
        path=Path(mapping['local_root']);managed=Path(mapping['managed_root'])
        if not path.is_absolute() or not managed.is_absolute() or '..' in path.parts or '..' in managed.parts:
            raise ValueError('The Dropbox folder changed. Verify its mapping again.')
        ordinary_chain(path);ordinary_chain(managed)
        if not path.is_relative_to(managed):raise ValueError('The Dropbox folder changed. Verify its mapping again.')
        info=path.stat();managed_info=managed.stat()
        if ((info.st_dev,info.st_ino)!=(mapping['device'],mapping['inode']) or
                (managed_info.st_dev,managed_info.st_ino)!=(mapping['managed_device'],mapping['managed_inode'])):
            raise ValueError('The Dropbox folder changed. Verify its mapping again.')
        if mapping['remote_root']!=remote_path(mapping['remote_root']):
            raise ValueError('The Dropbox folder changed. Verify its mapping again.')
        if not isinstance(mapping['namespace'],str) or not re.fullmatch(r'\d{1,40}',mapping['namespace']):
            raise ValueError('The Dropbox folder changed. Verify its mapping again.')
        if mapping.get('recorded_root_cloud_only') is True and mapping.get('recorded_root') != '/':
            raise ValueError('The inferred Dropbox folder changed. Verify its mapping again.')
    except (KeyError,TypeError) as error:
        raise ValueError('Verify the Dropbox folder mapping again before checking files.') from error
    return state


def binding(connection,mapping):
    state=validate_mapping(connection,mapping)
    return sha256(json.dumps([state['connection_id'],mapping],sort_keys=True).encode()).hexdigest()


def target(track,mapping,audio_mappings=None):
    # A malformed saved mapping is a setup failure. Only a computed reference
    # from one captured track may be skipped below, never the mapping itself.
    remote_root=remote_path(mapping['remote_root'])
    if mapping.get('recorded_root') or mapping.get('provider')=='dropbox':
        from cloud_attachments import track_target
        target=track_target(track,mapping,audio_mappings)
        if not target:return None
        try:remote=remote_path(remote_root+'/'+target['relative_path'])
        except ValueError:return None
        return {**target,'remote_path':remote}
    from audio_paths import mapped_path,mapping_applies
    root=lexical_path(mapping['local_root'])
    for field in ('current_path','xml_location','original_path'):
        value=track.get(field)
        if not value:continue
        if mapping_applies(value,audio_mappings):
            from cloud_attachments import _safe_audio_reference
            if not _safe_audio_reference(value,audio_mappings):continue
            mapped=mapped_path(value,audio_mappings)
            if mapped is None:continue
            value=str(mapped)
        path=lexical_path(value)
        if not path or type(path) is not type(root) or not path.is_relative_to(root):continue
        parts=path.relative_to(root).parts
        if not parts or path.suffix.lower() not in AUDIO_EXTENSIONS:continue
        try:remote=remote_path(remote_root+'/'+ '/'.join(parts))
        except ValueError:return None
        return {'local_path':str(Path(mapping['local_root']).joinpath(*parts)),'remote_path':remote,'filename':parts[-1]}
    return None



def path_diagnostics(track,mapping):
    """Bounded private reference evidence; no path resolution or extra probes.

    These fields belong only to the local connector's unmapped-row diagnostics.
    Never include account metadata, credentials or an arbitrary service URL.
    """
    truncated=[];redacted=[]
    def bounded(name,value):
        if not isinstance(value,str):return None
        examined=value.strip()
        windows_drive=bool(re.match(r'^[A-Za-z]:',examined) and not re.match(r'^[A-Za-z]://',examined))
        if not windows_drive:
            try:
                uri=urlsplit(examined)
                if (uri.username or uri.password or
                        uri.scheme and (uri.scheme.lower()!='file' or uri.query or uri.fragment) or
                        uri.netloc and (uri.query or uri.fragment)):
                    redacted.append(name);return None
            except ValueError:
                redacted.append(name);return None
        if len(value)>4096:
            truncated.append(name);return value[:4095]+'…'
        return value
    result={'recorded_paths':{field:bounded('recorded_paths.'+field,track.get(field))
                              for field in ('current_path','xml_location','original_path')}}
    for target,field in (('mapping_recorded_root','recorded_root'),('mapping_local_root','local_root'),
                         ('mapping_remote_root','remote_root'),('namespace','namespace')):
        result[target]=bounded(target,mapping.get(field))
    result.update(truncated_fields=truncated,redacted_fields=redacted)
    return result


def local_available(path):
    try:
        path=Path(path);info=path.lstat()
        return stat.S_ISREG(info.st_mode) and not path.is_symlink() and not cloud_placeholder(info) and info.st_size>0 and os.access(path,os.R_OK)
    except OSError:return False


class Inventory(dict):
    def __init__(self):
        super().__init__()
        self.unsupported_paths=0
        # Up to five unreadable names, control characters written out, so they can be found
        # and renamed on the provider's website (#271).
        self.unsupported_examples=[]
        self.unsupported_skipped=0
        self.entries_listed=0;self.files_listed=0;self.folders_listed=0;self.pages_read=0
        self.listing_complete=False;self.incomplete_reasons=[]
        self.entry_limit=MAX_ENTRIES;self.page_limit=MAX_PAGES

    def coverage(self):
        return {'entries_listed':self.entries_listed,'files_listed':self.files_listed,
                'files_indexed':len(self),'folders_listed':self.folders_listed,'pages_read':self.pages_read,
                'listing_complete':self.listing_complete,'incomplete_reasons':list(self.incomplete_reasons),
                'entry_limit':self.entry_limit,'page_limit':self.page_limit,
                'unsupported_examples':list(self.unsupported_examples),
                'unsupported_names_skipped':self.unsupported_skipped}


def downloadable_metadata(remote,expected_path=None,*,require_hash=True):
    """Metadata eligibility only; actual consent rechecks the file and destination.

    Reachability includes empty/non-downloadable entries. Those must remain
    visible without offering an action that the verified-audio gate will reject.
    Bulk metadata may omit the optional content hash: preparation must refresh
    it before any transfer, rather than hiding an otherwise eligible action.
    """
    from dropbox_download import MAX_FILE_BYTES
    if not isinstance(remote,dict):return False
    path=remote.get('path_lower') or remote.get('path_display')
    content_hash=remote.get('content_hash')
    valid_hash=isinstance(content_hash,str) and re.fullmatch(r'[0-9a-f]{64}',content_hash)
    hash_available=valid_hash or (not require_hash and content_hash is None)
    return bool(remote.get('.tag')=='file' and isinstance(remote.get('id'),str) and remote['id']
                and isinstance(remote.get('rev'),str) and remote['rev']
                and type(remote.get('size')) is int and 0<remote['size']<=MAX_FILE_BYTES
                and hash_available
                and remote.get('is_downloadable',True) is True
                and isinstance(path,str) and (expected_path is None or isinstance(expected_path,str)
                    and path_key(path)==path_key(expected_path)))


def _inventory_path(value):
    """Separate unsupported names from malformed provider hierarchy evidence."""
    if (not isinstance(value,str) or not value.startswith('/') or value.endswith('/')
            or any(part in ('','.','..') for part in value[1:].split('/'))):
        raise ValueError('Dropbox returned an invalid metadata path while listing the selected folder.')
    return value,_supported_remote_path(value)


def map_targets(tracks, mapping, audio_mappings, progress):
    from cloud_progress import matching_tracks

    return [target(track, mapping, audio_mappings)
            for track in matching_tracks(tracks, 'Dropbox', progress, start=0, end=4, phase='Mapping recorded paths')]


def recommend_recorded_root(tracks, mapping):
    folder_name = mapping['remote_root'].rsplit('/', 1)[-1]
    return captured_prefix(tracks, folder_name, path_key)


def cloud_library_folder(connection, mapping, prefix):
    """Where a recorded ``/contents_<id>`` folder lives below the chosen folder, if anywhere (#273).

    rekordbox keeps uploaded files in ``<cloud folder>/rekordbox/contents_<id>``. Only the two
    exact folder paths are asked about; the account is never searched.
    """
    root = {'.tag': 'namespace_id', 'namespace_id': mapping['namespace']}
    chosen = remote_path(mapping['remote_root'])
    for base in (chosen + '/rekordbox', chosen):
        try:
            remote = connection.rpc('files/get_metadata', {'path': base + prefix}, path_root=root)
        except DropboxError as error:
            if error.status == 409 and error.tag in ('not_found', 'not_folder', 'not_file'):
                continue
            return None
        if isinstance(remote, dict) and remote.get('.tag') == 'folder':
            return base
    return None


def recorded_root_evidence(connection, tracks, mapping, progress):
    """Compare retaining or stripping contents_* using a small exact-file sample."""
    from cloud_progress import CloudProgress

    total = len(tracks)
    sample_count = min(total, MAX_PREFIX_SAMPLE)
    samples = {}
    for index, track in enumerate(tracks):
        bucket = index * sample_count // total
        distance = abs((2 * index + 1) * sample_count - (2 * bucket + 1) * total)
        if bucket in samples and distance >= samples[bucket][0]:
            continue
        for field in PATH_FIELDS:
            value = track.get(field)
            path = lexical_path(value)
            prefix = recorded_content_prefix(path)
            if prefix and path.suffix.lower() in AUDIO_EXTENSIONS:
                samples[bucket] = (distance, {field: value}, prefix)
                break

    targets = {}
    for _, reference, prefix in samples.values():
        for recorded_root in ('/', prefix):
            candidate = target(reference, {**mapping, 'recorded_root': recorded_root})
            if candidate:
                key = path_key(candidate['remote_path'])
                targets.setdefault(key, (candidate['remote_path'], candidate['filename'], set()))[2].add(recorded_root)
    if not targets:
        return None, None

    root = {'.tag': 'namespace_id', 'namespace_id': mapping['namespace']}
    checked = missing = matched = 0
    matching_prefixes = set()
    for expected_path, filename, prefixes in targets.values():
        progress(96 + checked / len(targets), CloudProgress('Dropbox', 'Checking recorded prefix',
                 item=filename, unit='paths', completed=checked, total=len(targets)))
        checked += 1
        try:
            remote = connection.rpc('files/get_metadata', {'path': expected_path}, path_root=root)
        except DropboxError as error:
            if error.status == 409 and error.tag in ('not_found', 'not_file', 'not_folder'):
                missing += 1
                continue
            break
        if not isinstance(remote, dict):
            break
        paths = [remote[field] for field in ('path_lower', 'path_display') if field in remote]
        if not paths or any(not isinstance(path, str) or path_key(path) != path_key(expected_path) for path in paths):
            break
        if remote.get('.tag') == 'folder':
            missing += 1
        elif downloadable_metadata(remote, expected_path, require_hash=False):
            matched += 1
            matching_prefixes.update(prefixes)
        else:
            break

    evidence = {'status': 'unverified', 'checked': checked, 'matched': matched}
    if matched + missing == len(targets) and len(matching_prefixes) == 1:
        return matching_prefixes.pop(), {**evidence, 'status': 'matched'}
    if missing == len(targets):
        evidence['status'] = 'not_found'
    return None, evidence


def _target_scopes(remote_root, wanted):
    if wanted is None:
        return [(remote_root, True)]
    prefix = path_key(remote_root)
    children = set()
    for path in wanted:
        if not path.startswith(prefix + '/'):
            raise ValueError('A Dropbox track path is outside the selected folder.')
        first, sep, _ = path[len(prefix) + 1:].partition('/')
        children.add((first, bool(sep)))
    if remote_root and not any(nested and CONTENT_FOLDER.fullmatch(first) for first, nested in children):
        return [(remote_root, True)] if children else []
    # A selected namespace root is never traversed recursively. Collections
    # using contents_* also skip adjacent folders beneath the selected parent.
    scopes = {(remote_root + '/' + first, True) if nested else (remote_root, False)
              for first, nested in children}
    if len(scopes) > MAX_TARGET_SCOPES:
        raise ValueError('Choose a narrower Dropbox folder before scanning this collection.')
    return sorted(scopes)


def inventory(connection, mapping, progress, *, targets=None):
    """List only proven target branches when given computed full track paths."""
    from cloud_progress import CloudProgress, retry_metadata_read

    root = {'.tag': 'namespace_id', 'namespace_id': mapping['namespace']}
    wanted = None if targets is None else {path_key(remote_path(path)) for path in targets}
    scopes = _target_scopes(mapping['remote_root'], wanted)
    files = Inventory()
    paths, identities = set(), set()

    def report_page(item):
        progress(5 + min(60, files.pages_read), CloudProgress('Dropbox', 'Reading folder metadata',
                 item=item, unit='entries', completed=files.entries_listed, pages=files.pages_read))

    def scan_scope(scope, recursive):
        route = 'files/list_folder'
        payload = {'path': scope, 'recursive': recursive, 'include_deleted': False, 'limit': 2000}
        prefix = path_key(scope)
        cursors = set()
        last_item = scope
        while files.pages_read < MAX_PAGES:
            try:
                result = retry_metadata_read(lambda route=route, payload=payload: connection.rpc(route, payload, path_root=root),
                                             DropboxError, lambda item=last_item: report_page(item))
            except DropboxError as error:
                if (route == 'files/list_folder' and scope != mapping['remote_root']
                        and error.status == 409 and error.tag in ('not_found', 'not_folder')):
                    return True
                raise
            if not isinstance(result, dict):
                raise ValueError('Dropbox returned an invalid metadata listing.')
            entries, more = result.get('entries'), result.get('has_more')
            if not isinstance(entries, list) or not isinstance(more, bool):
                raise ValueError('Dropbox returned an invalid metadata listing.')
            files.pages_read += 1
            for entry in entries:
                if files.entries_listed >= MAX_ENTRIES:
                    files.incomplete_reasons.append('entry_limit')
                    report_page(last_item)
                    return False
                files.entries_listed += 1
                if not isinstance(entry, dict) or entry.get('.tag') not in ('file', 'folder'):
                    raise ValueError('Dropbox returned an invalid metadata entry.')
                path, supported = _inventory_path(entry.get('path_lower') or entry.get('path_display'))
                key = path_key(path)
                selected_folder = bool(prefix and key == prefix and entry['.tag'] == 'folder')
                if not selected_folder and ((prefix and not key.startswith(prefix + '/'))
                        or (not recursive and key.rpartition('/')[0] != prefix)):
                    raise ValueError('Dropbox returned a path outside the selected folder.')
                identity = entry.get('id')
                if (not isinstance(identity, str) or not identity or len(identity) > 4096
                        or any(ord(c) < 32 for c in identity)):
                    raise ValueError('Dropbox returned an invalid metadata identity.')
                if key in paths or identity in identities:
                    raise ValueError('Dropbox returned ambiguous file paths.')
                paths.add(key)
                identities.add(identity)
                display = entry.get('path_display')
                if display is not None:
                    display, display_supported = _inventory_path(display)
                    if path_key(display) != key:
                        raise ValueError('Dropbox returned inconsistent metadata paths.')
                    supported = supported and display_supported
                if selected_folder:
                    # Dropbox can echo the selected folder at the beginning of
                    # a recursive listing. Verify its identity in the same
                    # namespace before excluding it from the child inventory.
                    selected = retry_metadata_read(
                        lambda: connection.rpc('files/get_metadata', {'path': scope}, path_root=root),
                        DropboxError, lambda item=last_item: report_page(item))
                    if (not isinstance(selected, dict) or selected.get('.tag') != 'folder'
                            or selected.get('id') != identity):
                        raise ValueError('Dropbox returned a different identity for the selected folder.')
                    continue
                if not supported:
                    # A name that can't be one of the collection's mapped paths leaves the listing
                    # conclusive for them, so a mapped path that isn't listed is Not found (#273).
                    if wanted is None or key in wanted:
                        files.unsupported_paths += 1
                    else:
                        files.unsupported_skipped += 1
                    if len(files.unsupported_examples) < 5:
                        files.unsupported_examples.append(visible_name(display or path))
                # Progress may show the branch or a track from this collection.
                if wanted is None or key in wanted:
                    last_item = display or path
                if entry['.tag'] == 'folder':
                    files.folders_listed += 1
                    continue
                if (not isinstance(entry.get('rev'), str) or not entry['rev'] or len(entry['rev']) > 4096
                        or any(ord(c) < 32 for c in entry['rev']) or type(entry.get('size')) is not int
                        or entry['size'] < 0 or ('is_downloadable' in entry and type(entry['is_downloadable']) is not bool)):
                    raise ValueError('Dropbox returned invalid file metadata.')
                files.files_listed += 1
                if supported and (wanted is None or key in wanted):
                    files[key] = entry
            report_page(last_item)
            if not more:
                return True
            cursor = result.get('cursor')
            if not isinstance(cursor, str) or not cursor or cursor in cursors:
                raise ValueError('Dropbox returned an invalid listing cursor.')
            cursors.add(cursor)
            route = 'files/list_folder/continue'
            payload = {'cursor': cursor}
        files.incomplete_reasons.append('page_limit')
        return False

    if scopes:
        report_page(scopes[0][0])
        files.listing_complete = all(scan_scope(scope, recursive) for scope, recursive in scopes)
    if files.unsupported_paths:
        files.incomplete_reasons.append('unsupported_paths')
    return files, files.listing_complete and not files.unsupported_paths

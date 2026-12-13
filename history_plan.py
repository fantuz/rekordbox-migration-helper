"""Compare what was removed with a clean-up plan, by entry ID (design 2026-12-13, "Plan check")."""

import csv
import io
import json
import re
from xml.parsers import expat

ID_COLUMNS = ('EntryID', 'ID', 'id')
# Lists in a clean-up script's JSON that name entries kept or held, not removed.
NOT_REMOVED = {'keep', 'kept', 'wait', 'hold', 'held'}
MAX_PLAN_BYTES = 64 * 1024 * 1024


def _reject(*_arguments):
    raise ValueError('The plan XML uses a DTD or entities, which are not read.')


def _xml(data):
    playlist_keys, collection = set(), set()
    section = []

    def start(name, attributes):
        section.append(name)
        if name == 'TRACK':
            if 'PLAYLISTS' in section and attributes.get('Key'):
                playlist_keys.add(attributes['Key'])
            elif 'COLLECTION' in section and attributes.get('TrackID'):
                collection.add(attributes['TrackID'])

    def end(_name):
        section.pop()

    parser = expat.ParserCreate()
    parser.StartDoctypeDeclHandler = _reject
    parser.EntityDeclHandler = _reject
    parser.StartElementHandler, parser.EndElementHandler = start, end
    try:
        parser.Parse(data, True)
    except expat.ExpatError as error:
        raise ValueError('The plan is not readable rekordbox XML.') from error
    return playlist_keys or collection


def _csv(text):
    sample = text[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=',;\t')
    except csv.Error:
        dialect = csv.excel
    rows = [row for row in csv.reader(io.StringIO(text), dialect) if any(cell.strip() for cell in row)]
    if not rows:
        return set()
    header = [cell.strip() for cell in rows[0]]
    for name in ID_COLUMNS:
        if name in header:
            column = header.index(name)
            return {row[column].strip() for row in rows[1:] if len(row) > column and row[column].strip()}
    return {row[0].strip() for row in rows if row and row[0].strip().isdigit()}


def _scalar(value):
    return isinstance(value, (str, int)) and not isinstance(value, bool) and str(value).strip() != ''


def _json(value):
    if isinstance(value, list):
        found = set()
        for item in value:
            if _scalar(item):
                found.add(str(item).strip())
            elif isinstance(item, dict):
                remove = item.get('remove', True)
                if remove is True and _scalar(item.get('id')):
                    found.add(str(item['id']).strip())
                elif _scalar(remove):
                    found.add(str(remove).strip())
            elif isinstance(item, list):
                found |= _json(item)
        return found
    if isinstance(value, dict):
        if isinstance(value.get('remove'), list):
            return _json(value['remove'])
        found = set()
        for name, item in value.items():
            if str(name).casefold() not in NOT_REMOVED and isinstance(item, list):
                found |= _json(item)
        return found
    return set()


def parse(data, filename):
    """Entry IDs a plan file names for removal: rekordbox XML, CSV or a clean-up script's JSON."""
    if len(data) > MAX_PLAN_BYTES:
        raise ValueError('The plan file is larger than 64 MB.')
    name = str(filename or '').casefold()
    text = data.decode('utf-8-sig', errors='replace')
    stripped = text.lstrip()
    if name.endswith('.xml') or stripped.startswith('<'):
        return _xml(data)
    if name.endswith('.json') or stripped[:1] in ('[', '{'):
        try:
            return _json(json.loads(text))
        except ValueError as error:
            raise ValueError('The plan is not readable JSON.') from error
    if name.endswith(('.csv', '.tsv', '.txt')):
        found = _csv(text)
        if found:
            return found
    raise ValueError('Choose a rekordbox XML, CSV or JSON plan that lists entry IDs.')


def compare(planned, done, copies):
    """Planned against done entry IDs, and removed entries that left no copy behind."""
    done_as_planned = sorted(planned & done, key=_order)
    return {
        'done_as_planned': done_as_planned,
        'planned_not_done': sorted(planned - done, key=_order),
        'done_not_planned': sorted(done - planned, key=_order),
        'without_copy': [identity for identity in done_as_planned if not copies.get(identity)],
    }


def _order(identity):
    return (0, int(identity), '') if str(identity).isdigit() else (1, 0, str(identity))


# ---- Guard before removing through rekordbox XML (#262) ----


def _local(path):
    """A path rekordbox can match from an XML Location: a drive letter or an absolute POSIX path outside /contents_."""
    text = str(path or '').strip()
    if re.match(r'^[A-Za-z]:[\\/]', text):
        return text
    if text.startswith('/') and not re.match(r'^/contents_[^/]*/', text):
        return text
    return None


def _key(path):
    return re.sub(r'[\\/]+', '/', path).casefold()


def guard(planned, active):
    """Which planned entries can be listed in an XML removal playlist without hitting another entry.

    rekordbox matches a Location against FolderPath and against a cloud entry's
    OrgFolderPath, and when several entries match it takes the one created first. So a
    path is listed only when every active entry on it is planned; a path shared by
    several planned entries needs one pass per entry, each verified by ID.
    """
    planned = {str(identity) for identity in planned}
    owners, by_id = {}, {}
    for track in active:
        identity = str(track.get('id'))
        by_id[identity] = track
        for field in ('current_path', 'original_path'):
            path = _local(track.get(field))
            if path:
                owners.setdefault(_key(path), set()).add(identity)
    listable, blocked, shared, no_path = [], [], {}, []
    for identity in sorted(planned & set(by_id), key=_order):
        track = by_id[identity]
        path = _local(track.get('current_path')) or _local(track.get('original_path'))
        if not path:
            no_path.append(identity)
            continue
        others = owners.get(_key(path), set()) - {identity}
        unplanned = sorted(others - planned, key=_order)
        if unplanned:
            blocked.append({'id': identity, 'path': path, 'unplanned': unplanned})
        elif others:
            shared.setdefault(_key(path), {'path': path, 'ids': set()})['ids'] |= others | {identity}
        else:
            listable.append({'id': identity, 'path': path})
    return {
        'listable': listable,
        'blocked': blocked,
        'several_passes': [{'path': row['path'], 'ids': sorted(row['ids'], key=_order)} for row in shared.values()],
        'no_path': no_path,
        'not_active': sorted(planned - set(by_id), key=_order),
    }


def playlist_xml(name, rows):
    """A rekordbox XML file whose one playlist lists each guarded path once, for Import Playlist."""
    from urllib.parse import quote
    from xml.etree import ElementTree

    root = ElementTree.Element('DJ_PLAYLISTS', Version='1.0.0')
    ElementTree.SubElement(root, 'PRODUCT', Name='Library Workbench', Version='', Company='')
    collection = ElementTree.SubElement(root, 'COLLECTION', Entries=str(len(rows)))
    for number, row in enumerate(rows, 1):
        location = 'file://localhost/' + quote(row['path'].replace('\\', '/').lstrip('/'), safe='/:')
        ElementTree.SubElement(collection, 'TRACK', TrackID=str(number), Location=location)
    playlists = ElementTree.SubElement(root, 'PLAYLISTS')
    top = ElementTree.SubElement(playlists, 'NODE', Type='0', Name='ROOT', Count='1')
    playlist = ElementTree.SubElement(top, 'NODE', Name=name, Type='1', KeyType='0', Entries=str(len(rows)))
    for number in range(1, len(rows) + 1):
        ElementTree.SubElement(playlist, 'TRACK', Key=str(number))
    return ElementTree.tostring(root, encoding='utf-8', xml_declaration=True)

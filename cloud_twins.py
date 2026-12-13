"""Cloud twins (#263): a cloud entry whose OrgFolderPath is the FolderPath of an active local entry.

They are two collection entries for one file. On the computer holding the file the deck
opens the local twin; an XML import or a removal by path reaches the older of the two.
"""

import re

EXAMPLES = 10
FIELDS = (('rating', 'Rating'), ('bpm', 'BPM'), ('key', 'KeyID'))


def _key(path):
    return re.sub(r'[\\/]+', '/', str(path or '').strip()).casefold()


def _cloud(path):
    return bool(re.match(r'^/contents_[^/]+/', str(path or '')))


def summary(rows):
    """Pairs, which entry is older, and how often rating, BPM or key differ. ``rows`` are active djmdContent rows."""
    locals_by_path = {}
    for row in rows:
        if row.get('FolderPath') and not _cloud(row['FolderPath']):
            locals_by_path.setdefault(_key(row['FolderPath']), row)
    pairs, cloud_older, local_older, examples = 0, 0, 0, []
    differ = {name: 0 for name, _column in FIELDS}
    for row in rows:
        if not _cloud(row.get('FolderPath')) or not row.get('OrgFolderPath'):
            continue
        local = locals_by_path.get(_key(row['OrgFolderPath']))
        if local is None:
            continue
        pairs += 1
        older = None
        if row.get('created_at') and local.get('created_at') and row['created_at'] != local['created_at']:
            older = 'cloud' if str(row['created_at']) < str(local['created_at']) else 'local'
            cloud_older += older == 'cloud'
            local_older += older == 'local'
        changed = [name for name, column in FIELDS if row.get(column) != local.get(column)]
        for name in changed:
            differ[name] += 1
        if len(examples) < EXAMPLES:
            examples.append(
                {
                    'cloud_id': str(row['ID']),
                    'local_id': str(local['ID']),
                    'path': local['FolderPath'],
                    'older': older,
                    'differ': changed,
                }
            )
    return {
        'pairs': pairs,
        'cloud_older': cloud_older,
        'local_older': local_older,
        'differ': differ,
        'examples': examples,
    }

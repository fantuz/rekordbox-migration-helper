"""Entries rekordbox could not read (#283).

rekordbox records a file's type and length when it first reads it. An active entry
with ``FileType`` 0 and no ``Length`` was never read: the file may be empty, cut
short by a failed conversion, or not audio at all. Sampler captures (``.rbsc``) have
their own type and are not counted.
"""

import re

EXAMPLES = 10


def _unread(row):
    return 'FileType' in row and 'Length' in row and not row.get('FileType') and not row.get('Length')


def summary(rows):
    """Count active ``djmdContent`` rows that rekordbox never read, with up to ten examples."""
    found = [row for row in rows if _unread(row)]
    cloud = sum(bool(re.match(r'^/contents_[^/]+/', str(row.get('FolderPath') or ''))) for row in found)
    examples = [
        {
            'id': str(row.get('ID')),
            'title': str(row.get('Title') or ''),
            'file': re.split(r'[\\/]', str(row.get('FolderPath') or ''))[-1],
            'cloud': bool(re.match(r'^/contents_[^/]+/', str(row.get('FolderPath') or ''))),
        }
        for row in found[:EXAMPLES]
    ]
    return {'count': len(found), 'cloud': cloud, 'examples': examples}

"""Cloud Library Sync bookkeeping read from a private copy of master.db (#269).

``agentRegistry`` also holds a sync credential (``agentCredentials``). Only the
rows named in ``REGISTRY_ROWS`` are ever selected, so the credential is not
read, reported, saved or logged.
"""

# The three rows that describe sync progress. Measured with rekordbox 7.3.0:
# a change has reached the cloud when its row's usn is at or below lastUpdateCount.
REGISTRY_ROWS = ('lastSyncTime', 'lastUpdateCount', 'localUpdateCount')

# ServiceID values verified on one library with Cloud Library Sync on Dropbox.
# Any other value, Google Drive's included, stays unlabelled.
SERVICE_LABELS = {0: 'local', 2: 'dropbox'}


def service_label(value):
    """'local', 'dropbox', or None for a value that has not been verified."""
    if isinstance(value, bool):
        return None
    if isinstance(value, str) and value.strip().isdigit():
        value = int(value.strip())
    return SERVICE_LABELS.get(value) if isinstance(value, int) else None


def _quoted(name):
    return '"' + name.replace('"', '""') + '"'


def cloud_sync_state(db, columns):
    """Counters, rows not yet uploaded and service counts; None without sync bookkeeping."""
    registry = columns.get('agentRegistry', set())
    if not {'registry_id', 'int_1'} <= registry:
        return None
    wanted = 'registry_id,int_1' + (',date_1' if 'date_1' in registry else ',NULL')
    marks = ','.join('?' for _ in REGISTRY_ROWS)
    values = {
        row[0]: row[1:]
        for row in db.execute(
            'SELECT ' + wanted + ' FROM agentRegistry WHERE registry_id IN (' + marks + ')', REGISTRY_ROWS
        )
    }
    if not values:
        return None
    last_update = values.get('lastUpdateCount', (None, None))[0]
    local_update = values.get('localUpdateCount', (None, None))[0]
    last_sync = values.get('lastSyncTime', (None, None))[1]
    if not isinstance(last_update, int) or isinstance(last_update, bool):
        last_update = None
    pending, max_usn = {}, None
    for table in sorted(columns):
        if table == 'agentRegistry' or 'usn' not in columns[table]:
            continue
        highest, above = db.execute(
            'SELECT max(usn),sum(usn>?) FROM ' + _quoted(table), (last_update if last_update is not None else -1,)
        ).fetchone()
        if isinstance(highest, int):
            max_usn = highest if max_usn is None else max(max_usn, highest)
        if last_update is not None and above:
            pending[table] = above
    services = []
    content = columns.get('djmdContent', set())
    if 'ServiceID' in content:
        active = ' WHERE coalesce(rb_local_deleted,0)=0' if 'rb_local_deleted' in content else ''
        counts = db.execute('SELECT ServiceID,count(*) FROM djmdContent' + active + ' GROUP BY ServiceID').fetchall()
        services = [
            {'service_id': service, 'label': service_label(service), 'tracks': count}
            for service, count in sorted(counts, key=lambda row: (-row[1], str(row[0])))
        ]
    pending_rows = sum(pending.values()) if last_update is not None else None
    return {
        'last_sync_time': last_sync if isinstance(last_sync, str) else None,
        'last_update_count': last_update,
        'local_update_count': local_update
        if isinstance(local_update, int) and not isinstance(local_update, bool)
        else None,
        'max_usn': max_usn,
        'pending_rows': pending_rows,
        'pending_by_table': pending,
        'complete': pending_rows == 0,
        'services': services,
    }

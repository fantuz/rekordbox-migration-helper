"""Review collection references and publish an explicitly confirmed Workbench copy."""
import json
import re
from hashlib import sha256

from flask import abort, jsonify, request

from cleanup_context import build_context, workspace_stamp
import resource_policy
from cleanup_operation import apply_cleanup, preview_cleanup
from cleanup_paths import PathInspector
from cleanup_review import build_report
from collection_sources import resolve
from file_health import local_request, selected_source
from onetagger_catalog_ids import catalog_ids_for_tracks
from track_identity import library_id_query
from stored_json import unpack
from workbench_store import Store, encoded


KIND = 'collection cleanup'
MAX_TRACKS = resource_policy.caps()['cleanup_tracks']
ID = re.compile(r'[a-f0-9]{32}')
SORT_COLUMNS = {
    'title': "nullif(json_extract(payload,'$.title'),'') COLLATE NOCASE",
    'volume': "nullif(json_extract(payload,'$.volume'),'') COLLATE NOCASE",
    'status': "nullif(json_extract(payload,'$.status'),'')",
    'recorded_size': "CASE WHEN json_type(payload,'$.recorded_size')='integer' "
                     "THEN json_extract(payload,'$.recorded_size') END",
    'evidence': "coalesce(json_extract(payload,'$.proof'), "
                "(SELECT value FROM json_each(report_rows.payload,'$.reasons') "
                "WHERE value NOT IN ('host_review_only','save_snapshot') ORDER BY key LIMIT 1), "
                "json_extract(payload,'$.signals[0]'))",
}


def _identity(value):
    if not isinstance(value, str) or not ID.fullmatch(value):
        raise ValueError('Choose a saved collection cleanup report.')
    return value


def _body():
    value = request.get_json(silent=True)
    if not isinstance(value, dict):
        raise ValueError('Provide a collection cleanup request.')
    return value


def _read_snapshot(store, identity):
    with store.connection() as db:
        record = db.execute('SELECT payload,digest FROM snapshots WHERE id=?', (identity,)).fetchone()
    try:
        document = unpack(record['payload']) if record else None
    except ValueError:
        document = None
    if document is None or sha256(document.encode()).hexdigest() != record['digest']:
        raise ValueError('This snapshot is unavailable or has changed. Select the source again.')
    return json.loads(document), record['digest']


def _size_bound(args, field):
    value = args.get(field, '')
    if not value:
        return None
    if len(value) > 19 or not value.isascii() or not value.isdecimal() or int(value) >= 2 ** 63:
        raise ValueError('Use non-negative limits, with the minimum no greater than the maximum.')
    return int(value)


def _report_page(store, identity, source_key, args):
    try:
        offset, limit = int(args.get('offset', 0)), int(args.get('limit', 50))
    except ValueError:
        raise ValueError('Choose a valid cleanup report page.') from None
    if not 0 <= offset <= MAX_TRACKS or not 1 <= limit <= 100:
        raise ValueError('Choose a valid cleanup report page.')
    sort, direction = args.get('sort', ''), args.get('direction', 'asc')
    if sort not in ('', *SORT_COLUMNS) or direction not in ('asc', 'desc'):
        raise ValueError('Choose a supported collection sort')
    if sort:
        column = SORT_COLUMNS[sort]
        ordering = f'{column} IS NULL, {column} {direction.upper()}, ordinal'
    else:
        ordering = 'ordinal'
    section = args.get('candidate', '')
    if section not in ('', 'eligible', 'protected', 'missing', 'duplicate'):
        raise ValueError('Choose a supported cleanup filter.')
    clauses = ['report_id=?']
    params = [identity]
    if section == 'eligible':
        clauses.append("section IN ('missing','duplicate')")
    elif section:
        clauses.append('section=?')
        params.append(section)
    for field in ('status', 'volume', 'os', 'proof', 'reason', 'signal', 'q'):
        value = args.get(field, '')
        if len(value) > 512:
            raise ValueError('Choose a shorter cleanup filter.')
        if value:
            if field == 'q':
                library_id = library_id_query(value)
                clauses.append('track_id=?' if library_id is not None else 'instr(search_text,?)>0')
                params.append(library_id if library_id is not None else value.casefold())
            elif field in ('reason', 'signal'):
                clauses.append('EXISTS (SELECT 1 FROM json_each(report_rows.payload,?) WHERE value=?)')
                params.extend(('$.' + field + 's', value))
            else:
                clauses.append('json_extract(payload,?)=?')
                params.extend(('$.' + field, value))
    size_min = _size_bound(args, 'size_min')
    size_max = _size_bound(args, 'size_max')
    if size_min is not None and size_max is not None and size_min > size_max:
        raise ValueError('Use non-negative limits, with the minimum no greater than the maximum.')
    if size_min is not None or size_max is not None:
        clauses.append("json_type(payload,'$.recorded_size')='integer'")
    for bound, comparison in ((size_min, '>='), (size_max, '<=')):
        if bound is not None:
            clauses.append("json_extract(payload,'$.recorded_size')" + comparison + '?')
            params.append(bound)
    with store.connection() as db:
        db.execute('BEGIN')
        record = db.execute('SELECT summary,created FROM reports WHERE id=? AND kind=? AND sources=?',
                            (identity, KIND, encoded([source_key]))).fetchone()
        if not record:
            abort(404, 'Cleanup report not found for this source.')
        where = ' AND '.join(clauses)
        count = db.execute('SELECT count(*) FROM report_rows WHERE ' + where, params).fetchone()[0]
        page = db.execute('SELECT payload FROM report_rows WHERE ' + where + ' ORDER BY ' + ordering + ' LIMIT ? OFFSET ?',
                          (*params, limit, offset))
        return dict(id=identity, created=record['created'], summary=json.loads(record['summary']),
                    rows=[json.loads(row[0]) for row in page], total=count, offset=offset, limit=limit,
                    sort=sort, direction=direction)


def register(owner):
    app = owner.app

    def store():
        return Store(owner.DATA / 'workbench-sidecar.sqlite3')

    def source_key(source):
        if source == 'workspace':
            return 'session:' + owner.current()['id']
        selected_source(source)
        return source[9:] if source.startswith('snapshot:') else source

    def local():
        if not local_request():
            abort(403, 'Open collection cleanup on the computer running Library Workbench.')

    def launch(work, label):
        return jsonify(job=owner.launch(work, label, local_only=True))

    @app.get('/api/collection-cleanup')
    def collection_cleanup_info():
        local()
        source = request.args.get('source', '')
        inspector = PathInspector.current()
        reports = []
        if source:
            key = source_key(source)
            with store().connection() as db:
                records = db.execute('SELECT id,created,summary FROM reports WHERE kind=? AND sources=? '
                                     'ORDER BY created DESC LIMIT 20', (KIND, encoded([key])))
                reports = [dict(id=r['id'], created=r['created'], summary=json.loads(r['summary'])) for r in records]
        return jsonify(source=source, host=inspector.host, can_apply=inspector.can_apply, reports=reports)

    @app.get('/api/collection-cleanup/<identity>')
    def cleanup_page(identity):
        local()
        source = request.args.get('source')
        saved = store()
        key = source_key(source)
        page = _report_page(saved, _identity(identity), key, request.args)
        scope = key
        if source.startswith('snapshot:'):
            with saved.connection() as db:
                snapshot = db.execute('SELECT scope_key FROM snapshots WHERE id=?', (key,)).fetchone()
            scope = snapshot['scope_key'] or '' if snapshot else ''
        ids = {identity for row in page['rows'] for identity in (row['id'], row.get('keeper_id')) if identity is not None}
        catalog = catalog_ids_for_tracks(saved, scope, ids) if ids else {}
        for row in page['rows']:
            row['catalog_ids'] = catalog.get(row['id'], {})
            row['keeper_catalog_ids'] = catalog.get(row.get('keeper_id'), {})
        return jsonify(source=source, **page)

    @app.post('/api/collection-cleanup/scan')
    def cleanup_scan():
        local()
        body = _body()
        source = body.get('source')
        key = source_key(source)
        saved_source = source.startswith('snapshot:')
        compare = body.get('compare_bytes', False)
        if not isinstance(compare, bool) or compare and (body.get('local_only') is not True or not saved_source):
            raise ValueError('Confirm an always-local Music folder and select a saved snapshot to compare audio.')
        if compare and not PathInspector.current().can_apply:
            raise ValueError('Audio comparison requires the original Windows or macOS computer.')
        session = owner.current() if source == 'workspace' else None

        def work(progress):
            saved = store()
            progress(1, 'Reading the selected collection')
            if saved_source:
                snapshot, digest = _read_snapshot(saved, key)
            elif session is not None:
                with owner.lock:
                    if owner.sessions.get(owner.active) is not session:
                        raise ValueError('Workspace changed. Scan the current collection again.')
                    snapshot = resolve(owner, source)
                digest = None
            else:
                snapshot, digest = resolve(owner, source), None
            if len(snapshot['tracks']) > MAX_TRACKS:
                raise ValueError('This collection exceeds the cleanup review limit of 250,000 tracks.')
            context = build_context(owner, saved, snapshot)
            report = build_report(snapshot, compare_bytes=compare, review_only=not saved_source,
                                  progress=progress, **context)
            rows = report.pop('rows')
            for row in rows:
                row['track_id'] = row['id']
                row['section'] = row['candidate'] or ('protected' if row['protected'] else 'retained')
            report.update(source=source, source_digest=digest, source_label=snapshot.get('label', ''),
                          compare_bytes=compare)
            progress(99, 'Saving the collection cleanup report')
            result = saved.save_report(KIND, [key], report, rows)
            return {'id': result['id']}

        return launch(work, 'Reviewing collection references')

    @app.post('/api/collection-cleanup/preview')
    @app.post('/api/collection-cleanup/apply')
    def cleanup_selection():
        local()
        body = _body()
        source = selected_source(body.get('source'))
        if not source.startswith('snapshot:'):
            raise ValueError('Save a snapshot and review it before creating a cleaned copy.')
        if not PathInspector.current().can_apply:
            abort(403, 'Collection cleanup is review-only on this host.')
        report_id = _identity(body.get('report_id'))
        applying = request.path.endswith('/apply')

        def work(progress):
            saved = store()
            cloud_roots = ()

            def recheck(snapshot, compare_bytes, ids, db=None, context_only=False, locations=None):
                nonlocal cloud_roots
                with owner.lock:
                    stamp = workspace_stamp(owner, snapshot) or 'independent-snapshot'
                    if context_only:
                        from cleanup_review import location_evidence
                        inspector = PathInspector.current(extra_cloud_roots=cloud_roots)
                        return {'context_stamp': stamp, 'locations': {
                            identity: location_evidence(inspector.inspect(path))
                            for identity, path in locations.items()}}
                    context = build_context(owner, saved, snapshot, db=db)
                    cloud_roots = context['extra_cloud_roots']
                result = build_report(snapshot, compare_bytes=compare_bytes, scope_ids=ids,
                                      progress=progress, **context)
                result['context_stamp'] = stamp
                return result

            args = (saved, source[9:], report_id, body.get('selected_ids'))
            if applying:
                return apply_cleanup(*args, body.get('token'), body.get('confirmation'),
                                     body.get('original_computer'), body.get('local_only'), recheck,
                                     publication_lock=owner.lock,
                                     checkpoint=lambda: progress(99, 'Verifying the cleaned snapshot'))
            return preview_cleanup(*args, recheck, publication_lock=owner.lock,
                                   checkpoint=lambda: progress(99, 'Saving the selection preview'))

        return launch(work, 'Creating a cleaned Workbench snapshot' if applying else 'Checking selected references')

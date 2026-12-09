"""Reversible cleanup of app-owned investigations; never delete source libraries."""
from contextlib import ExitStack
from hashlib import sha256
from itertools import groupby
import json
import re
import shutil
import sqlite3
import storage_errors
from import_artifacts import incomplete_stamps
from result_cache import clear as clear_results,connection as cache_connection
from threading import RLock
from uuid import uuid4

from flask import jsonify, request
from stored_json import unpack
from workbench_store import Store, encoded, now

ID = re.compile(r'^[a-f0-9]{32}$')
TABLES = {'snapshots': ('snapshots', 'id'), 'reports': ('reports', 'id'), 'batches': ('mb_batches', 'id')}
RELATED = {'reports': [('report_rows', 'report_id')], 'batches': [('mb_results', 'batch_id')]}
RESTORABLE_TABLES = {'overrides', 'override_history', 'duplicate_hash_evidence'} | {table for table, _ in TABLES.values()} | {
    table for related in RELATED.values() for table, _ in related
}
ARCHIVE_FORMAT = 2
CHUNK_BYTES = 64 * 1024
ARCHIVE_DB_TIMEOUT = 90
# Older archives have an items array instead of a small manifest.
ARCHIVE_COUNT = "coalesce(json_extract(payload,'$.count'),json_array_length(payload,'$.items'))"


def encoded_size(value, fingerprint):
    raw = encoded(value).encode()
    return len(raw), sha256(raw).hexdigest() if fingerprint else ''


class ArchiveWriter:
    def __init__(self, db, identity):
        self.db, self.identity = db, identity
        self.entries = 0
        # Leave space for the archive ID, entry positions and SQLite record header.
        self.chunk_size = max(1, min(CHUNK_BYTES, db.getlimit(sqlite3.SQLITE_LIMIT_LENGTH) - 256))

    def add(self, section, key, value):
        raw = encoded([section, key, value]).encode()
        self.db.executemany(
            'INSERT INTO investigation_archive_entries(archive_id,ordinal,fragment,payload) VALUES (?,?,?,?)',
            ((self.identity, self.entries, fragment, raw[start:start + self.chunk_size])
             for fragment, start in enumerate(range(0, len(raw), self.chunk_size))),
        )
        self.entries += 1

    def move_rows(self, table, field=None, identity=None):
        where = ' WHERE ' + field + '=?' if field else ''
        parameters = (identity,) if field else ()
        for row in self.db.execute('SELECT * FROM ' + table + where, parameters):
            self.add('table', table, dict(row))
        self.db.execute('DELETE FROM ' + table + where, parameters)


def archive_entries(db, identity, manifest):
    if 'format' not in manifest:
        for kind, item in manifest['files']:
            yield 'file', kind, item
        for table, rows in manifest['tables'].items():
            for row in rows:
                yield 'table', table, row
        for name, value in manifest['settings'].items():
            yield 'setting', name, value
        for plan_id, plan in manifest['plans'].items():
            yield 'plan', plan_id, plan
        return
    parts = db.execute('SELECT ordinal,fragment,payload FROM investigation_archive_entries '
                       'WHERE archive_id=? ORDER BY ordinal,fragment', (identity,))
    entries = 0
    for ordinal, fragments in groupby(parts, key=lambda row: row[0]):
        if ordinal != entries:
            raise ValueError('The archive is incomplete')
        chunks = []
        for _, fragment, payload in fragments:
            if fragment != len(chunks):
                raise ValueError('The archive is incomplete')
            chunks.append(payload)
        yield json.loads(b''.join(chunks))
        entries += 1
    if entries != manifest['entries']:
        raise ValueError('The archive is incomplete')


def archive_digest(db, rowid):
    digest = sha256()
    with db.blobopen('investigation_archives', 'payload', rowid, readonly=True) as payload:
        while chunk := payload.read(CHUNK_BYTES):
            digest.update(chunk)
    return digest.hexdigest()


def restore_row(db, schemas, table, values):
    if table not in RESTORABLE_TABLES:
        raise ValueError('Invalid archived table')
    if table not in schemas:
        fields = db.execute('PRAGMA table_info(' + table + ')').fetchall()
        schemas[table] = ([field[1] for field in fields], [field[1] for field in fields if field[5]])
    columns, primary = schemas[table]
    if set(values) != set(columns):
        raise ValueError('Archived schema differs; restore with the matching application version')
    if primary and db.execute('SELECT 1 FROM ' + table + ' WHERE ' + ' AND '.join(key + '=?' for key in primary),
                              [values[key] for key in primary]).fetchone():
        raise ValueError('An investigation with this identity already exists; nothing was restored')
    db.execute('INSERT INTO ' + table + ' (' + ','.join(columns) + ') VALUES (' + ','.join('?' for _ in columns) + ')',
               [values[key] for key in columns])


def delete_archive(db, identity):
    db.execute('DELETE FROM investigation_archive_entries WHERE archive_id=?', (identity,))
    db.execute('DELETE FROM investigation_archives WHERE id=?', (identity,))


def read_setting(db, name, default):
    row = db.execute('SELECT value FROM settings WHERE name=?', (name,)).fetchone()
    return json.loads(row[0]) if row is not None else default


def remove_empty_archive(folder):
    # An unsuccessful reverse rename may have left recoverable files here.
    try:
        for child in folder.iterdir():
            try:
                child.rmdir()
            except OSError:
                pass
        folder.rmdir()
    except OSError:
        pass


def register(owner):
    app = owner.app
    gate = RLock()
    def store():
        result = Store(owner.DATA / 'workbench-sidecar.sqlite3', timeout=ARCHIVE_DB_TIMEOUT)
        try:
            with result.connection(timeout=ARCHIVE_DB_TIMEOUT) as db:
                db.execute('CREATE TABLE IF NOT EXISTS investigation_archives(id TEXT PRIMARY KEY,created TEXT,payload TEXT)')
                db.execute('''CREATE TABLE IF NOT EXISTS investigation_archive_entries(
                    archive_id TEXT NOT NULL,ordinal INTEGER NOT NULL,fragment INTEGER NOT NULL,payload BLOB NOT NULL,
                    PRIMARY KEY(archive_id,ordinal,fragment)
                ) WITHOUT ROWID''')
        except sqlite3.Error as error:
            # On a full or read-only disk saved work is still listed; a change then reports the disk.
            if storage_errors.classify(error, owner.DATA) is None:
                raise
        return result
    def clear_archived_results(fresh=False):
        # The archive has committed. Cache cleanup must not report it as a failed archive.
        try:
            clear_results(owner, providers=fresh)
        except Exception:
            app.logger.exception('Could not clear investigation caches after cleanup')
    def idle():
        if any(t.get('status') in ('running', 'paused', 'queued') for t in owner.tasks.values()):
            raise ValueError('Wait for background work to finish before managing investigations')
        if getattr(owner, 'lab_jobs_active', lambda: False)():
            raise ValueError('Wait for MusicBrainz lookups to finish or stop them first')
    def inventory(allow_active=False, *, fingerprint=False):
        result = []
        saved = store()
        with saved.connection(timeout=ARCHIVE_DB_TIMEOUT) as db:
            for kind, (table, _) in TABLES.items():
                for r in db.execute('SELECT * FROM ' + table):
                    row = dict(r)
                    identity = row['id']
                    refs = []
                    if fingerprint and kind == 'reports':
                        refs = [str(s) for s in json.loads(row['sources'])]
                    if fingerprint and kind == 'snapshots' and str(row.get('scope_key')).startswith('cleanup:'):
                        lineage = json.loads(unpack(row['payload'])).get('cleanup_lineage', {})
                        refs = ['snapshot:' + lineage.get('parent_snapshot_id',''), 'reports:' + lineage.get('report_id','')]
                    if fingerprint and kind == 'batches':
                        refs = ['snapshot:' + row['snapshot_id']]
                    size, stamp = encoded_size(row, fingerprint)
                    result.append({'key': kind + ':' + identity, 'kind': kind, 'id': identity,
                                   'label': row.get('label') or row.get('kind') or 'MusicBrainz batch',
                                   'created': row['created'], 'bytes': size,
                                   'stamp': stamp, 'refs': refs,
                                   'blocked': 'Lookup is active' if row.get('status') in ('queued', 'running') else ''})
            plans = read_setting(db, 'journey_plans', {})
        for identity, p in plans.items():
            size, stamp = encoded_size(p, fingerprint)
            result.append({'key': 'journeys:' + identity, 'kind': 'journeys', 'id': identity,
                           'label': p['kind'] + ' journey', 'created': p.get('updated'), 'bytes': size,
                           'stamp': stamp,
                           'refs': [p.get('source', '')] + ['snapshot:' + p[f] for f in ('before_snapshot', 'after_snapshot') if p.get(f)] +
                                   ['reports:' + p[f]['id'] for f in ('report', 'comparison') if p.get(f)], 'blocked': ''})
        complete_captures = set()
        for kind, paths in [('captures', (owner.DATA / 'analyzers').glob('*/report.json')),
                            ('workspaces', owner.DATA.glob('*/state.json')),
                            ('discovery', (owner.DATA / 'discovery').glob('*.json')),
                            ('storage', (owner.DATA / 'storage').glob('*/summary.json'))]:
            for path in paths:
                identity = path.stem if kind == 'discovery' else path.parent.name
                if not ID.fullmatch(identity) or path.is_symlink() or path.parent.is_symlink() or path.parent.is_junction() or not path.resolve().is_relative_to(owner.DATA.resolve()):
                    continue
                try:
                    raw = path.read_bytes()
                    row = json.loads(raw)
                    if not isinstance(row, dict) or (kind == 'captures' and row.get('id') != identity):
                        continue
                    if kind == 'captures':
                        complete_captures.add(identity)
                    result.append({'key': kind + ':' + identity, 'kind': kind, 'id': identity,
                                   'label': row.get('name') or row.get('format') or kind,
                                   'created': row.get('created'), 'bytes': len(raw),
                                   'stamp': sha256(raw).hexdigest() if fingerprint else '',
                                   'refs': ['capture:'+row['source_report']] if fingerprint and kind=='storage' and row.get('source_report') else [],
                                   'blocked': 'Unload or switch this workspace first' if kind == 'workspaces' and identity == owner.active and not allow_active else ''})
                except (OSError, ValueError):
                    continue
        for folder in (owner.DATA/'analyzers').glob('*'):
            if not ID.fullmatch(folder.name) or not folder.is_dir() or folder.is_symlink() or folder.is_junction() or not folder.resolve().is_relative_to(owner.DATA.resolve()) or folder.name in complete_captures:continue
            stamps=[]
            try:
                for path in folder.iterdir():
                    if path.is_file() and not path.is_symlink():
                        stat=path.stat()
                        stamps.append((path.name,stat.st_size,stat.st_mtime_ns))
            except OSError:
                # An inaccessible or concurrently removed folder must not fail the list.
                continue
            result.append({'key':'captures:'+folder.name,'kind':'captures','id':folder.name,'label':'Incomplete source analysis',
                           'created':None,'bytes':sum(r[1] for r in stamps),
                           'stamp':sha256(encoded(sorted(stamps)).encode()).hexdigest() if fingerprint else '', 'refs':[],'blocked':''})
        for folder in owner.DATA.glob('*'):
            if not ID.fullmatch(folder.name) or folder.name in owner.sessions:
                continue
            stamps = incomplete_stamps(folder)
            if stamps is not None:
                result.append({'key':'incomplete-imports:'+folder.name,'kind':'incomplete-imports','id':folder.name,
                               'label':'Incomplete import','created':None,'bytes':sum(r[1] for r in stamps),
                               'stamp':sha256(encoded(stamps).encode()).hexdigest() if fingerprint else '',
                               'refs':[],'blocked':''})
        return sorted(result, key=lambda r: (str(r.get('created') or ''), r['key']), reverse=True)
    def plan(keys,fresh=False):
        if not isinstance(keys, list) or (not keys and not fresh) or any(not isinstance(k, str) for k in keys):
            raise ValueError('Select saved investigations to archive')
        selected = set(keys)
        items = inventory(allow_active=fresh, fingerprint=True)
        if fresh:selected={r['key'] for r in items}
        if selected - {r['key'] for r in items}:
            raise ValueError('Selection changed; refresh the saved investigations')
        chosen = [r for r in items if r['key'] in selected]
        references = set()
        for r in chosen:
            references.add(r['key'])
            if r['kind'] == 'snapshots':
                references.update(('snapshot:' + r['id'], r['id']))
            elif r['kind'] == 'captures':
                references.add('capture:' + r['id'])
            elif r['kind'] == 'workspaces':
                references.add('session:' + r['id'])
        blockers = [{'key': r['key'], 'reason': r['blocked']} for r in chosen if r['blocked']]
        blockers += [{'key': r['key'], 'reason': 'This retained item references a selected investigation; select it too or keep its source'}
                     for r in items if r['key'] not in selected and references.intersection(r['refs'])]
        # Native snapshots are self-contained and do not depend on their analyzer folder.
        fingerprint = sha256(encoded({'items': chosen, 'blockers': blockers, 'fresh': fresh,
                                      'active': owner.active if fresh else None}).encode())
        if fresh:
            with store().connection(timeout=ARCHIVE_DB_TIMEOUT) as db:
                for table in ('overrides', 'override_history'):
                    fingerprint.update(table.encode())
                    for row in db.execute('SELECT * FROM ' + table + ' ORDER BY rowid'):
                        fingerprint.update(b'\n')
                        fingerprint.update(encoded(dict(row)).encode())
        return chosen, blockers, fingerprint.hexdigest()
    def body():
        b = request.get_json(silent=True)
        if not isinstance(b, dict):
            raise ValueError('Supply a JSON object')
        return b
    def ordinary_path(path):
        root=owner.DATA.resolve()
        if not path.resolve().is_relative_to(root):raise ValueError('Investigation path is outside the data folder')
        for candidate in (path,*path.parents):
            if candidate==owner.DATA:break
            if candidate.is_symlink() or candidate.is_junction():raise ValueError('Investigation folders must not be linked')

    def file_location(kind, identity):
        if not ID.fullmatch(identity) or kind not in ('captures', 'workspaces','discovery','storage','incomplete-imports'):
            raise ValueError('Invalid archived investigation')
        if kind=='discovery':return owner.DATA/'discovery'/(identity+'.json')
        if kind=='storage':return owner.DATA/'storage'/identity
        if kind=='incomplete-imports':return owner.DATA/identity
        return owner.DATA / 'analyzers' / identity if kind == 'captures' else owner.DATA / identity / 'state.json'

    @app.get('/api/investigations')
    def info():
        with gate:
            items = inventory()
            with store().connection(timeout=ARCHIVE_DB_TIMEOUT) as db:
                archived = db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='investigation_archives'").fetchone()
                archives = [dict(row) for row in db.execute(
                    f'SELECT id,created,{ARCHIVE_COUNT} AS items FROM investigation_archives ORDER BY created DESC')] if archived else []
            return jsonify(items=[{k: v for k, v in r.items() if k not in ('stamp', 'refs')} for r in items], archives=archives)

    @app.post('/api/investigations/preview')
    def preview():
        with gate:
            idle()
            b=body();fresh=b.get('fresh') is True
            chosen, blockers, token = plan(b.get('keys',[]),fresh)
            return jsonify(items=[{k: r[k] for k in ('key', 'label', 'kind')} for r in chosen], blockers=blockers, token=token,
                           fresh=fresh,note=('Start fresh: archive all current investigations, clear staged metadata edits and detach loaded workspaces. Appearance settings are kept. ' if fresh else '')+'Move selected saved work out of active menus. Restore is available here. Original libraries, music, uploaded inputs and export files are preserved. Archiving does not reclaim disk space.')

    @app.post('/api/investigations/archive')
    def archive():
        with gate, owner.lock:
            idle()
            b = body()
            fresh=b.get('fresh') is True
            chosen, blockers, token = plan(b.get('keys',[]),fresh)
            if blockers or b.get('token') != token:
                raise ValueError('Preview changed or has dependent items; review the selection again')
            identity = uuid4().hex
            folder = owner.DATA / 'archived-investigations' / identity
            ordinary_path(folder)
            saved = store()
            with ExitStack() as rollback:
                with saved.connection(timeout=ARCHIVE_DB_TIMEOUT) as db:
                    db.execute('BEGIN IMMEDIATE')
                    writer = ArchiveWriter(db, identity)
                    folder.mkdir(parents=True)
                    rollback.callback(remove_empty_archive, folder)
                    for r in chosen:
                        if r['kind'] in ('captures', 'workspaces', 'discovery', 'storage', 'incomplete-imports'):
                            src = file_location(r['kind'], r['id'])
                            ordinary_path(src)
                            if r['kind'] == 'incomplete-imports' and incomplete_stamps(src) is None:
                                raise ValueError('The incomplete import changed; review the selection again')
                            dst = folder / r['kind'] / r['id']
                            dst.parent.mkdir(parents=True, exist_ok=True)
                            src.rename(dst)
                            rollback.callback(dst.rename, src)
                            writer.add('file', r['kind'], r['id'])
                    cleanup_previews = db.execute("SELECT 1 FROM sqlite_schema WHERE name='collection_cleanup_previews'").fetchone()
                    report_facets = db.execute("SELECT 1 FROM sqlite_schema WHERE name='report_facets'").fetchone()
                    if fresh:
                        for table in ('overrides', 'override_history'):
                            writer.move_rows(table)
                    plans = read_setting(db, 'journey_plans', {})
                    for r in chosen:
                        kind, item = r['kind'], r['id']
                        if cleanup_previews and kind in ('reports','snapshots'):
                            db.execute('DELETE FROM collection_cleanup_previews WHERE parent=? OR report=? OR result_id=?', (item,item,item))
                        if kind in TABLES:
                            for table, field in [TABLES[kind], *RELATED.get(kind, [])]:
                                writer.move_rows(table, field, item)
                        if kind == 'reports' and report_facets:
                            # Facets are derived. They are not archived, so an earlier version can restore
                            # this archive; the next reading of a restored report computes them again.
                            db.execute('DELETE FROM report_facets WHERE report_id=?', (item,))
                        if kind == 'journeys':
                            writer.add('plan', item, plans.pop(item))
                        if kind in ('captures', 'snapshots'):
                            source = ('capture:' if kind == 'captures' else 'snapshot:') + item
                            writer.move_rows('duplicate_hash_evidence', 'source', source)
                            name = 'duplicate_reviews:' + source
                            old = db.execute('SELECT value FROM settings WHERE name=?', (name,)).fetchone()
                            if old:
                                writer.add('setting', name, old[0])
                                db.execute('DELETE FROM settings WHERE name=?', (name,))
                    db.execute('INSERT OR REPLACE INTO settings(name,value) VALUES (?,?)', ('journey_plans', encoded(plans)))
                    context = read_setting(db, 'collection_context', '')
                    if fresh or any(context == ('capture:' if r['kind'] == 'captures' else 'snapshot:') + r['id']
                                    for r in chosen if r['kind'] in ('captures', 'snapshots')):
                        db.execute('INSERT OR REPLACE INTO settings(name,value) VALUES (?,?)', ('collection_context', encoded('')))
                    manifest = {'format': ARCHIVE_FORMAT, 'count': len(chosen), 'entries': writer.entries}
                    db.execute('INSERT INTO investigation_archives(id,created,payload) VALUES (?,?,?)', (identity, now(), encoded(manifest)))
                rollback.pop_all()
            for r in chosen:
                if r['kind'] == 'workspaces':
                    owner.sessions.pop(r['id'], None)
            if fresh:
                owner.active = None
                owner.sessions.clear()
            clear_archived_results(fresh)
            return jsonify(archived=len(chosen), id=identity, fresh=fresh,source_writes=False)

    @app.post('/api/investigations/<identity>/restore')
    def restore(identity):
        if not ID.fullmatch(identity):
            raise ValueError('Choose a saved cleanup')
        with gate, owner.lock:
            idle()
            saved = store()
            with ExitStack() as rollback, saved.connection(timeout=ARCHIVE_DB_TIMEOUT) as db:
                db.execute('BEGIN IMMEDIATE')
                row = db.execute('SELECT payload FROM investigation_archives WHERE id=?', (identity,)).fetchone()
                if not row:
                    raise ValueError('Cleanup not found')
                manifest = json.loads(row[0])
                if manifest.get('format', ARCHIVE_FORMAT) != ARCHIVE_FORMAT:
                    raise ValueError('This archive needs a compatible application version')
                restored = manifest['count'] if 'format' in manifest else len(manifest['items'])
                plans = read_setting(db, 'journey_plans', {})
                schemas = {}
                for section, key, value in archive_entries(db, identity, manifest):
                    if section == 'file':
                        dst = file_location(key, value)
                        src = owner.DATA / 'archived-investigations' / identity / key / value
                        ordinary_path(src)
                        ordinary_path(dst)
                        if key == 'incomplete-imports' and incomplete_stamps(src) is None:
                            raise ValueError('The incomplete import archive changed')
                        if dst.exists():
                            raise ValueError('An investigation already exists at the restore destination')
                        dst.parent.mkdir(parents=True, exist_ok=True)
                        src.rename(dst)
                        rollback.callback(dst.rename, src)
                    elif section == 'table':
                        restore_row(db, schemas, key, value)
                    elif section == 'setting':
                        db.execute('INSERT INTO settings(name,value) VALUES (?,?)', (key, value))
                    elif section == 'plan':
                        if key in plans:
                            raise ValueError('A journey with this identity already exists')
                        plans[key] = value
                    else:
                        raise ValueError('Invalid archived investigation')
                db.execute('INSERT OR REPLACE INTO settings(name,value) VALUES (?,?)', ('journey_plans', encoded(plans)))
                delete_archive(db, identity)
                # Commit before removing rollback callbacks, including file moves.
                db.commit()
                rollback.pop_all()
            clear_archived_results()
            return jsonify(restored=restored, source_writes=False)


    def purge_plan(identities):
        if not isinstance(identities,list) or not identities or any(not isinstance(v,str) or not ID.fullmatch(v) for v in identities):
            raise ValueError('Choose archived investigations to delete')
        records=[]
        with store().connection(timeout=ARCHIVE_DB_TIMEOUT) as db:
            for identity in sorted(set(identities)):
                row = db.execute(f'SELECT rowid,created,{ARCHIVE_COUNT} AS items '
                                 'FROM investigation_archives WHERE id=?', (identity,)).fetchone()
                if row is None:raise ValueError('Archive selection changed; refresh the preview')
                records.append({'id': identity, 'created': row['created'], 'items': row['items'],
                                'digest': archive_digest(db, row['rowid'])})
        return records,sha256(encoded(records).encode()).hexdigest()

    @app.post('/api/investigations/purge-preview')
    def purge_preview():
        with gate:
            idle();records,token=purge_plan(body().get('ids'))
            return jsonify(archives=[{k:v for k,v in row.items() if k!='digest'} for row in records],token=token)

    @app.post('/api/investigations/purge')
    def purge():
        with gate,owner.lock:
            idle();b=body();records,token=purge_plan(b.get('ids'))
            if b.get('token')!=token or b.get('confirmed') is not True:raise ValueError('Review and confirm permanent archive deletion')
            base=owner.DATA/'archived-investigations'
            ordinary_path(base)
            if base.is_symlink() or base.is_junction():raise ValueError('The archive folder must not be linked')
            for row in records:
                folder=base/row['id']
                if folder.is_symlink() or folder.is_junction():raise ValueError('An archive folder must not be linked')
            for row in records:
                folder=base/row['id']
                with store().connection(timeout=ARCHIVE_DB_TIMEOUT) as db:
                    db.execute('BEGIN IMMEDIATE')
                    # Only this app-owned archive is removed; no source paths from its payload are followed.
                    if folder.exists():shutil.rmtree(folder)
                    delete_archive(db, row['id'])
            clear_archived_results()
            return jsonify(deleted=len(records),source_writes=False)

    @app.get('/api/investigations/cache')
    def cache_info():
        with cache_connection(owner) as db:
            results=db.execute('SELECT count(*),coalesce(sum(length(CAST(payload AS BLOB))),0) FROM result_cache').fetchone()
            provider=db.execute('SELECT count(*) FROM mb_cache').fetchone()[0]
        return jsonify(results=results[0],bytes=results[1],provider_entries=provider)

    @app.post('/api/investigations/cache/clear')
    def cache_clear():
        with gate,owner.lock:
            idle();clear_results(owner,providers=True)
            return jsonify(cleared=True,source_writes=False)

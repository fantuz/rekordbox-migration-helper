"""Journey orchestration over existing captures, inventories and sidecar reports."""
from collections import OrderedDict
from copy import deepcopy
import json
import stored_json
import re
from threading import RLock

from flask import jsonify, request

from analysis_audit import audit_assets
from collection_sources import capture_files, capture_label
from journeys import STEPS, context, integrity, new_plan, update_plan
from journey_templates import TEMPLATES
from journey_integrity import backup_confirmation, captured_counts, file_evidence, latest_report
from library_preparation import latest_snapshot
from library_checks import compare_snapshots
from research_capture import capture_workspace
from workbench_store import Store, now
from result_cache import cached_collection, file_stamp
from onetagger_catalog_ids import catalog_id_revision, catalog_ids_for_tracks


# Contexts kept per process; each is a few hundred bytes.
CONTEXTS = 32


def register(owner):
    app = owner.app
    mutation_lock = RLock()
    contexts = OrderedDict()
    context_lock = RLock()
    def store():
        return Store(owner.DATA / 'workbench-sidecar.sqlite3')
    def plans():
        return store().setting('journey_plans', {})
    def save(plan):
        with mutation_lock:
            values = plans()
            values[plan['id']] = plan
            store().set_setting('journey_plans', values)
        return plan
    def plan(identity):
        result = plans().get(identity)
        if result is None:
            raise ValueError('Journey not found')
        return result
    def resolve(source):
        from collection_sources import resolve as resolve_collection
        return resolve_collection(owner, source)
    def stamp(source, saved):
        """Identify the saved evidence behind a source cheaply; None when it cannot be identified."""
        try:
            if isinstance(source, str) and source.startswith('snapshot:'):
                with saved.connection() as db:
                    row = db.execute('SELECT digest FROM snapshots WHERE id=?', (source[9:],)).fetchone()
                return ('snapshot', row['digest']) if row and row['digest'] else None
            if isinstance(source, str) and re.fullmatch(r'capture:[a-f0-9]{32}', source):
                files = capture_files(owner, source)
                marks = tuple(file_stamp(path) for path in files) if files else ()
                return ('capture',) + marks if marks and all(marks) else None
        except (OSError, ValueError):
            # Let the normal source reader report unavailable or changing evidence.
            pass
        return None
    def summary(source, saved):
        """The context of saved evidence, decoded once for as long as that evidence is unchanged.

        The header asks for this on most view changes, and decoding a snapshot
        costs time in proportion to the library. A snapshot is identified by
        its content digest and a capture by the size, time and identity of
        its two files.
        """
        key = (str(owner.DATA), source)
        mark = stamp(source, saved)
        if mark is not None:
            with context_lock:
                kept = contexts.get(key)
                if kept and kept[0] == mark:
                    contexts.move_to_end(key)
                    return deepcopy(kept[1])
        result = context(resolve(source), source=source)
        # Keep the result only if the evidence was the same before and after the read.
        if mark is not None and stamp(source, saved) == mark:
            with context_lock:
                contexts[key] = (mark, deepcopy(result))
                contexts.move_to_end(key)
                while len(contexts) > CONTEXTS:
                    contexts.popitem(last=False)
        return result
    def describe(source, saved):
        if source == 'workspace':
            # The global header must not rebuild every cue/track row per refresh.
            session = owner.current()
            snapshot = {'tracks': session['catalog'].tracks, 'scope_key': 'session:' + session['id'],
                        'label': session['name'], 'scope': 'all', 'source_kind': 'Loaded XML + ZIP',
                        'capabilities': {'cue_positions': True}}
            result = context(snapshot, source=source)
        else:
            result = summary(source, saved)
        # Working edits change without the evidence changing, so they are counted each time.
        with saved.connection() as db:
            result['working_override_fields'] = db.execute(
                'SELECT count(*) FROM overrides WHERE scope_key=?', (result['scope_key'],)).fetchone()[0]
        return result
    def evidence(snapshot):
        capture = str(snapshot.get('source_capture') or '')
        scope = snapshot.get('scope_key', '')
        if scope.startswith('capture:'):
            capture = scope[8:]
        if re.fullmatch('[a-f0-9]{32}', capture):
            path = owner.DATA / 'analyzers' / capture / 'report.json'
            if path.is_file():
                return json.loads(path.read_text(encoding='utf-8'))
        return None
    def body():
        result = request.get_json(silent=True)
        if not isinstance(result, dict):
            raise ValueError('Supply a JSON object')
        return result

    @app.get('/api/journeys')
    def journey_info():
        saved = store()
        sources = [{**row, 'id': 'snapshot:' + row['id']} for row in saved.snapshots()]
        captures = []
        for path in (owner.DATA / 'analyzers').glob('*/report.json'):
            if not re.fullmatch('[a-f0-9]{32}', path.parent.name) or not stored_json.find(path.parent, 'metadata.json'):
                continue
            try:
                r = json.loads(path.read_text(encoding='utf-8'))
                captures.append({'id': 'capture:' + path.parent.name, 'label': capture_label(r),
                                 'created': r.get('created'), 'source_kind': 'Source analyzer capture'})
            except (OSError, ValueError):
                continue
        sources.extend(sorted(captures, key=lambda row: str(row.get('created') or ''), reverse=True)[:20])
        if owner.active in owner.sessions:
            session = owner.sessions[owner.active]
            sources.insert(0, {'id': 'workspace', 'label': session['name'], 'source_kind': 'Loaded XML + ZIP', 'created': None})
        selected = saved.setting('collection_context', '')
        saved_plans = saved.setting('journey_plans', {})
        referenced = {selected} if isinstance(selected, str) else set()
        for saved_plan in saved_plans.values():
            referenced.update('snapshot:' + saved_plan[field] for field in ('before_snapshot', 'after_snapshot') if saved_plan.get(field))
            if isinstance(saved_plan.get('source'), str):
                referenced.add(saved_plan['source'])
        present = {row['id'] for row in sources}
        for reference in sorted(referenced - present):
            if not reference.startswith('snapshot:'):
                continue
            try:
                snapshot = saved.snapshot(reference[9:])
                sources.append({'id': reference, 'label': snapshot.get('label', 'Library snapshot'),
                                'created': snapshot.get('captured'), 'source_kind': snapshot.get('source_kind')})
            except ValueError:
                pass
        if selected not in {row['id'] for row in sources}:
            selected = sources[0]['id'] if sources else ''
        return jsonify(sources=sources, selected=selected, context=describe(selected, saved) if selected else None,
                       plans=sorted(saved_plans.values(), key=lambda row: row['updated'], reverse=True),
                       templates=TEMPLATES,steps=[{'id': key, 'title': title, 'view': view} for key, title, view in STEPS])

    def checklist_signature():
        source = request.args.get('source', '')
        saved = store()
        scope = source
        if source.startswith('snapshot:'):
            with saved.connection() as db:
                row = db.execute('SELECT scope_key FROM snapshots WHERE id=?', (source[9:],)).fetchone()
            scope = row['scope_key'] if row else ''
        return [catalog_id_revision(saved, scope), saved.setting('duplicate_roots:' + source, [])]

    @cached_collection(owner, vary=checklist_signature)
    def checklist_counts():
        source = request.args.get('source', '')
        snapshot = resolve(source)
        scope = snapshot['scope_key']
        if request.args.get('scope') and request.args['scope'] != scope:
            raise ValueError('This workspace is no longer loaded')
        saved = store()
        roots = saved.setting('duplicate_roots:' + source, [])
        catalog = catalog_ids_for_tracks(saved, scope)
        return jsonify(context=context(snapshot, source=source), checked_at=now(),
                       **captured_counts(snapshot, catalog, roots, evidence(snapshot) or {}))

    @app.get('/api/journeys/integrity-checklist')
    def integrity_checklist():
        value = checklist_counts().get_json()
        selected = value['context']
        source, scope = selected['source'], selected['scope_key']
        saved = store()
        snapshot_id = selected['snapshot']
        value['files'] = file_evidence(owner, saved, source, scope, selected['tracks'])
        prepared = (latest_snapshot(saved, scope) or {}) if not snapshot_id else {}
        value['prepared_snapshot'] = snapshot_id or prepared.get('id')
        value['prepared_label'] = selected['label'] if snapshot_id else prepared.get('label')
        value['prepared_at'] = selected['saved_at'] if snapshot_id else prepared.get('created')
        value['backup'] = {
            'confirmed_at': backup_confirmation(saved.setting('journey_plans', {}).values(), source),
            'report': latest_report(saved, snapshot_id, 'backup'),
        }
        value['readiness'] = latest_report(saved, snapshot_id, 'readiness')
        response = jsonify(value)
        response.headers['Cache-Control'] = 'no-store'
        return response

    @app.post('/api/journeys/context')
    def select_context():
        source = body().get('source', '')
        saved = store()
        result = describe(source, saved)
        saved.set_setting('collection_context', source)
        return jsonify(result)

    @app.post('/api/journeys')
    def create_journey():
        b = body()
        source = b.get('source', '')
        if source:
            resolve(source)
        return jsonify(save(new_plan(b.get('kind'), source)))

    @app.post('/api/journeys/<identity>')
    def change_journey(identity):
        with mutation_lock:
            return jsonify(save(update_plan(plan(identity), body(), store().snapshot)))

    @app.post('/api/journeys/<identity>/check')
    def check_journey(identity):
        p = deepcopy(plan(identity))
        b = body()
        source = b.get('source') or p['source']
        snapshot = resolve(source)
        source_report = evidence(snapshot)
        paths = b.get('asset_paths') or []
        if not isinstance(paths, list) or len(paths) > 20 or any(not isinstance(path, str) for path in paths):
            raise ValueError('Choose up to twenty analysis folders or backup ZIPs')
        depth = b.get('depth', 'quick')
        if depth not in ('quick', 'deep'):
            raise ValueError('Choose quick or deep integrity scope')
        if depth == 'quick' and paths:
            raise ValueError('Choose deep scope to inventory selected asset locations')
        scope = snapshot.get('scope_key')
        session = owner.sessions.get(owner.active)
        inventory = deepcopy(session.get('inventory')) if session and scope == 'session:' + session['id'] else None
        def work(progress):
            progress(5, 'Checking captured library evidence')
            assets = audit_assets(snapshot, paths, progress, b.get('verify_assets') is True)[0] if depth == 'deep' and paths else None
            summary, rows = integrity(snapshot, source_report, inventory, assets, depth)
            sources = [snapshot['id']] if snapshot.get('id') else [scope]
            report = store().save_report('integrity journey', sources, summary, rows)
            with mutation_lock:
                latest = plan(identity)
                latest.update(report=report, source=source, updated=now())
                save(latest)
            progress(100, 'Integrity report saved')
            return report
        return jsonify(job=owner.launch(work, 'Checking captured library evidence'))

    @app.post('/api/journeys/<identity>/compare')
    def compare_destination(identity):
        p = deepcopy(plan(identity))
        if not p.get('before_snapshot') or not p.get('after_snapshot') or p['before_snapshot'] == p['after_snapshot']:
            raise ValueError('Choose two different saved source and destination snapshots')
        before, after = store().snapshot(p['before_snapshot']), store().snapshot(p['after_snapshot'])
        def work(progress):
            progress(10, 'Comparing captured source and destination metadata')
            summary, rows = compare_snapshots(before, after)
            report = store().save_report('migration comparison', [before['id'], after['id']], summary, rows)
            with mutation_lock:
                latest = plan(identity)
                if (latest['before_snapshot'], latest['after_snapshot']) == (before['id'], after['id']):
                    latest.update(comparison=report, updated=now())
                    save(latest)
            progress(100, 'Destination comparison saved; review unmatched and changed items')
            return report
        return jsonify(job=owner.launch(work, 'Comparing source and destination snapshots'))

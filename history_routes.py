"""Routes for the Library history view and the History section of track details (design 2026-12-13)."""

from datetime import timedelta
import json
import re
from threading import Lock

from flask import jsonify, request

import history_batches
import history_cloud
import history_plan
import history_store
from library_history import parse_time
from user_message import UserMessage
from workbench_store import Store

RANGES = {
    'day': (timedelta(days=1), 900),
    'week': (timedelta(days=7), 3 * 3600),
    'month': (timedelta(days=31), 86400),
    'all': (None, 86400),
}
KINDS = (
    'removed_local',
    'removed_cloud',
    'playlist_created',
    'playlist_deleted',
    'playlist_rebuilt',
    'temporary_playlist',
)
LABELS = ('here', 'elsewhere', 'unknown')
BATCH_PAGE, ENTRY_PAGE = 50, 200
NO_HISTORY = 'This capture has no Library history. Capture the library again with Library Workbench 1.7 or later.'


def _read_json(path):
    if not path.is_file() or path.is_symlink():
        return None
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None


def register(owner):
    app = owner.app
    loaded = {}
    guard = Lock()

    def store():
        return Store(owner.DATA / 'workbench-sidecar.sqlite3')

    def folder_for(source):
        source = str(source or '')
        if re.fullmatch(r'capture:[0-9a-f]{32}', source):
            folder = owner.DATA / 'analyzers' / source[8:]
        elif re.fullmatch(r'history:[0-9a-f]{16}', source):
            library = owner.DATA / 'history' / source[8:]
            captures = (
                [path for path in library.glob('auto-*') if path.is_dir() and not path.is_symlink()]
                if library.is_dir()
                else []
            )
            if not captures:
                raise ValueError('This library has no automatic capture yet.')
            folder = max(captures, key=lambda path: path.stat().st_mtime)
        else:
            raise ValueError('Choose a saved source capture or a library with automatic captures.')
        if folder.is_symlink() or not (folder / 'history.json').is_file():
            raise ValueError(NO_HISTORY)
        return folder

    def clear_loaded():
        with guard:
            loaded.clear()

    # Frees the kept captures when memory runs short or the result caches are cleared (#282).
    owner.clear_history_cache = clear_loaded

    def load(source):
        """history.json, the capture's tracks and its batches, kept for the newest two captures asked for."""
        folder = folder_for(source)
        stamp = (folder / 'history.json').stat().st_mtime_ns
        with guard:
            cached = loaded.get(str(folder))
            if cached and cached['stamp'] == stamp:
                return cached
        history = _read_json(folder / 'history.json')
        if not history:
            raise ValueError(NO_HISTORY)
        metadata = _read_json(folder / 'metadata.json') or {}
        tracks = metadata.get('tracks', [])
        index = history_batches.CopyIndex(tracks)
        value = {
            'stamp': stamp,
            'folder': folder,
            'history': history,
            'tracks': {str(track.get('id')): track for track in tracks},
            'index': index,
            'removed': {entry['id']: entry for entry in history.get('removed', [])},
            'batches': history_batches.batches(history, tracks),
        }
        with guard:
            loaded[str(folder)] = value
            while len(loaded) > 2:
                loaded.pop(next(iter(loaded)))
        return value

    def settings():
        saved = store()
        return {
            'auto_capture': bool(saved.setting('history_auto_capture', True)),
            'library_folder': str(saved.setting('history_library_folder', '') or ''),
        }

    def paused():
        """The watcher's last free-space check, when it found the disk low or unreadable."""
        space = getattr(getattr(owner, 'HISTORY_WATCHER', None), 'space', None)
        if not isinstance(space, dict) or space.get('state') not in ('low', 'unknown'):
            return None
        return {key: space.get(key) for key in ('state', 'free_ratio', 'largest_user_items')}

    def listed(value, allowed):
        chosen = [item for item in str(value or '').split(',') if item]
        unknown = [item for item in chosen if item not in allowed]
        if unknown:
            raise UserMessage('Unknown filter: {filters}', filters=', '.join(unknown))
        return set(chosen) or set(allowed)

    def batch_of(value, batch_id):
        for batch in value['batches']:
            if batch['id'] == batch_id:
                return batch
        raise ValueError('That batch is not in this capture.')

    def entry_row(value, identity):
        entry = value['removed'].get(identity)
        copies = value['index'].find(entry) if entry else []
        return {
            'id': identity,
            'title': entry.get('title') if entry else None,
            'artist': entry.get('artist') if entry else None,
            'path': entry.get('folder_path') if entry else None,
            'service': entry.get('service') if entry else None,
            'updated_at': entry.get('updated_at') if entry else None,
            'label': entry.get('label') if entry else None,
            'reason': entry.get('reason') if entry else None,
            'copies': [copy_row(value, copy) for copy in copies],
        }

    def copy_row(value, identity):
        track = value['tracks'].get(identity) or {}
        return {
            'id': identity,
            'title': track.get('title'),
            'artist': track.get('artist'),
            'path': track.get('current_path'),
            'service': (track.get('source_evidence') or {}).get('service'),
            'state': 'active' if track else 'unknown',
        }

    def captured_folders():
        """``{folder key: folder}`` recorded by saved captures of a modern database."""
        found = {}
        root = owner.DATA / 'analyzers'
        for report_file in sorted(root.glob('*/report.json')) if root.is_dir() else []:
            if not re.fullmatch(r'[0-9a-f]{32}', report_file.parent.name) or report_file.parent.is_symlink():
                continue
            report = _read_json(report_file) or {}
            if (
                report.get('format') == 'Modern desktop master.db'
                and isinstance(report.get('source'), str)
                and report['source']
            ):
                found.setdefault(history_store._folder_key(report['source']), report['source'])
        return found

    @app.get('/api/history/sources')
    def history_sources():
        sources = []
        root = owner.DATA / 'analyzers'
        for history_file in root.glob('*/history.json') if root.is_dir() else []:
            folder = history_file.parent
            if not re.fullmatch(r'[0-9a-f]{32}', folder.name) or folder.is_symlink():
                continue
            report = _read_json(folder / 'report.json') or {}
            sources.append(
                {
                    'source': 'capture:' + folder.name,
                    'kind': 'capture',
                    'folder': report.get('source'),
                    'created': report.get('created'),
                }
            )
        automatic = owner.DATA / 'history'
        for library in automatic.iterdir() if automatic.is_dir() else []:
            if re.fullmatch(r'[0-9a-f]{16}', library.name) and any(library.glob('auto-*/history.json')):
                newest = max(library.glob('auto-*/history.json'), key=lambda path: path.stat().st_mtime)
                history = _read_json(newest) or {}
                sources.append(
                    {
                        'source': 'history:' + library.name,
                        'kind': 'automatic',
                        'folder': (history.get('library') or {}).get('folder'),
                        'created': history.get('captured_at'),
                    }
                )
        sources.sort(key=lambda row: str(row.get('created') or ''), reverse=True)
        return jsonify(sources=sources, folders=sorted(captured_folders().values(), key=str.casefold))

    @app.get('/api/history')
    def history_summary():
        value = load(request.args.get('source'))
        history = value['history']
        window, bucket_seconds = RANGES.get(request.args.get('range', 'all'), (None, None))
        if bucket_seconds is None:
            raise ValueError('Choose a range of day, week, month or all.')
        kinds, where = listed(request.args.get('kinds'), KINDS), listed(request.args.get('where'), LABELS)
        captured = parse_time(history.get('captured_at'))
        since = captured - window if window and captured else None
        chosen = [
            batch
            for batch in value['batches']
            if batch['kind'] in kinds
            and batch['label'] in where
            and (since is None or parse_time(batch['end']) >= since)
        ]
        if window is None and chosen:
            span = (captured - parse_time(chosen[0]['start'])).total_seconds() if captured else 0
            bucket_seconds = 86400 if span <= 400 * 86400 else 7 * 86400
        timeline = {}
        for batch in chosen:
            moment = parse_time(batch['start']).timestamp()
            bucket = int(moment // bucket_seconds * bucket_seconds)
            point = (bucket, batch['kind'], batch['label'])
            timeline[point] = timeline.get(point, 0) + batch['count']
        key = history['library']['key']
        saved = store()
        captures = history_store.captures(saved, key)
        automatic = [row for row in captures if row['automatic']]
        journal = {}
        for event in history_store.events(saved, key, since=since.isoformat() if since else None, limit=20000):
            moment = parse_time(event['start_at'] or event['end_at'])
            if moment is None:
                continue
            bucket = int(moment.timestamp() // bucket_seconds * bucket_seconds)
            point = (bucket, event['kind'] if event['kind'] != 'changed' else 'changed:' + str(event['field']))
            journal[point] = journal.get(point, 0) + 1
        page = max(int(request.args.get('page', 0) or 0), 0)
        newest_first = list(reversed(chosen))
        return jsonify(
            source=request.args.get('source'),
            library=history['library'],
            captured_at=history.get('captured_at'),
            counters=history.get('counters'),
            backups=history.get('backups', []),
            journal_since=captures[0]['captured_at'] if captures else None,
            last_auto={'at': automatic[-1]['captured_at'], 'trigger': automatic[-1]['trigger']} if automatic else None,
            settings=settings(),
            range=request.args.get('range', 'all'),
            bucket_seconds=bucket_seconds,
            timeline=[
                {'bucket': bucket, 'kind': kind, 'label': label, 'count': count}
                for (bucket, kind, label), count in sorted(timeline.items())
            ],
            journal=[
                {'bucket': bucket, 'kind': kind, 'count': count} for (bucket, kind), count in sorted(journal.items())
            ],
            sessions=[
                {
                    'start': row.get('started_at'),
                    'end': row.get('ended_at'),
                    'start_source': row.get('start_source'),
                    'closed_before': row.get('closed_at'),
                }
                for row in history.get('sessions', [])
            ],
            size_series=history.get('size_series'),
            batches=newest_first[page * BATCH_PAGE : (page + 1) * BATCH_PAGE],
            batch_total=len(chosen),
            page=page,
            maintenance=history_store.maintenance(saved, 10),
            paused=paused(),
            messages=history.get('messages', []),
        )

    @app.get('/api/history/batch/<batch_id>')
    def history_batch(batch_id):
        value = load(request.args.get('source'))
        batch = batch_of(value, batch_id)
        offset = max(int(request.args.get('offset', 0) or 0), 0)
        identities = batch['entry_ids'][offset : offset + ENTRY_PAGE]
        if batch['kind'].startswith('removed_'):
            entries = [entry_row(value, identity) for identity in identities]
        else:
            playlists = {item['id']: item for item in value['history'].get('playlists', [])}
            rebuilds = {rebuild['name']: rebuild for rebuild in batch.get('rebuilds', [])}
            entries = [
                {
                    'id': identity,
                    'name': playlists.get(identity, {}).get('name'),
                    'label': playlists.get(identity, {}).get('label'),
                    'reason': playlists.get(identity, {}).get('reason'),
                    'rebuild': rebuilds.get(playlists.get(identity, {}).get('name')),
                }
                for identity in identities
            ]
        return jsonify(batch=batch, entries=entries, total=len(batch['entry_ids']), offset=offset)

    @app.get('/api/history/track/<track_id>')
    def history_track(track_id):
        value = load(request.args.get('source'))
        identity = str(track_id)
        track = value['tracks'].get(identity)
        removed = value['removed'].get(identity)
        if track is None and removed is None:
            raise ValueError('That entry is not in this capture.')
        source = removed or {}
        entry = {
            'id': identity,
            'title': (track or {}).get('title') or source.get('title'),
            'artist': (track or {}).get('artist') or source.get('artist'),
            'path': (track or {}).get('current_path') or source.get('folder_path'),
            'service': (track or {}).get('source_evidence', {}).get('service') if track else source.get('service'),
            'added_at': (track or {}).get('date_added') or source.get('created_at'),
            'device': source.get('device'),
        }
        playlists = []
        for item in value['history'].get('playlists', []):
            for row in item.get('rows', []):
                if row.get('content_id') == identity:
                    playlists.append(
                        {
                            'name': item.get('name'),
                            'playlist_deleted': item.get('deleted'),
                            'row_deleted': row.get('deleted'),
                            'added_at': row.get('created_at'),
                            'changed_at': row.get('updated_at'),
                            'label': item.get('label'),
                        }
                    )
        candidate = removed or {
            'id': identity,
            'title': entry['title'],
            'artist': entry['artist'],
            'size': (track or {}).get('size'),
            'length': (track or {}).get('duration'),
            'folder_path': entry['path'],
        }
        copies = [copy_row(value, copy) for copy in value['index'].find(candidate)]
        removal = (
            {key: removed.get(key) for key in ('updated_at', 'label', 'reason', 'service', 'folder_path', 'device')}
            if removed
            else None
        )
        journal = history_store.entry_events(store(), value['history']['library']['key'], identity)
        return jsonify(entry=entry, playlists=playlists, removal=removal, copies=copies, journal=journal)

    def planned_ids():
        upload = request.files.get('file')
        if upload is None:
            raise ValueError('Choose a plan file.')
        return history_plan.parse(upload.read(history_plan.MAX_PLAN_BYTES + 1), upload.filename)

    @app.post('/api/history/plan')
    def history_plan_check():
        value = load(request.form.get('source'))
        planned = planned_ids()
        batch_id = request.form.get('batch_id')
        done = set(batch_of(value, batch_id)['entry_ids']) if batch_id else set(value['removed'])
        copies = {
            identity: value['index'].find(value['removed'][identity])
            for identity in done
            if identity in value['removed']
        }
        result = history_plan.compare(planned, done, copies)
        result['guard'] = history_plan.guard(planned, value['tracks'].values())
        return jsonify(result)

    @app.post('/api/history/plan/xml')
    def history_plan_xml():
        value = load(request.form.get('source'))
        rows = history_plan.guard(planned_ids(), value['tracks'].values())['listable']
        if not rows:
            raise ValueError('No planned entry can be listed safely.')
        name = 'REMOVE guarded (' + str(len(rows)) + ')'
        response = app.response_class(history_plan.playlist_xml(name, rows), mimetype='application/xml')
        response.headers['Content-Disposition'] = 'attachment; filename="rekordbox-removal-guarded.xml"'
        return response

    @app.post('/api/history/dropbox')
    def history_dropbox():
        body = request.get_json(silent=True) or {}
        value = load(body.get('source'))
        batch_id = body.get('batch_id')
        identities = batch_of(value, batch_id)['entry_ids'] if batch_id else list(value['removed'])
        entries = [value['removed'][identity] for identity in identities if identity in value['removed']]
        job = owner.launch(
            lambda progress: {'states': history_cloud.dropbox_state(owner, entries, progress=progress)},
            'Checking Dropbox for removed files',
            read_only=True,
        )
        return jsonify(job=job)

    @app.get('/api/history/settings')
    def history_settings():
        return jsonify(settings())

    @app.post('/api/history/settings')
    def history_save_settings():
        body = request.get_json(silent=True) or {}
        saved = store()
        if 'auto_capture' in body:
            if not isinstance(body['auto_capture'], bool):
                raise ValueError('Automatic captures must be on or off.')
        chosen = ''
        if 'library_folder' in body:
            # Only a folder Workbench has already captured can be watched. The value saved is the
            # folder recorded in that capture's own report, never the text of the request.
            wanted = history_store._folder_key(str(body['library_folder'] or '').strip())
            if wanted:
                chosen = captured_folders().get(wanted)
                if chosen is None:
                    raise ValueError('Choose the folder of a saved source capture.')
        if 'auto_capture' in body:
            saved.set_setting('history_auto_capture', body['auto_capture'])
        if 'library_folder' in body:
            saved.set_setting('history_library_folder', chosen)
        return jsonify(settings())

"""Apply explicitly approved OneTagger copies to local audio with backups."""
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
from uuid import uuid4
from user_message import UserText

from flask import jsonify
from werkzeug.exceptions import Conflict, HTTPException

from data_folder import SIDECAR
from onetagger_cli import MAX_TRACKS
from onetagger_writeback import UnconfirmedReplacement, discard_staged, replace_audio
from platform_paths import linked_directory
from task_control import OperationCancelled
from workbench_store import encoded


def approved_scan(manifest, revision):
    scan = manifest.get('scan')
    if (not scan or scan.get('mode') != 'cli' or
            scan['generation'] != manifest['scan_generation'] or scan['review_revision'] != revision):
        raise Conflict('The OneTagger file review changed. Review the current copies before writing.')
    return scan


def backup_root(owner):
    return Path(owner.DATA).resolve()/'exports'/'onetagger-backups'


def _operations(root):
    try:
        if linked_directory(root) or not root.is_dir():
            return []
        return sorted(path for path in root.iterdir()
                      if re.fullmatch('[0-9a-f]{32}', path.name) and stat.S_ISDIR(path.lstat().st_mode))
    except OSError:
        return []


def _unconfirmed(report, operation, scan):
    """Backed-up originals that may have been replaced without a recorded result."""
    try:
        planned = json.loads((operation/'original-paths.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return []
    if not isinstance(planned, list):
        return []
    reviewed = {row.get('track_id'): row for row in (scan or {}).get('rows', []) if isinstance(row, dict)}
    recorded = {row.get('track_id') for row in report.get('rows', [])
                if row.get('status') in ('written', 'interrupted')}
    rows = []
    for entry in planned:
        if not isinstance(entry, dict) or entry.get('track_id') in recorded:
            continue
        name, original = entry.get('backup'), entry.get('original_path')
        if not isinstance(name, str) or not isinstance(original, str) or Path(name).name != name:
            continue
        try:
            if not stat.S_ISREG((operation/name).lstat().st_mode):
                continue
        except OSError:
            continue
        row = reviewed.get(entry.get('track_id'), {})
        try:
            info = os.lstat(original)
            current = [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns]
        except OSError:
            current = None
        if current is not None and current == row.get('file_stamp'):
            continue  # Still the reviewed original: it was not replaced.
        rows.append({'track_id': entry.get('track_id'), 'title': row.get('title'),
                     'status': 'interrupted', 'backup': name})
    return rows


def recover_writebacks(owner, store, record):
    """After a restart, clean up staged copies and mark unfinished write-backs as interrupted."""
    root = backup_root(owner)
    operations = _operations(root)
    for operation in operations:
        discard_staged(operation)
    if not (Path(owner.DATA)/SIDECAR).is_file():
        return
    saved = store()
    with owner.lock:
        with saved.connection() as db:
            names = [row[0] for row in db.execute(
                "SELECT name FROM settings WHERE name LIKE 'onetagger:%' AND value LIKE '%running%'")]
        for name in names:
            try:
                current = record(saved, name.split(':', 1)[1])
            except (ValueError, HTTPException):
                continue
            report = current.get('writeback')
            if not isinstance(report, dict) or report.get('status') != 'running':
                continue
            report['status'] = 'interrupted'
            report['rows'] = [row for row in report.get('rows', []) if isinstance(row, dict)]
            operation = root/str(report.get('operation'))
            if operation in operations:
                report['rows'] += _unconfirmed(report, operation, current.get('scan'))
            current['writeback'] = report
            saved.set_setting(name, current)


def register_writeback(owner, store, record, context, path_for, body, copy_path, cli_gate):
    def recover():
        # A write-back holds the gate while it runs; one recorded as running without it was stopped.
        if not cli_gate.acquire(blocking=False):
            return False
        try:
            recover_writebacks(owner, store, record)
        finally:
            cli_gate.release()
        return True

    try:
        recover()
    except (OSError, sqlite3.Error):
        pass  # Start-up continues; the next start tries again.
    owner.recover_onetagger_writebacks = recover

    @owner.app.post('/api/onetagger/<identity>/write', endpoint='onetagger_write_copies')
    def write_copies(identity):
        values = body()
        track_ids = values.get('track_ids')
        if (values.get('confirmed') is not True or not isinstance(track_ids, list) or
                not 1 <= len(track_ids) <= MAX_TRACKS or any(not isinstance(i, str) for i in track_ids) or
                len(set(track_ids)) != len(track_ids)):
            raise ValueError('Select and confirm the reviewed files to replace')
        saved = store()
        if not cli_gate.acquire(blocking=False):
            raise Conflict('A OneTagger enrichment or file write is already running')

        revision = values.get('review_revision')
        operation = uuid4().hex
        report = None

        def remember(state=None):
            with owner.lock:
                current = record(saved, identity)
                if current.get('scan_generation') == report['generation']:
                    if state is not None:
                        report['status'] = state
                    current['writeback'] = report
                    saved.set_setting('onetagger:'+identity, current)

        def finish(state):
            try:
                if report is not None and state != 'complete':
                    remember(state)
            finally:
                cli_gate.release()

        try:
            with owner.lock:
                manifest = record(saved, identity)
                scan = approved_scan(manifest, revision)
                _, mappings, tracks = context(saved, manifest)
                selected = {row['track_id']: row for row in manifest['tracks']}
                results = {row['track_id']: (index, row) for index, row in enumerate(scan['rows'])}
                candidates = {}
                for track_id in track_ids:
                    item = results.get(track_id)
                    if not item or not item[1].get('copy_file') or item[1].get('written_to_source'):
                        raise ValueError('Choose eligible files from this OneTagger review')
                    index, row = item
                    original = path_for(tracks[track_id], selected[track_id], mappings)
                    tagged = copy_path(manifest, scan['generation'], index)
                    candidates.setdefault(original, (track_id, row, tagged))
                generation = scan['generation']

            def work(progress):
                nonlocal revision, report
                progress(0, 'Preparing backups for reviewed OneTagger files')
                root = backup_root(owner)
                if linked_directory(root):
                    raise ValueError('Choose a Workbench data folder with an ordinary exports directory')
                root.mkdir(mode=0o700, parents=True, exist_ok=True)
                if sum(row['file_stamp'][2] for _, row, _ in candidates.values()) > shutil.disk_usage(root).free:
                    raise ValueError('Free space in the Workbench data folder for the OneTagger backups')
                backups = root/operation
                backups.mkdir(mode=0o700)
                planned = [(original, track_id, row, copy, 'audio-'+str(n+1)+original.suffix.lower())
                           for n, (original, (track_id, row, copy)) in enumerate(candidates.items())]
                with (backups/'original-paths.json').open('x', encoding='utf-8') as stream:
                    stream.write(encoded([{'backup': name, 'original_path': str(original), 'track_id': track_id}
                                          for original, track_id, _, _, name in planned]))

                report = {'operation': operation, 'generation': generation, 'status': 'running',
                          'backup_directory': str(backups), 'rows': [], 'written': 0, 'failed': 0}
                remember()
                for n, (original, track_id, row, tagged, backup_name) in enumerate(planned):
                    percent = 95*n/len(planned)

                    def checkpoint(percent=percent, n=n):
                        progress(percent, UserText('Writing reviewed OneTagger file {done} / {total}', done=n+1, total=len(planned)))

                    def publish(commit, track_id=track_id, original=original, row=row, backup_name=backup_name):
                        nonlocal revision
                        with owner.lock:
                            current = record(saved, identity)
                            live_scan = approved_scan(current, revision)
                            _, live_mappings, live_tracks = context(saved, current)
                            if path_for(live_tracks[track_id], selected[track_id], live_mappings) != original:
                                raise Conflict('The selected audio file moved. Create a new OneTagger selection.')
                            new_stamp = commit()
                            for live_row in live_scan['rows']:
                                if live_row.get('copy_file') == row['copy_file']:
                                    live_row['file_stamp'] = new_stamp
                                    live_row['written_to_source'] = True
                            live_scan.pop('review_revision')
                            revision = live_scan['review_revision'] = sha256(encoded(live_scan).encode()).hexdigest()
                            report['rows'].append({'track_id': track_id, 'title': row.get('title'),
                                                   'status': 'written', 'backup': backup_name})
                            report['written'] += 1
                            current['writeback'] = report
                            current['audio_files_modified'] = True
                            saved.set_setting('onetagger:'+identity, current)
                            return new_stamp

                    checkpoint()
                    try:
                        replace_audio(original, tagged, row['file_stamp'], row['copy_stamp'], backups/backup_name,
                                      checkpoint=checkpoint, publish=publish)
                    except OperationCancelled:
                        raise
                    except UnconfirmedReplacement as err:
                        report['rows'].append({'track_id': track_id, 'title': row.get('title'),
                                               'status': 'interrupted', 'backup': backup_name,
                                               'verification_failed': True, 'error': err.description})
                        report['failed'] += 1
                        remember()
                    except (OSError, ValueError, Conflict) as err:
                        message = 'Could not replace this local audio file' if isinstance(err, OSError) else str(err)
                        report['rows'].append({'track_id': track_id, 'title': row.get('title'),
                                               'status': 'failed', 'error': message})
                        report['failed'] += 1
                        remember()
                uncertain = any(item['status'] == 'interrupted' for item in report['rows'])
                remember('interrupted' if uncertain else 'complete')
                return {'id': identity, 'written': report['written'], 'failed': report['failed']}

            job = owner.launch(work, 'Writing reviewed OneTagger files', on_finished=finish, local_only=True)
        except BaseException:
            cli_gate.release()
            raise
        return jsonify(job=job, id=identity)

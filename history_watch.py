"""Automatic captures for Library history: at Workbench start and after rekordbox closes (design 2026-12-13).

The watcher reads only file sizes and modification times of the library folder. Captures go
through ``analyzer.analyze_folder``, which copies the database privately before reading it.
"""

from contextlib import nullcontext
from datetime import datetime, timezone
import json
import logging
from pathlib import Path
import shutil
import threading
import time
from uuid import uuid4

import history_journal
import history_maintenance
import history_store
import library_history
from analyzer import analyze_folder, source_stamps
from workbench_store import Store

logger = logging.getLogger('history_watch')

CAPTURE_TITLE = 'Capturing a read-only source-folder snapshot'
SPACE_EVERY = 3600
PRUNE_EVERY = 86400
FOLDER_CACHE = 600


def _stable(stamps):
    return {name: (stamp['bytes'], stamp['mtime_ns']) if stamp else None for name, stamp in stamps.items()}


def _backups(root):
    result = {}
    for path in library_history.backup_files(root):
        try:
            status = path.stat()
        except OSError:
            continue
        result[path.name] = (status.st_size, status.st_mtime)
    return result


class Watcher:
    def __init__(self, owner, clock=time.time, interval=60, quiet=300, disk_usage=shutil.disk_usage):
        self.owner, self.clock, self.interval, self.quiet, self.disk_usage = owner, clock, interval, quiet, disk_usage
        self.data = Path(owner.DATA)
        self.store = Store(self.data / 'workbench-sidecar.sqlite3')
        self.identity = 'watcher-' + uuid4().hex
        self.root = None
        self.stamps = self.backups = None
        self.changed_at = None
        self.pending = None
        self.awaiting_start = False
        self.unsaved_starts = []
        self.state = 'ok'
        self.space = None
        self.folder_checked = None
        self.default_folder = None
        self.thread = None
        self.stopping = threading.Event()

    # ---- which library ----

    def library_folder(self):
        chosen = self.store.setting('history_library_folder')
        if chosen:
            return Path(chosen)
        now = self.clock()
        if self.folder_checked is None or now - self.folder_checked >= FOLDER_CACHE:
            self.folder_checked = now
            self.default_folder = self._newest_manual_capture()
        return self.default_folder

    def _newest_manual_capture(self):
        newest = None
        root = self.data / 'analyzers'
        if not root.is_dir():
            return None
        for report in root.glob('*/report.json'):
            try:
                value = json.loads(report.read_text(encoding='utf-8'))
            except (OSError, ValueError):
                continue
            if value.get('format') != 'Modern desktop master.db' or not value.get('source'):
                continue
            if newest is None or str(value.get('created') or '') > str(newest.get('created') or ''):
                newest = value
        return Path(newest['source']) if newest else None

    def known_key(self, root):
        """The library key of the newest capture of ``root``, comparing resolved folders (macOS /var is /private/var)."""

        def same(value):
            try:
                return history_store._folder_key(str(Path(value).resolve()))
            except (OSError, RuntimeError, ValueError):
                return history_store._folder_key(str(value))

        wanted = same(root)
        history_store.ensure_tables(self.store)
        with self.store.connection() as db:
            rows = db.execute(
                'SELECT library_key,folder FROM history_captures WHERE folder IS NOT NULL ORDER BY captured_at DESC'
            ).fetchall()
        for key, folder in rows:
            if same(folder) == wanted:
                return key
        return None

    def lock_key(self, root):
        return self.known_key(root) or history_store.library_key(None, str(root))

    # ---- one check ----

    def _capture_job_running(self):
        tasks = getattr(self.owner, 'tasks', None) or {}
        return any(
            task.get('status') == 'running' and task.get('_title') == CAPTURE_TITLE for task in list(tasks.values())
        )

    def _record_start(self, root, changed):
        moments = []
        for name in changed:
            try:
                moments.append((root / name).stat().st_mtime)
            except OSError:
                pass
        moment = datetime.fromtimestamp(max(moments) if moments else time.time(), timezone.utc).isoformat()
        key = self.known_key(root)
        if key:
            history_store.save_session(self.store, key, moment, 'watcher')
        else:
            self.unsaved_starts.append(moment)
        self.awaiting_start = False

    def tick(self):
        """One check; returns the trigger of a capture it ran (``start`` or ``after_close``), or None."""
        if not self.store.setting('history_auto_capture', True):
            return None
        root = self.library_folder()
        if root is None or not root.is_dir() or root.is_symlink():
            return None
        if self.root != root:
            self.root, self.stamps, self.backups, self.pending = root, None, None, None
        now = self.clock()
        stamps = _stable(source_stamps(root))
        if not stamps.get('master.db'):
            return None
        backups = _backups(root)
        if self.stamps is None:
            self.stamps, self.backups, self.changed_at, self.pending = stamps, backups, now, 'start'
            latest_close = max((mtime for _size, mtime in backups.values()), default=None)
            database_time = max(stamp[1] for stamp in stamps.values() if stamp) / 1e9
            self.awaiting_start = latest_close is not None and database_time <= latest_close
            return None
        if backups != self.backups:
            new = {name: value for name, value in backups.items() if self.backups.get(name) != value}
            self.backups = backups
            if new:
                self.pending, self.changed_at, self.awaiting_start = 'after_close', now, True
                self.stamps = stamps
                return None
        if stamps != self.stamps:
            changed = [name for name in stamps if stamps[name] != self.stamps.get(name) and stamps[name]]
            self.stamps, self.changed_at = stamps, now
            if self.awaiting_start and changed:
                self._record_start(root, changed)
            return None
        if self.pending is None or now - self.changed_at < self.quiet:
            return None
        if self._capture_job_running():
            return None
        space = history_maintenance.ensure_space(self.owner, self.store, disk_usage=self.disk_usage)
        previous, (self.space, self.state) = self.state, (space, space['state'])
        if self.state == 'low':
            if previous != 'low':
                logger.info('Automatic Library history capture held: the data disk has less than 20% free space')
            return None
        trigger = self.pending
        return trigger if self._capture(root, trigger) else None

    # ---- the capture ----

    def _capture(self, root, trigger):
        lock = self.lock_key(root)
        if not history_store.acquire(self.store, lock, self.identity):
            return False
        identity = uuid4().hex
        output = self.data / 'history' / lock / ('auto-' + identity)
        temporary = getattr(self.owner, 'TEMPORARY', None)
        work = (
            temporary.folder('history', identity)
            if temporary is not None
            else self.data / 'history' / ('.work-' + identity)
        )
        try:
            known = self.known_key(root)
            if known:
                for moment in self.unsaved_starts:
                    history_store.save_session(self.store, known, moment, 'watcher')
                self.unsaved_starts = []
            started = time.monotonic()
            logger.info('Automatic Library history capture started (%s)', trigger)
            # Inside a temporary-files operation, so a shutdown waits for the capture instead of removing its copy.
            with temporary.operation() if temporary is not None else nullcontext():
                report = analyze_folder(
                    str(root),
                    output,
                    lambda *_: None,
                    snapshot_root=work,
                    history_store_path=self.data / 'workbench-sidecar.sqlite3',
                )
            if not report.get('history_available'):
                raise RuntimeError('the capture has no Library history')
            history = json.loads((output / 'history.json').read_text(encoding='utf-8'))
            key = history['library']['key']
            if key != lock:
                final = self.data / 'history' / key / output.name
                final.parent.mkdir(parents=True, exist_ok=True)
                output.rename(final)
                output = final
                try:
                    (self.data / 'history' / lock).rmdir()
                except OSError:
                    pass
            for moment in self.unsaved_starts:
                history_store.save_session(self.store, key, moment, 'watcher')
            self.unsaved_starts = []
            for previous in (self.data / 'history' / key).glob('auto-*'):
                if previous != output and previous.is_dir() and not previous.is_symlink():
                    shutil.rmtree(previous, ignore_errors=True)
            history_journal.after_capture(self.owner, output, trigger, automatic=True)
            logger.info(
                'Automatic Library history capture finished (%s) in %.1f s: %s tracks',
                trigger,
                time.monotonic() - started,
                ((report.get('database') or {}).get('counters') or {}).get('tracks', '?'),
            )
            self.pending = None
            return True
        except Exception as error:
            logger.warning('Automatic Library history capture skipped: %s', error)
            shutil.rmtree(output, ignore_errors=True)
            self.pending = None
            return False
        finally:
            shutil.rmtree(work, ignore_errors=True)
            history_store.release(self.store, lock, self.identity)

    # ---- the thread ----

    def run(self):
        last_space = last_prune = None
        while not self.stopping.is_set():
            now = self.clock()
            try:
                self.tick()
                if last_space is None or now - last_space >= SPACE_EVERY:
                    last_space = now
                    self.space = history_maintenance.ensure_space(self.owner, self.store, disk_usage=self.disk_usage)
                    self.state = self.space['state']
                if last_prune is None or now - last_prune >= PRUNE_EVERY:
                    last_prune = now
                    history_maintenance.prune(self.store, datetime.now(timezone.utc))
            except Exception as error:
                logger.warning('Library history check failed: %s', error)
            self.stopping.wait(self.interval)

    def start(self):
        if self.thread is None or not self.thread.is_alive():
            self.stopping.clear()
            self.thread = threading.Thread(target=self.run, name='library-history-watcher', daemon=True)
            self.thread.start()
        return self

    def stop(self):
        self.stopping.set()
        if self.thread is not None:
            self.thread.join(timeout=5)

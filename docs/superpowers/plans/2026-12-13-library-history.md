# Library History Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Show a rekordbox library's removals, playlist rebuilds and edits over time. Each batch is labelled here, elsewhere or unknown. Workbench keeps its own journal from automatic captures, holds a one-year rolling buffer, and cleans up when the disk runs low.

**Architecture:**
- Each source-folder capture of a modern `master.db` writes a compact `history.json` (approach A) next to its existing outputs. It is read from the private copy while that copy exists. Closing-backup facts are cached in the sidecar.
- A journal (approach B) compares consecutive captures of the same library.
- A watcher thread, started outside import time, takes automatic captures, enforces retention and the disk threshold.
- Routes serve paged, server-summarized data to a new SVG view and to the track-details panel.

**Tech Stack:** Python 3.13, Flask, sqlite3/sqlcipher3 (existing `research_capture.open_capture`), plain JS + SVG, `static/locales.json` (12 languages), unittest/pytest, Playwright browser checks.

**Spec:** `docs/superpowers/specs/2026-12-13-library-history-design.md`

## Global Constraints

- **Read-only.** Read only private copies. Never write `master.db` or a backup, and never open a file outside a private copy except to read its size and mtime.
- **No credentials.** Never select `agentCredentials`. Registry rows come only through `sync_state.REGISTRY_ROWS` and the two names `localUpdateCount` and `lastUpdateCount`.
- **Labels:** exactly `here`, `elsewhere`, `unknown`. Every `unknown` carries one of two reasons: `start_not_recorded` or `before_backups`.
- **Tolerance:** 120 seconds, used both for "before the start" and for "received live".
- **Watcher timing:** it checks once every 60 s. A capture needs 300 s of unchanged `master.db` and `master.db-wal` stamps.
- **Retention:** 365 days, rolling, applied to journal events, capture records, closing-backup facts, session records and the maintenance log.
- **Disk:** forced clean-up when free space on the disk holding `DATA` is below 20%. It runs in this order:
  1. temporary leftovers and expired caches;
  2. automatic captures other than the latest of each library;
  3. journal events, oldest first.

  It never deletes snapshots, manual captures or reports. If space is still below 20%, automatic captures pause and a warning names the five largest user items.
- **Automatic captures** go to `DATA/history/<library_key>/auto-<id>/`, outside `DATA/analyzers`, so they never appear as sources. Each new one replaces the previous one of the same library.
- **Batching:** a gap of 120 s, the same kind and the same label. A rebuild is a deleted playlist whose same-name replacement was created at most 30 minutes before the deletion.
- **Copy rules** (as in the clean-up): the same case-folded title and artist with length within ±1 s; or the same size and length; or the same file name once a trailing `(n)` is removed before the extension.
- **Repository conventions:**
  - every new Python file goes in `packaging/formatted-python.txt` and passes `ruff format`;
  - every new module goes in `health_check.OWN_MODULES`;
  - every new `I18n.t` literal gets all 12 languages in `static/locales.json` (indent 2, `ensure_ascii=False`).
- **Release:** `VERSION` 1.7.0, a `CHANGELOG.md` section `## 1.7.0 — <date>`, the README feature inventory, `SECURITY.md` supporting 1.7.x, and a cask pin PR after the release.

## Review Focus

1. **Libraries without Cloud Library Sync:** no `agentRegistry`, no `usn`, no backups. The view must still show removals and playlist events, labelled `unknown` (`before_backups`), with no error. Test in Task 2.
2. **A backup that is locked or online-only, or a copy that fails** (Dropbox or OneDrive placeholder, antivirus lock). That backup is skipped with a message and the capture still succeeds. Test in Task 3.
3. **Deleted playlists with no name, and a folder playlist (`Attribute` 1)** must neither crash the rebuild detection nor show as rebuilt. Test in Task 4.
4. **The watcher during a capture the user started by hand,** or a second Workbench start. Only one capture may run per library at a time; a lock in the sidecar prevents a duplicate. Test in Task 7.
5. **A disk check on a path whose usage can't be read** (network drive, permission error). It is treated as "unknown free space": no forced clean-up and a single warning, never a deletion. Test in Task 8.

---

### Task 1: History store (sidecar tables)

**Files:**
- Create: `history_store.py`
- Test: `test_history_store.py`

**Interfaces:**
- Produces (all functions take a `workbench_store.Store`):
  - `ensure_tables(store) -> None` creates:
    - `history_backups(library_key, name, size, mtime, close_time, local_update_count, last_update_count, active_entries, latest_change, PRIMARY KEY(library_key,name,size,mtime))`
    - `history_sessions(library_key, started_at, source, PRIMARY KEY(library_key,started_at))`, where `source` is `watcher` or `startup_file`
    - `history_captures(library_key, capture_id, captured_at, trigger, folder, automatic INTEGER, path, PRIMARY KEY(library_key,capture_id))`, where `trigger` is `manual`, `start` or `after_close`
    - `history_events(library_key, capture_id, start_at, end_at, kind, entry_id, field, before, after)` with an index on `(library_key,start_at)`
    - `history_maintenance(at, reason, freed_bytes, detail)`
    - `history_locks(library_key PRIMARY KEY, owner, acquired_at)`
  - `library_key(dbid: str|None, folder: str) -> str`: sha256 of `f"{dbid or ''}|{casefolded resolved folder}"`, first 16 hex characters.
  - Read and write helpers:
    - `backups(store, key)` and `save_backup(store, key, facts)`
    - `sessions(store, key)` and `save_session(store, key, started_at, source)`
    - `captures(store, key)` and `save_capture(store, key, row)`
    - `save_events(store, key, capture_id, events)` and `events(store, key, since, until, limit, offset)`
    - `log_maintenance(store, reason, freed_bytes, detail)`
    - `acquire(store, key, owner) -> bool` and `release(store, key, owner)`

- [ ] **Step 1: Write the failing tests:**
  - `test_tables_are_created_once_and_idempotent`
  - `test_library_key_is_stable_and_case_insensitive_on_windows_paths`: the same key for `C:\Users\X\rekordbox` and `c:/users/x/rekordbox/`
  - `test_backup_facts_round_trip_and_unique_by_name_size_mtime`
  - `test_lock_allows_one_owner_until_released`: the second `acquire` returns False, and True again after `release`
- [ ] **Step 2: Run** `python3 -m pytest -q test_history_store.py`. Expected: FAIL (module missing).
- [ ] **Step 3: Implement `history_store.py`** with the signatures above, using `Store.connection()`.
- [ ] **Step 4: Run** the tests. Expected: 4 passed.
- [ ] **Step 5: Commit:** add the file to `packaging/formatted-python.txt` and `health_check.OWN_MODULES`, run `ruff format`, then `git commit -m "Library history: sidecar tables"`.

### Task 2: Reading history and labelling writes (approach A core)

**Files:**
- Create: `library_history.py`
- Create: `history_fixture.py` (test-only helper; not in `OWN_MODULES`; it is in `formatted-python.txt`)
- Test: `test_library_history_labels.py`

**Interfaces:**
- Consumes: `sync_state.REGISTRY_ROWS`.
- Produces:
  - `read_dbid(db) -> str|None`, from `djmdProperty.DBID`.
  - `counters(db) -> dict` with `local_update_count`, `last_update_count` and `last_sync_time`. It selects only those three registry names.
  - `sessions(backups: list[dict], starts: list[dict], captured_at: datetime) -> list[Session]`. `Session` is a dataclass with `k_from`, `k_to` (None for the current session), `closed_at` (the previous close, or None), `ended_at` and `started_at` (None if unknown).
  - `label(n: int, updated_at: datetime, sessions, running_here_max: datetime|None) -> tuple[str, str|None]`, returning a label and a reason. The rules are spec §"Sessions", step 4.
  - `label_writes(db, sessions) -> Iterator[tuple[table, rowid_or_id, n, updated_at, label, reason]]`. It streams every table that has `rb_local_usn` and `updated_at`, ordered by `rb_local_usn`, and keeps the running maximum of `here` rows per session.
- `history_fixture.thirteenth_december(folder) -> dict` writes a plaintext SQLite `master.db` and two plaintext backups that reproduce the measured pattern with tiny counts. Its return value gives the expected label per fixture ID. All times are UTC:
  - Backups:
    - `master.backup.20261212.db`: mtime 2026-12-12 21:14:45, local count 1,107,600, last count 727,700;
    - `master.backup.20261213.db`: mtime 2026-12-13 11:39:44, local count 1,115,734, last count 755,237.
  - The "12-11" removal: n 1,107,700, updated 2026-12-11 14:10.
  - Morning removals: n 1,115,438–1,115,707, updated 10:07–11:19.
  - The received burst: n 1,115,739–1,115,742, updated 12:15–14:22.
  - A local write: n 1,116,100, updated 15:35:00.
  - The "16:57" removal: n 1,121,118, updated 15:57:15.
  - A live receipt: n 1,121,200, updated 15:40:00.
  - An old removal: n 1,000,000.
  - Start evidence: `automixPlaylist6.xml` mtime 15:35:24.

- [ ] **Step 1: Write the failing tests:**
  - `test_thirteenth_december_labels`:
    - the "12-11" removal → `('elsewhere', None)`;
    - each morning removal → `('unknown', 'start_not_recorded')`;
    - each burst removal → `('elsewhere', None)`;
    - "16:57" → `('here', None)`;
    - the live receipt → `('elsewhere', None)`;
    - the old removal → `('unknown', 'before_backups')`.
  - `test_with_a_watched_start_morning_removals_are_here`: add a start of 2026-12-13 09:00 for the session that ended at 11:39:44. The morning removals become `here`.
  - `test_library_without_sync_tables_labels_unknown_before_backups` (Review Focus 1): no `agentRegistry` and no backups. Removals are listed, all `('unknown','before_backups')`.
  - `test_counters_never_select_agent_credentials`: a fixture row `agentCredentials` with the value `SECRET`. The string `SECRET` appears in no returned value, and a traced SQL list contains no `agentCredentials`.
- [ ] **Step 2: Run** `python3 -m pytest -q test_library_history_labels.py`. Expected: FAIL.
- [ ] **Step 3: Implement** the signatures in `library_history.py`. Parse `updated_at` strings of the form `YYYY-MM-DD HH:MM:SS.mmm +00:00` to aware UTC.
- [ ] **Step 4: Run** the tests. Expected: 4 passed.
- [ ] **Step 5: Commit:** `git commit -m "Library history: sessions and here/elsewhere labels"`.

### Task 3: `history.json` written by each capture, plus closing-backup facts

**Files:**
- Modify: `library_history.py`
- Modify: `analyzer.py`. In `analyze_folder`, inside the `if modern:` block after `inspect_database`, while `private/'master.db'` exists.
- Test: `test_library_history_capture.py`

**Interfaces:**
- Consumes: Task 1 (store), Task 2 (`read_dbid`, `sessions`, `label_writes`), `research_capture.open_capture`, `analyzer.snapshot_database`'s copy approach.
- Produces:
  - `backup_facts(root: Path, scratch: Path, store, key) -> tuple[list[dict], list[str]]`. It returns the facts and the messages, copies each unknown `master.backup*.db` into `scratch` one at a time, reads it, deletes it, and caches the result through `history_store.save_backup`. A failed copy or read gives a message and is skipped (Review Focus 2).
  - `startup_evidence(root, last_close) -> datetime|None`: the mtime of `automixPlaylist6.xml` if it is newer than `last_close`.
  - `extract(db, root, scratch, store, captured_at) -> dict`, written as `<output>/history.json`. It contains:
    - `library`: `{dbid, folder, key}`;
    - `captured_at`;
    - `counters`;
    - `sessions`;
    - `removed`: `[{id, title, artist, service, folder_path, org_path, size, length, rating, created_at, updated_at, usn, local_usn, device, label, reason}]`;
    - `playlists`: `[{id, name, attribute, parent, created_at, updated_at, deleted, label, reason, rows: [{content_id, track_no, deleted, created_at, updated_at}]}]`;
    - `size_series`: `{days: [...], local: [...], cloud: [...]}`, the active entries per day from `created_at` and the removal times;
    - `messages`.
  - `analyzer.analyze_folder` writes the result field `history_available: bool`. A failure in `extract` adds a warning message and never fails the capture.

- [ ] **Step 1: Write the failing tests:**
  - `test_capture_writes_history_json_with_labels_and_backup_facts`: a source-folder capture of the Task 2 fixture through `analyze_folder` writes `history.json`, its `removed` labels match Task 2, and the sidecar holds 2 backup rows.
  - `test_backups_are_read_once`: a second capture doesn't copy a backup again (patch the copy function and count calls).
  - `test_unreadable_backup_is_skipped_with_message` (Review Focus 2): one backup is replaced with 100 random bytes. The capture succeeds, one message names it, and the other backup is still read.
  - `test_size_series_counts_local_and_cloud_per_day`.
- [ ] **Step 2: Run** the tests. Expected: FAIL.
- [ ] **Step 3: Implement** `backup_facts`, `startup_evidence` and `extract`, and the hook in `analyzer.py`. The scratch folder is a sibling of `private`.
- [ ] **Step 4: Run** `python3 -m pytest -q test_library_history_capture.py test_analyzer.py`. Expected: all pass.
- [ ] **Step 5: Commit:** `git commit -m "Library history: history.json from each capture, closing-backup facts"`.

### Task 4: Batches, rebuilds and remaining copies

**Files:**
- Create: `history_batches.py`
- Test: `test_history_batches.py`

**Interfaces:**
- Consumes: a `history.json` dict and the capture's `metadata.json` tracks (fields `id`, `title`, `artist`, `duration`, `size`, `current_path`, `source_evidence.service`).
- Produces:
  - `copy_key_file(name: str) -> str`: case-folded, with a trailing ` (n)`/`(n)` removed before the extension.
  - `remaining_copies(entry: dict, active: list[dict]) -> list[str]`, applying the copy rules from Global Constraints.
  - `batches(history: dict, active: list[dict], gap_seconds=120) -> list[dict]`. Each batch is `{id, kind, label, reasons, start, end, count, by_service, playlists, copies_remaining, entry_ids}`. `kind` is one of `removed_local`, `removed_cloud`, `playlist_created`, `playlist_deleted`, `playlist_rebuilt` or `temporary_playlist`.
  - `rebuild(old: dict, new: dict, titles: dict) -> dict`, returning `{name, old_count, new_count, titles_lost, duplicates_collapsed, order_kept, cloud_before, cloud_after}`.

- [ ] **Step 1: Write the failing tests:**
  - `test_removals_group_by_gap_kind_and_label`: three removals 30 s apart and one 10 minutes later give 2 batches.
  - `test_rebuild_detects_collapsed_duplicates_and_kept_order`. The old playlist has titles A, B, B, C; the new one has A', B', C', the cloud copies of the same titles. The result is `old_count=4, new_count=3, titles_lost=[], duplicates_collapsed=1, order_kept=True, cloud_after=3`.
  - `test_unnamed_and_folder_playlists_are_not_rebuilds` (Review Focus 3): a deleted playlist with `name=None` and a folder (`attribute=1`) give no `playlist_rebuilt` batch.
  - `test_remaining_copies_uses_title_length_size_and_file_name_rules`: four cases, one per rule, plus one non-copy.
- [ ] **Step 2: Run** the tests. Expected: FAIL.
- [ ] **Step 3: Implement** `history_batches.py`.
- [ ] **Step 4: Run** the tests. Expected: 4 passed.
- [ ] **Step 5: Commit:** `git commit -m "Library history: batches, playlist rebuilds, remaining copies"`.

### Task 5: Journal between captures (approach B)

**Files:**
- Create: `history_journal.py`
- Modify: `app.py`. In `start_analyzer`, pass `on_finished=` to `launch`, calling `history_journal.after_capture(owner, output_folder)` for modern captures.
- Test: `test_history_journal.py`

**Interfaces:**
- Consumes: Task 1, Task 3 (`history.json`), and the capture's `metadata.json`.
- Produces:
  - `JOURNAL_FIELDS = ('title','artist','rating','play_count','bpm','tonality','current_path','original_path','size','manual_cues','auto_cues','service','playlists')`, where `service` comes from `source_evidence.service`.
  - `diff(previous: list[dict], current: list[dict]) -> list[dict]`. Each event is `{kind: 'added'|'removed'|'changed', entry_id, field, before, after}`. Entries removed and present in `history.json` `removed` aren't repeated.
  - `after_capture(owner, folder: Path, trigger='manual', automatic=False) -> int`. It finds the library key from `history.json`, compares with the previous capture of that key, saves the events with `start_at` set to the previous capture time and `end_at` set to this one. The database's own `updated_at` is used when it falls inside that range. It records the capture and returns the number of events.

- [ ] **Step 1: Write the failing tests:**
  - `test_first_capture_records_no_events`
  - `test_rating_path_and_cue_changes_become_events_with_time_range`
  - `test_playlist_membership_change_is_one_event_per_entry`
  - `test_removals_already_in_history_json_are_not_duplicated`
- [ ] **Step 2: Run** the tests. Expected: FAIL.
- [ ] **Step 3: Implement** the module and the `on_finished` hook.
- [ ] **Step 4: Run** `python3 -m pytest -q test_history_journal.py`. Expected: 4 passed.
- [ ] **Step 5: Commit:** `git commit -m "Library history: journal between captures"`.

### Task 6: Retention and disk space

**Files:**
- Create: `history_maintenance.py`
- Test: `test_history_maintenance.py`

**Interfaces:**
- Consumes: Task 1, and `owner.DATA` / `owner.TEMPORARY`.
- Produces:
  - `prune(store, now, days=365) -> int`: rows deleted across the five history tables.
  - `ensure_space(owner, store, threshold=0.20, disk_usage=shutil.disk_usage) -> dict`. It returns `{state: 'ok'|'cleaned'|'low'|'unknown', free_ratio, freed_bytes, steps, largest_user_items}`.
    - It runs the three steps in order, re-measuring after each, and stops once `free_ratio ≥ threshold`.
    - Every run that deletes anything is logged with `log_maintenance`.
    - If `disk_usage` raises `OSError`, it returns `unknown`, deletes nothing, and logs once per process (Review Focus 5).

- [ ] **Step 1: Write the failing tests:**
  - `test_prune_removes_rows_older_than_365_days_only`
  - `test_cleanup_order_stops_when_threshold_reached`: a fake `disk_usage` reports 15% free, then 25% free after step 2. Steps 1 and 2 run, step 3 doesn't, and the result state is `cleaned`.
  - `test_user_items_are_never_deleted_and_low_state_names_them`: with 5% free throughout, no file under `DATA/analyzers` and no snapshot row is touched, the state is `low`, and `largest_user_items` has at most 5 entries sorted by size.
  - `test_unreadable_disk_usage_deletes_nothing` (Review Focus 5)
- [ ] **Step 2: Run** the tests. Expected: FAIL.
- [ ] **Step 3: Implement** the module.
- [ ] **Step 4: Run** the tests. Expected: 4 passed.
- [ ] **Step 5: Commit:** `git commit -m "Library history: one-year retention and forced clean-up below 20% free space"`.

### Task 7: Watcher and automatic captures

**Files:**
- Create: `history_watch.py`
- Modify: `app.py` (add `start_history_watcher()`, called from the `__main__` block) and `desktop_launcher.py` (call it after the server starts). It is never called at import.
- Test: `test_history_watch.py`

**Interfaces:**
- Consumes: Tasks 1, 3, 5 and 6, `analyzer.analyze_folder` and `analyzer.source_stamps`.
- Produces:
  - Settings in `workbench_store.settings`:
    - `history_auto_capture` (default true);
    - `history_library_folder` (default: the source folder of the newest manual modern capture).
  - `class Watcher(owner, clock=time.time, interval=60, quiet=300)` with three methods:
    - `tick() -> str|None` returns the trigger it started (`start` or `after_close`) or None.
    - `start()` and `stop()` run a daemon thread that calls `tick()` every `interval`, plus `ensure_space` hourly and `prune` daily.
  - Rules:
    - **At start:** the first tick schedules `start` and waits for the files to be quiet.
    - **After close:** a new or updated `master.backup*.db` (name, size or mtime) schedules `after_close`.
    - **Recording starts:** the first change to the `master.db` stamp after a recorded close saves a session start (`source='watcher'`).
    - **Preconditions:** a capture runs only when the stamps have been unchanged for `quiet` seconds, `ensure_space` isn't `low`, and `history_store.acquire` succeeds.
    - **Replacing:** the capture goes to `DATA/history/<key>/auto-<id>`. Once it succeeds, the previous automatic folder of the key is removed. It then calls `after_capture(..., trigger, automatic=True)`.

- [ ] **Step 1: Write the failing tests:**
  - All use a fake clock and a temporary rekordbox folder made by `history_fixture`.
  - `test_start_capture_waits_for_five_quiet_minutes`: changing `master.db-wal` at t=200 s delays the capture to t ≥ 500 s.
  - `test_new_backup_triggers_after_close_and_replaces_previous_automatic_capture`: exactly one `auto-*` folder remains.
  - `test_session_start_recorded_on_first_change_after_close`
  - `test_no_capture_when_disabled_or_disk_low`
  - `test_one_capture_per_library_at_a_time` (Review Focus 4): with the lock held by "manual", `tick` starts nothing.
- [ ] **Step 2: Run** the tests. Expected: FAIL.
- [ ] **Step 3: Implement** the module and the two start-up calls.
- [ ] **Step 4: Run** `python3 -m pytest -q test_history_watch.py`. Expected: 5 passed.
- [ ] **Step 5: Commit:** `git commit -m "Library history: watcher and automatic captures"`.

### Task 8: Plan check and Dropbox state

**Files:**
- Create: `history_plan.py` and `history_cloud.py`
- Test: `test_history_plan.py` and `test_history_cloud.py`

**Interfaces:**
- Produces:
  - `history_plan.parse(data: bytes, filename: str) -> set[str]`. It handles rekordbox XML (`TRACK Key` inside playlist nodes, else `TrackID` in the collection), CSV (a column named `EntryID`, `ID` or `id`, else the first column) and JSON (a list, or `{F: [...]}` as written by the clean-up script).
  - `history_plan.compare(planned: set[str], done: set[str], copies: dict[str, list[str]]) -> dict` with `done_as_planned`, `planned_not_done`, `done_not_planned` and `without_copy`.
  - `history_cloud.dropbox_state(owner, removed: list[dict]) -> dict[str, 'present'|'gone'|'not_checked']`. It uses the attached Dropbox mapping and `dropbox_files.inventory(..., targets=...)` (metadata only). Without an attachment, every entry is `not_checked`.

- [ ] **Step 1: Write the failing tests:**
  - `test_parse_rekordbox_review_xml_uses_playlist_keys`
  - `test_parse_csv_and_cleanup_json`
  - `test_compare_reports_three_groups_and_missing_copies`
  - `test_dropbox_state_present_gone_and_not_checked`: use the fake provider from `test_cloud_connection_workflows`.
- [ ] **Step 2: Run** the tests. Expected: FAIL.
- [ ] **Step 3: Implement** both modules.
- [ ] **Step 4: Run** the tests. Expected: 4 passed.
- [ ] **Step 5: Commit:** `git commit -m "Library history: plan check and Dropbox state"`.

### Task 9: Routes

**Files:**
- Create: `history_routes.py` (with `register(owner)`)
- Modify: `app.py`, registering it with the other route modules.
- Test: `test_history_routes.py`

**Interfaces:**
- Consumes: Tasks 1–8.
- Produces. Every response is JSON and every POST needs `X-Workbench-Token`:
  - `GET /api/history?source=capture:<id>|history:<key>&range=day|week|month|all&kinds=…&where=…`. It returns:
    - `{library, captured_at, backups, journal_since, last_auto: {at, trigger}, settings};`
    - `timeline: [{bucket, kind, label, count}]`;
    - `sessions: [{start, end, start_source}]`;
    - `size_series`;
    - `batches` (paged, 50 per page);
    - `maintenance` (the last 10 entries).
  - `GET /api/history/batch/<batch_id>?source=…&offset=…`: the entries of one batch, 200 per page, each with its title, artist, path, label, reason and remaining copies.
  - `GET /api/history/track/<track_id>?source=…`: the entry's added time and owner, its playlist events, its removal with label, its copies with their state, and its journal events.
  - `POST /api/history/plan`: multipart `file` plus `source` and `batch_id`; returns the `compare` result.
  - `POST /api/history/dropbox`: `{source, batch_id}`; starts a job; the result is the per-entry state.
  - `GET` and `POST /api/history/settings`: `{auto_capture: bool, library_folder: str}`. POST validates that the folder contains a `master.db`.

- [ ] **Step 1: Write the failing tests:**
  - `test_history_summary_for_fixture_capture`: the batch labels match Task 2's expectations.
  - `test_track_history_for_removed_cloud_entry`
  - `test_plan_upload_compares_by_id`
  - `test_settings_validate_folder_and_require_token`
- [ ] **Step 2: Run** the tests. Expected: FAIL.
- [ ] **Step 3: Implement** `history_routes.py` and its registration.
- [ ] **Step 4: Run** `python3 -m pytest -q test_history_routes.py`. Expected: 4 passed.
- [ ] **Step 5: Commit:** `git commit -m "Library history: routes"`.

### Task 10: Library history view, track History section, translations and browser check

**Files:**
- Modify:
  - `static/index.html`: a nav button `data-view="library-history"` in the Insights group, after "Play history", and `<section class="view" hidden id="view-library-history">`;
  - `static/app.js`: `showView` loads `LibraryHistory.load()`, sets the page title, and hides the collection metrics and dataset bar;
  - `static/track-details.js`: a History section filled from `/api/history/track/<id>`.
- Create: `static/library-history.js` (`window.LibraryHistory = {load}`) and `static/library-history.css`.
- Modify: `static/locales.json` (every new string in all 12 languages).
- Create: `packaging/check_library_history_ui.py`, and add it to `.github/scripts/check-browser-suites.sh`.

**Interfaces:**
- Consumes: Task 9 routes.
- Produces a view with five parts:
  - **A summary strip:** library, closing backups, journal start, last automatic capture and why, automatic on/off, the watched folder.
  - **Filters:** range, kinds, where.
  - **A timeline:** SVG stacked bars per bucket.
    - Kinds use the fixed palette from the spec.
    - `elsewhere` is a hatch pattern, `unknown` an outline only.
    - A sessions band runs below.
    - Every bar has a `<title>` with its count and label.
  - **A collection-size stacked area chart:** local and cloud.
  - **A batch table:** Open, Check against a plan, Check Dropbox, Export CSV.
  - **A clean-up log:** the last 10 forced clean-ups (when, why, bytes freed), and a visible warning naming the largest user items when automatic captures are paused.
- Colour is never the only cue, and text is at least 12 px (#251).

- [ ] **Step 1: Write the failing browser check** `check_library_history_ui.py`. It runs against a server loaded with the Task 2 fixture capture:
  - the nav item opens the view;
  - the timeline has bars for the `here`, `elsewhere` and `unknown` patterns;
  - the batch row for the "16:57" removal reads "here";
  - the morning batch shows "start not recorded";
  - opening the track details of the "16:57" entry shows a History line "removed here";
  - toggling automatic captures POSTs the setting;
  - there are no page errors.
- [ ] **Step 2: Run** `python3 packaging/check_library_history_ui.py --output /tmp/lh`. Expected: FAIL.
- [ ] **Step 3: Implement** the view, the CSS, the track section and the translations.
- [ ] **Step 4: Run** the browser check, `python3 packaging/check_english.py --output /tmp/eng`, and the localization tests. Expected: all pass.
- [ ] **Step 5: Commit:** `git commit -m "Library history: view, track history, translations, browser check"`.

### Task 11: Documentation, release notes and full verification

**Files:**
- Create: `docs/LIBRARY-HISTORY.md`. It covers what each label means, the start-time limit, automatic captures, retention, the disk rule and what is never deleted.
- Modify: `README.md` (feature inventory), `CHANGELOG.md` (`## 1.7.0 — <date>`), `VERSION` (1.7.0), `SECURITY.md` (1.7.x), and `docs/REKORDBOX-LIBRARY-INTERNALS.md` (backups at close, the startup file, received changes keeping their timestamps).

- [ ] **Step 1: Run** `python3 packaging/prepare_release.py --check-notes`. Expected: FAIL until the changelog section exists.
- [ ] **Step 2: Write** the docs and release notes.
- [ ] **Step 3: Run:**
  - `python3 packaging/run_unit_suite.py`;
  - `ruff format --check` on the listed files;
  - `python3 packaging/check_english.py --output /tmp/eng`;
  - `python3 packaging/prepare_release.py --check-notes`;
  - the cloud and library-history browser checks.

  Expected: all pass.
- [ ] **Step 4: Run once against real data, read-only:**
  - stage LENOVO-MAX's `master.db`, `master.db-wal` and backups;
  - run `extract` on a private copy;
  - confirm the 1,464 removals are `elsewhere`, the 16:57 removal is `here`, the morning removals are `unknown` (`start_not_recorded`) and the 12-11 removals received that morning are `elsewhere`.

  Record the counts in the PR body.
- [ ] **Step 5: Commit, push and open the PR:** "Release 1.7.0: Library history". Wait for CI, then follow the usual merge, release-verification and cask-pin flow.

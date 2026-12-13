# Library history: removals, playlist rebuilds and changes over time

Design, 2026-12-13. Status: approved by the owner on 2026-12-13, with the capture timing and retention below.

## Intent

A rekordbox library that several computers share through Cloud Library Sync changes in ways that are hard to follow from rekordbox itself. rekordbox has no history of removals, no record of which computer made a change, and no way to check a batch of removals against the list it came from.

On 13 December 2026 we answered these questions by hand from database copies:
- what was removed, when, and in which batches;
- whether each batch was made on this computer or arrived through sync from another one;
- whether the Dropbox files went too;
- how seven playlists were rebuilt to point at cloud copies;
- what happened to one track ("Raw"), whose entry pointed at another song's file.

Library history makes Workbench answer the same questions on its own, as timelines and per-track histories. The owner likes visualizations and wants more of them in Workbench.

## Goals

1. **History from rekordbox's own data (approach A).**
   - Read removed entries, deleted playlists and their track rows, and the sync counters from the private copy of `master.db` that a local-library capture already takes.
   - Group them into batches.
   - Label each batch **here**, **elsewhere** or **unknown** using rekordbox's closing backups (`master.backup.YYYYMMDD.db`) in the same folder.
2. **Workbench's own journal (approach B).** Each time Workbench captures the same library again, record what changed since the previous capture:
   - entries added or removed;
   - edited fields: rating, cues (manual and automatic counts), path, original path, title, artist, BPM, key, play count, service, size;
   - playlist membership and order.
3. **A "Library history" view.** It shows:
   - a timeline chart of batches;
   - an area chart of collection size over time (local and cloud);
   - a batch table with drill-down to entries;
   - an optional check of a batch against a plan.
4. **A history section in a track's details:** when the entry was added and by which owner, its playlist memberships over time, its removal and where it happened, its copies and what happened to them, and its journal edits.
5. **Dropbox state of removed cloud entries.** Where a Dropbox attachment exists, a metadata-only check reports whether each removed entry's file is still in the cloud, gone, or not checked.

## Non-goals

- **No undo, restore or writing to `master.db`.** Like the rest of Workbench, this is read-only on private copies.
- **No naming of the other computer.** "Elsewhere" is as far as one computer's data goes. Importing other computers' captures to name them is a later step.
- **No credentials.** `agentCredentials` stays outside the allow-list in `sync_state.py`.
- **No restyle in this project.** The new view uses the current styles plus a small, fixed palette for event kinds (below), which the later restyle can adopt.

## Anti-goals (it fails if…)

- **It claims certainty it doesn't have.** When the evidence doesn't decide, the label is **unknown**, with the reason shown.
- **It is slow on real libraries.** The reference library has about 25,000 active and 14,000 removed entries, 60 playlists, and five 320 MB closing backups. The view must open in a few seconds, and backups must not be re-read on every capture.
- **Workbench's own data grows without bound, or fills the disk.**
- **It shows a removal as a loss when a copy remains.** Each removed entry shows whether another copy of the track is still active.

## Facts this rests on (measured on rekordbox 7.3.0)

- A removed entry stays in `djmdContent` with `rb_local_deleted = 1`. Its `updated_at` (UTC) is the time of the removal on the computer that made it, and is kept when the removal arrives through sync.
- `rb_local_usn` is this database's own write counter. Removals made here and removals received from the cloud both get it at the moment they are written here. `usn` is the cloud's number.
- **Closing backups:** rekordbox writes `master.backup.YYYYMMDD.db` when it closes, one file per day, overwritten by a later close on the same day. A few days are kept. The backup's file time is the close time. It holds `localUpdateCount` and `lastUpdateCount` (`agentRegistry`) as they were at close.
- **Received changes keep their original timestamp.** Changes made elsewhere while this computer was closed are written here in one burst at the next start: a compact run of `rb_local_usn` values, with `updated_at` times from the closed period.
- **Deleted playlists stay too.** Deleted rows of `djmdPlaylist` (some without a name) and of `djmdSongPlaylist` remain with their times.
- **What a rebuild looks like:** a new playlist with the same name, created shortly before the old one is deleted.
- `ServiceID` 2 is Dropbox and 0 is local. Cloud paths look like `/contents_<DBID>/…`. `djmdProperty.DBID` identifies the database. A cloned computer shares it, as TIM-N785 shares LENOVO-MAX's.

## Approaches considered

| | Approach | Trade-off |
|---|---|---|
| A | Read history from the current database plus the closing backups | Works at once on existing libraries, including past events. Only sees what rekordbox keeps: a later edit hides an earlier one, and there is one backup per day. |
| B | Workbench journal between captures | Catches every kind of edit and doesn't depend on rekordbox's bookkeeping. Starts only when first used. |
| C | Diff the daily backups against each other | Simple, but only day by day and only as far back as rekordbox keeps backups. |

**The owner chose A and B together.** C is not built separately. The closing backups are used only for A's session boundaries and counters.

## How it works

### Sessions and "here or elsewhere" (A)

1. **Find the backups.** During a local-library capture, list `master.backup*.db` in the captured folder. For each backup not yet known, copy it privately and read:
   - `localUpdateCount` and `lastUpdateCount`;
   - the number of active entries;
   - the latest `updated_at`.

   Store these facts in Workbench's database, keyed by file name, size and modification time, and delete the copy. Each backup is read once.
2. **Build sessions.** The backups' `localUpdateCount` values K₁ < K₂ < … split this database's writes into sessions. Writes with `rb_local_usn` in (Kᵢ, Kᵢ₊₁] happened in the session that ended at close i+1. Writes after the last K belong to the current session, which ends at the capture time.
3. **Find when each session started.** rekordbox records when it closes (the backup), not when it starts. A start time comes from one of two places:
   - **Workbench's watcher**, from now on: the first change to `master.db` after a close. This is exact to about a minute.
   - **For the current session only:** the earliest modification time of `networkAnalyze6.db` and `automixPlaylist6.xml` that is newer than the last close. rekordbox 7.3.0 writes both at start (measured on 13 December: 16:35:24). `automixPlaylist6.xml` was written again at 18:40:21, just before the close at 18:40:33, so it alone can come later than the start.
4. **Label each write**, taking every table that has both `rb_local_usn` and `updated_at`, in `rb_local_usn` order:
   - **elsewhere:** `updated_at` is earlier than the close that preceded its session. It happened before this computer's previous close, yet was written here later, so it was received. This is certain.
   - **elsewhere:** the session start is known and `updated_at` is more than 2 minutes before it. It was made while rekordbox was closed here, and received at start.
   - **elsewhere:** the session start is known and `updated_at` is more than 2 minutes earlier than the latest **here** write before it. It was received live while this computer was open.
   - **here:** the session start is known and none of the above applies.
   - **unknown, "this session's start was not recorded":** the start isn't known and the first rule doesn't apply.
   - **unknown, "earlier than the closing backups rekordbox keeps":** the write is older than the oldest backup.
5. **Known limit:** two closes on the same day leave only the later backup, so a hidden start and stop in between can merge two sessions. With the watcher running, starts and closes are recorded as they happen, so this only affects history from before Workbench watched.

Acceptance: a capture taken on 13 December at 17:35, with no watcher history before it, must give:
- the 12-11 removals that LENOVO-MAX received that morning: **elsewhere** (made before its 12-12 close);
- the 2,736 removals from 11:07 to 12:19: **unknown, start not recorded** (no start time exists for that session);
- the 1,464 removals from 13:15 to 15:22: **elsewhere** (before the 16:35 start);
- the removal at 16:57: **here**.

From the first watched session on, removals made on this computer are labelled **here**.

### Batches (A)

- **Grouping.** Removals and playlist events are grouped into batches by kind and time gap. The kinds are: local entries removed, cloud entries removed, playlist created, playlist deleted, playlist rebuilt, and temporary playlist (created and deleted within the batch window). The builder sets the gap; it is about two minutes on the reference data.
- **Per batch:**
  - time span and **here / elsewhere / unknown**;
  - counts by service;
  - the playlists touched;
  - Dropbox file state;
  - how many removed entries still have an active copy. A copy means the same title and artist with length within ±1 s, the same size and length, or the same file name ignoring a "(n)" suffix, as in the clean-up rules.
- **Rebuilds.** A rebuilt playlist shows its old and new counts, titles lost (normally none), duplicates collapsed, whether the order was kept, and the change in its share of cloud entries.

### Journal (B)

- **Matching captures.** Captures are matched to a library by `djmdProperty.DBID` plus the captured folder path.
- **Recording changes.** When a new capture of the same library completes, compare it with the previous capture and store one event per changed entry and field, plus playlist events, with the capture time.
- **Event times.** Events get a time range: between the two capture times. Where the database's own `updated_at` is inside that range, it is used as the event time.
- **Storage** goes in two new tables in `workbench-sidecar.sqlite3`: `history_captures` and `history_events`. Removed entries already covered by A aren't stored twice.

### Retention and disk space (owner's decision)

- **One year, rolling.** Journal events, capture records and closing-backup facts older than 365 days are deleted. The check runs at start and after each capture. Nothing older is summarized or kept.
- **Forced clean-up below 20% free space.** At start, before each automatic capture, and hourly while running, Workbench checks the free space on the disk that holds its data folder. Below 20% free, it cleans up its own data in this order until the disk is back at 20% or the list runs out:
  1. temporary and scratch files, and expired caches (the existing workspace-maintenance rules);
  2. automatic captures other than the latest one of each library;
  3. journal events, oldest first.
- **What it never deletes on its own:** saved snapshots, manual captures and reports that you made. If space is still below 20% after the list above, it stops automatic captures and shows a warning naming the largest of those items, so you can decide.
- **Every forced clean-up is logged** in the history view: when, why, and how much was freed.

### When captures happen (owner's decision)

Workbench takes a capture of the configured local library automatically:
- **at start**;
- **whenever it sees that rekordbox has just closed**, which is when a new or updated `master.backup.*.db` file appears in the library folder.

The rules:
- **Watching.** While Workbench runs, it checks the folder's file times about once a minute. It never opens the database to do this.
- **Waiting for quiet files.** A capture starts only once `master.db` and `master.db-wal` have stopped changing for 5 minutes (owner's choice).
  - At start, if rekordbox is still writing, Workbench skips the start capture and takes the next one when rekordbox closes.
  - A manual capture is still possible at any time, as now.
- **Disk use.** Each automatic capture replaces the previous automatic capture of the same library, so only the latest one is kept. The journal keeps the differences between them. Manual captures and saved snapshots are left as they are.
- **Visible and switchable.** A setting turns automatic captures off. The Library history view shows when the last automatic capture ran and why: "at start" or "after rekordbox closed".

### Dropbox state (optional)

For removed cloud entries, the existing Dropbox attachment maps `/contents_…` paths, and a metadata listing marks each file **still in Dropbox**, **gone** or **not checked**. No audio is read and nothing is deleted.

### Checking a batch against a plan

- **What can be loaded:** a rekordbox XML file (review playlists, as used in clean-ups) or a list of entry IDs (CSV or JSON).
- **What it shows:** planned and done, planned but not done, and done but not planned, with the same "copy remains" check.
- **It is by entry ID.** This is the "verify by ID" step of #262.

## What the owner will see

**Sidebar: Insights → Library history.**

```
Library history · captured from <folder> · DBID 4099261264
Closing backups 27 Nov · 3 Dec · 4 Dec · 12 Dec · 13 Dec   Journal since 13 Dec   Sync up to date
[Range: Day | Week | Month | All]   [Kinds ▾]   [Where: here · elsewhere · unknown]

Timeline (stacked bars per hour/day)            Sessions band: rekordbox open on this computer
 removed local │ removed cloud │ Dropbox file deleted │ playlist rebuilt │ edits (journal)
 hatched = elsewhere, outlined = unknown

Collection size (stacked area): local │ cloud      — reconstructed from created/removed times + journal points

Batches
 16:57  1 cloud entry removed      here       Dropbox file kept     copy remains 1/1
 15:42  7 playlists rebuilt        elsewhere  titles lost 0, duplicates collapsed 4, cloud share 191→250
 13:51  571 cloud entries removed  elsewhere  Dropbox files gone (checked 571)   copy remains 568/571
 …       [Open]  [Check against a plan…]  [Export CSV]
```

**Track details → History:**

```
Raw (Tony Romera Extended Mix) · 30553563 · cloud
 12 Feb 2024  added (owner LENOVO-MAX identity) · original path inside Dropbox's contents folder ⚠
 13 Dec 16:57 removed here · Dropbox file kept (massano - the feeling (original mix)(2).mp3)
 Copies: 255299316 active (file on this computer) · 45249446 active (TIM-N683 path)
```

**Event-kind palette:** five colours that work in both themes, each paired with a pattern or outline so colour is never the only cue:
- removed local;
- removed cloud;
- Dropbox file deleted;
- playlist events;
- journal edits.

Charts are hand-drawn SVG like the existing insight charts, with no new chart library.

**More visualizations, proposed for after this project:**
- a play-history area chart from `djmdSongHistory` in Play history;
- Dropbox space by upload month, with orphaned and re-uploaded `(n)` files, in Cloud & storage;
- sync backlog over time from the closing backups.

## Constraints

- **Read-only.** Private copies only, as now. Closing backups are copied one at a time and deleted after reading.
- **Translations.** Every new interface string in all 12 languages. Server text that reaches the interface goes through the catalogue (#196).
- **Repository conventions:** `ruff format` for new files (`packaging/formatted-python.txt`), new modules added to `health_check.OWN_MODULES`, tests first, and browser checks for the new view in `packaging/check_*_ui.py`.
- **Memory.** Respect the ~2 GB policy (#188). The view's data is paged and summarized on the server.
- **Release** as 1.7.0, with a changelog section and a cask pin afterwards.

## Left to the builder

- The batch gap and the tolerance for live receipts, both tuned and tested on a synthetic fixture that reproduces 13 December's pattern without real names.
- The table layout, and the exact sizes counted for each clean-up step.
- The module split. Suggested: `library_history.py` for A and the sessions, `history_journal.py` for B, `history_routes.py` for the routes, and `static/library-history.js` and `.css` for the view.
- Which journal fields beyond the listed ones are worth recording.
- The bucket sizes for each zoom level.

## Open questions for the owner

None open. Decided: automatic captures at start and after rekordbox closes, after 5 quiet minutes; one-year rolling retention; forced clean-up below 20% free disk space.

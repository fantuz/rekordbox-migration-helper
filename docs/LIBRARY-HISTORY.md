# Library history

**Insights → Library history** shows how a rekordbox library changed over time. It covers entries removed from the collection, playlists created, deleted or rebuilt, and edits that Workbench saw between two captures. Every batch says where it was done: **here** (on this computer), **elsewhere** (on another computer, received through Cloud Library Sync) or **unknown**.

Everything is read from private copies. Workbench never writes `master.db` or a backup, and it never opens a rekordbox file in place. Outside a private copy it reads only a file's size and modification time.

## Where the data comes from

- **Each source-folder capture** of a modern `master.db` (Source analyzer) writes `history.json` next to its other outputs. It is read from the private copy:
  - removed entries, which rekordbox keeps as rows marked removed;
  - deleted and current playlists with their rows;
  - change times;
  - the closing backups' facts.
- **Closing backups.** rekordbox writes `master.backup.YYYYMMDD.db` when it closes, one per day; a later close that day overwrites it. Its modification time is the close time. Each backup holds the sync counters as they were at that close. Workbench copies each backup once, reads its counters, then deletes the copy, and caches the facts by name, size and time.
- **Workbench's own journal.** Each capture is compared with the previous capture of the same library. Changes are recorded for: title, artist, rating, play count, BPM, key, path, original path, size, cues, cloud service and playlist membership. The database's own change time is used when it falls between the two captures; otherwise the event covers the time between them.

## What the labels mean

Each change carries the database's local write counter and its change time (UTC). The counter tells which session wrote or received a change; the change time is kept from the computer where the change was made.

| Label | Meaning |
| --- | --- |
| **here** | Written on this computer during a session whose start is known. |
| **elsewhere** | Received from another computer. The change time is before the previous close, more than 2 minutes before the session started, or more than 2 minutes before an earlier local change of the same session (received while rekordbox was running). |
| **unknown · start not recorded** | Written or received in a session whose start Workbench doesn't know. |
| **unknown · before the closing backups** | Older than every closing backup on disk. |

**rekordbox records when it closes, not when it starts.** A start is known in two cases:

- Workbench's automatic captures saw it: the first change to `master.db` after a close.
- For the session still running, the earliest of `networkAnalyze6.db` and `automixPlaylist6.xml` written after the last close. rekordbox 7.3.0 writes both at start. `automixPlaylist6.xml` was also rewritten just before one close, so it alone isn't enough.

A session without a known start is shown as unknown rather than guessed.

## Automatic captures

When **Capture automatically when Workbench starts and after rekordbox closes** is on (the default), Workbench takes a capture:

- once after it starts;
- after rekordbox closes (a new or updated closing backup).

It captures the watched folder. That is a folder you choose from your saved captures of a modern database, or else the folder of the newest one. A folder must be captured once by hand before it can be watched.

- It checks every 60 seconds and captures only when `master.db` and `master.db-wal` have been unchanged for 5 minutes.
- Only one capture runs for a library at a time, and none while a capture you started is running.
- Automatic captures are kept under `history/<library>/` in the data folder, outside the saved captures list. Each new one replaces the previous one of the same library, so one is kept per library.
- A failed automatic capture is logged and skipped until the next start or close.

## Retention and disk space

- **One year.** Journal events, capture records, closing-backup facts, session starts and the clean-up log older than 365 days are removed once a day.
- **Below 20% free space** on the disk that holds Workbench's data, Workbench frees its own history data in this order and stops as soon as 20% is free again:
  1. temporary leftovers and expired caches;
  2. automatic captures other than the newest of each library;
  3. journal events, oldest first.
- **Never deleted:** library snapshots, saved captures, reports, exports and anything else you keep. If space is still below 20%, automatic captures pause, and the view names the five largest items you keep so you can decide.
- **Disk usage that can't be read** (a network drive, a permission error) is treated as unknown: nothing is deleted, and the log says so once.

Every forced clean-up is listed under **Clean-ups** with the time and the space freed.

## In the view

- **Summary:** the library and its DBID, the closing backups, when the journal started, the last automatic capture and why it ran, and whether automatic captures are on.
- **Filters:** range (day, week, month, all), kinds and where.
- **Timeline:** stacked bars per period.
  - Colour marks the kind: local removals, cloud removals, playlist events, edits.
  - Fill marks the label: solid for here, hatched for elsewhere, a dashed outline for unknown.
  - Bar height grows with the square root of the count, so a single removal stays visible beside a batch of a thousand.
  - A band below shows the sessions of rekordbox on this computer.
- **Collection size:** local and cloud entries per day, from when each entry was added and removed.
- **Batches:** removals and playlist events grouped by kind and label, with at most 2 minutes between them.
  - A rebuild is a deleted playlist whose same-name replacement was created at most 30 minutes before. It shows titles lost, duplicates collapsed and the cloud share before and after.
  - Removal batches count the entries that still have a copy. A copy has either the same title and artist with a length within one second; or the same size and length; or the same file name once a trailing `(n)` is removed.
  - **Open** lists the entries; **History** shows one entry's timeline and copies.
  - **Check against a plan** compares a batch with a rekordbox XML, CSV or JSON plan by entry ID: done as planned, planned but not done, done but not planned, and removed without a remaining copy.
  - **Before removing through rekordbox XML** (in the same plan check), Workbench says which planned entries can be listed safely. rekordbox matches an XML `Location` against `FolderPath` and against a cloud entry's `OrgFolderPath`, and when several entries match it takes the one created first. So a path is listed only when every active entry on it is planned. The check also lists paths that another entry shares (blocked), paths shared by several planned entries (one pass each), and entries without a local path. **Download guarded XML playlist** writes a rekordbox XML file with one playlist of the safe paths, for **Import Playlist**. Check the result by ID after each pass. (#262)
  - **Check Dropbox** lists the attached Dropbox folder's metadata (no downloads) and reports for each cloud entry whether its file is present, gone or not checked.
  - **Export CSV** saves the batches, or the entries of an open batch.
- **Track details → History** shows the same timeline for an entry of a saved capture.

## Measured on 13 December 2026

On one library rebuilt as of 17:35 (Zurich time), read-only:

| Batch | Entries | Label |
| --- | --- | --- |
| Morning removals on this computer | 2,736 | unknown · start not recorded (rekordbox was already running when the session began) |
| Afternoon removals on other computers | 1,464 | elsewhere |
| One removal at 16:57 on this computer | 1 | here |

Capturing that library with history took 55 seconds and at most 606 MB of memory, and wrote a 10.5 MB `history.json`.

See [rekordbox library internals](REKORDBOX-LIBRARY-INTERNALS.md) for the database fields behind these rules.

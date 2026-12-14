# Scheduled library health check

`health_check.py` runs the quick integrity checklist on a rekordbox library from a scheduled job. It opens no browser and starts no web server. It reads the source, writes one JSON report, prints a short summary and ends with an exit status that a scheduler can act on.

```text
python health_check.py SOURCE --report FILE [--baseline FILE] [--data-dir DIR] [--include-paths]
```

`SOURCE` is a rekordbox library folder (the folder that holds `master.db`), that `master.db` file, or a collection XML export. The [discovery guide](DISCOVERY-ASSETS-HISTORY.md) lists the usual folders.

## What a run does

1. It captures the source with the same read-only reader as **Source analyzer**. For a library folder it copies `master.db` and its journal files into a private working folder and opens only that copy. A collection XML is read in place.
2. It runs the **Quick** scope of the [integrity checker](JOURNEYS.md#integrity-checker) on the capture.
3. It looks for FFmpeg as the player bar does (see [Decoding with FFmpeg](TRACK-PLAYBACK.md#decoding-with-ffmpeg)) and runs the `ffmpeg` and `ffprobe` it finds with `-version`, and `ffmpeg -protocols`, each for at most five seconds. It never runs them on library or audio files.
4. It removes the private working folder, writes the report and prints the summary.

Nothing is written into the source. The command refuses a report location or a data folder inside the library folder, and a report that would replace the collection XML. No capture or snapshot is saved for the application: the run does not appear in Source analyzer or Library lab.

Close rekordbox and pause library sync before a scheduled run. If the database changes while it is copied, or the database file is online-only, the run ends with status 2 and says so.

## Run it from a packaged download

Use the actual executable from a terminal or scheduler. Do not open the desktop app or use its GUI shortcut for this command.

- Linux: `"/path/to/Library Workbench/Library Workbench" health-check SOURCE --report FILE`
- macOS: `"/Applications/Library Workbench.app/Contents/MacOS/Library Workbench" health-check SOURCE --report FILE`
- Windows (Command Prompt): `"C:\Tools\Library Workbench\runtime\python.exe" -B "C:\Tools\Library Workbench\app\desktop_launcher.py" health-check SOURCE --report FILE`

Replace `SOURCE` and `FILE` with full paths and quote spaces. On Windows, keep the whole application together: the bundled console `python.exe` waits for the report and returns its exit status. The `Library Workbench.exe` GUI shortcut launches a separate windowless process and is not a scheduler command. Linux packaged checks default to `$XDG_DATA_HOME/LibraryWorkbench` or `~/.local/share/LibraryWorkbench`. On macOS, write the report and private working data outside the signed app bundle.

## Run it from a source checkout

The command is also a script in the source tree and needs Python 3.13 or newer with the packages in `requirements.txt`.

Linux and macOS:

```bash
cd /path/to/rekordbox-migration-helper
python3 -m venv .venv        # not needed when ./start.sh has already created it
./.venv/bin/python -m pip install -r requirements.txt
./.venv/bin/python health_check.py "$HOME/Library/Pioneer/rekordbox" --report "$HOME/library-health/health.json"
```

`$HOME/Library/Pioneer/rekordbox` is the usual folder on macOS. On Linux, give the folder of a copied or mounted library, or a collection XML.

Windows:

```bat
cd C:\Tools\rekordbox-migration-helper
py -3.13 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python health_check.py "%APPDATA%\Pioneer\rekordbox" --report "%USERPROFILE%\library-health\health.json"
```

A scheduler starts jobs in its own working directory, so give every path in full.

## Options

| Option | Meaning |
| --- | --- |
| `--report FILE` | Required. Where the JSON report is written. Missing parent folders are created. The file appears only when it is complete. |
| `--baseline FILE` | An earlier report of this source. A count above the count in that report, or a library without any track left, gives exit status 1. See **Compare with a baseline** below. |
| `--data-dir DIR` | The folder in which the private working copy is made. The default is the application's data folder: `LIBRARY_WORKBENCH_DATA_DIR` when it is set, otherwise `%LOCALAPPDATA%\LibraryWorkbench` on Windows, `~/Library/Application Support/LibraryWorkbench` on macOS and on Linux `$XDG_DATA_HOME/LibraryWorkbench` (default `~/.local/share/LibraryWorkbench`) for the portable app, or `.data` in a source checkout. |
| `--include-paths` | Adds the source path and the titles, artists and recorded paths behind the counts to the report. |

### What stays in the data folder

The working copy is a marked folder under `DIR/.temporary`, created for your account only on Linux and macOS. It is removed before the command ends, also when the check fails. `DIR` is created when it is missing. After a run, `DIR` holds an empty `.temporary` folder from this command and nothing else from it.

A stop request ends the run through the same removal. The command answers the termination request (`SIGTERM`: `kill`, `timeout`, a systemd stop, a shutdown), the hang-up request (`SIGHUP`: the terminal or session closes) and Ctrl+C. It removes its working folder, prints `health_check: The check was stopped before it finished.` on standard error and ends with status 2. Once the report is being written, a request no longer stops the run: the run ends with the status of its report. A repeated request while the folder is being removed, and any request while the process ends after the run, is ignored. A job that was started with `nohup` ignores the hang-up request and runs to its end. A request is answered when the file or database operation in progress returns, which can take a moment while a large database is checked. A request that arrives while Python is still loading the command (in tests, up to 0.15 s after the start) ends the process at once, without the line and before anything is created.

A forced kill (`kill -9`, **End task** in Windows Task Manager) or a power failure gives the command no chance to remove its working folder. The next run, or the next start of the application with the same data folder, removes it, as described in [temporary copies and shutdown](TEMPORARY-FILES.md). The working folder keeps its two marker files, `.lock` and `owner.json`, until everything else in it is removed. A kill in the last moment of the removal can therefore leave a folder with at most one marker file and no library data, which is not removed later. Windows has no termination request that this command could answer apart from Ctrl+C in its own console window, so treat a task that Task Scheduler ends as a forced kill.

The command can run while the application is open: each uses its own working folder.

## Exit status

| Status | Meaning |
| --- | --- |
| 0 | No check reports an issue. With `--baseline`, nothing is worse than in the baseline. |
| 1 | At least one check has the status `issue`, or at least one count is above its baseline count, or the library has no track left where the baseline had tracks. |
| 2 | The check could not run: the source is missing, unreadable or of an unsupported kind, the baseline cannot be used, the report cannot be written, the packages in `requirements.txt` are not installed for this Python, a module of the checkout is missing, or the run was asked to stop. One line on standard error gives the reason; a wrong or missing argument prints the usage instead. No report is written, and an earlier report at that location is left as it was. An internal error prints a traceback and also ends with status 2, so status 1 always means a finding. The status stays 2 when standard error cannot be written, for example to a log on a full disk. |

An issue gives status 1 on every run until it is resolved, also when the baseline already recorded it. A `review` status alone does not change the exit status.

The report is written before the summary is printed. When the summary cannot be printed, for example to a log on a full disk or to a closed pipe, the status stays that of the report, 0 or 1. One line on standard error says so, if standard error can still be written.

When a package is missing, the line names the module that could not be imported and asks for the packages in `requirements.txt`. When a module of the checkout itself is missing or out of date, for example after an interrupted update, the line says that the checkout is incomplete. Update it, or download it again.

A scheduled job often runs under another account than the one that owns the library. When the source, the report location, the data folder or the baseline lies in a folder that this account may not enter or read, the run ends with status 2 and a line such as `health_check: The source could not be read: Permission denied`. The line gives the reason of the operating system and no path.

### How the database copy is read

The private copy of a library folder is read in two passes, as in Source analyzer.

The first pass reads what the checks use, among them: the tracks with their titles, recorded and original paths, comments, dates, play counts, hot cue auto-load and analysis-updated values and the IDs that link them to other records, the names of artists, albums, genres and labels, keys, colours, playlist names and entries, cue comments and analysis file paths. After a failed database integrity check it reads only the IDs of tracks, artists, albums and playlists, the track titles and paths, artist and album names, cue comments and analysis file paths. When the first pass cannot read the copy, the run ends with status 2. The line names nothing that the library holds, because the reader's own message can quote a stored title, path or comment or the name of a table. It gives the module that could not be imported, SQLite's own text for a damaged file or a file of another kind, such as `file is not a database` or `database disk image is malformed`, or else the kind of error only. One stored text value that is not valid UTF-8 in what the first pass reads stops the whole check: `health_check: The private database copy could not be read: a stored text value is not valid UTF-8.`

The second pass reads what only the application uses, for example histories, My Tags, ISRC codes, record UUIDs, cue positions, the playlist tree and smart playlist rules. It runs only after the first pass has saved the track metadata. When it fails, also on a text value that is not valid UTF-8, the run prints nothing about it, writes its report and ends with the status of its checks. The metadata consistency count, and its findings with `--include-paths`, then leave out unusual values that the first pass sets aside: a year outside 1000 to 2999, a rating outside 0 to 5, a BPM or a duration below 0, and a value that is not a number or is infinite. For example, a rating of 7 stars is counted when both passes succeed and is not counted when the second pass fails.

## The report

By default the report holds statuses and counts only. It contains no title, artist, playlist name, file path or source location.

```json
{
  "report": "Library Workbench health check",
  "schema": 1,
  "tool_version": "<installed version>",
  "created": "2026-12-04T05:15:53+00:00",
  "depth": "quick",
  "source": {"kind": "library folder", "tracks": 6},
  "checks": [
    {"id": "database", "title": "Database integrity", "status": "clear", "count": null},
    {"id": "schema", "title": "Required database fields", "status": "clear", "count": 0},
    {"id": "relationships", "title": "Broken record references", "status": "issue", "count": 1},
    {"id": "duplicate_paths", "title": "Repeated recorded paths", "status": "review", "count": 1},
    {"id": "metadata", "title": "Metadata consistency", "status": "review", "count": 3},
    {"id": "audio", "title": "Audio availability", "status": "not_checked", "count": null},
    {"id": "assets", "title": "Analysis assets", "status": "not_checked", "count": null},
    {"id": "cloud", "title": "Cloud copy or move setting", "status": "unknown", "count": null}
  ],
  "issues": 1,
  "baseline": null,
  "exit_status": 1,
  "player": {"ffmpeg": true},
  "cloud_sync": {
    "last_sync_time": "2026-12-12 15:25:17.599 +00:00",
    "last_update_count": 751260,
    "local_update_count": 1115734,
    "max_usn": 751260,
    "pending_rows": 0,
    "pending_by_table": {},
    "complete": true,
    "services": [{"service_id": 2, "label": "dropbox", "tracks": 15269}, {"service_id": 0, "label": "local", "tracks": 11057}]
  }
}
```

| Field | Content |
| --- | --- |
| `tool_version` | The Library Workbench version, from the `VERSION` file. |
| `created` | When the report was made, in UTC. |
| `source.kind` | `library folder` or `collection XML`. |
| `source.tracks` | The number of tracks read, or `null` when the database could not supply track records. |
| `checks` | Each check of the quick scope with its status and count. `count` is `null` when the check has no count or was not made. |
| `issues` | The number of checks with the status `issue`. |
| `baseline` | `null`, or the time and version of the baseline report and `regressions`, the list of what is worse. Each entry gives the `check` (a check `id`, or `tracks`), its `title`, the `baseline` count and the `current` count. |
| `exit_status` | The exit status of the run: 0 or 1. |
| `database_statistics` | Pages, free pages and planner statistics of the database file. Information only. |
| `cloud_sync` | `null` for a library without Cloud Library Sync bookkeeping, or a collection XML. Otherwise, from `agentRegistry`: `last_sync_time`, `last_update_count` (the highest cloud change number received), `local_update_count`, `max_usn` (the highest change number in the synced tables), `pending_rows` and `pending_by_table` (rows whose `usn` is above `last_update_count`, so not yet uploaded), `complete` and `services` (tracks per `ServiceID`; `0` is labelled `local` and `2` `dropbox`, other values have no label). Information only: it never changes the exit status. Only these three registry rows are read; the sync credential stored in the same table is never read or reported. |
| `cloud_twins` | `null` when there are none. Otherwise the cloud entries (`/contents_…`) whose `OrgFolderPath` is the `FolderPath` of an active local entry, two entries for one file: `pairs`, `cloud_older` and `local_older` (by `created_at`), `differ` (pairs whose rating, BPM or key differ) and up to 10 `examples`. On the computer that holds the file the deck opens the local entry, while an XML import or a removal by path reaches the older one, so retire twins by selecting them. Information only. (#263) |
| `rekordbox_unreadable` | `null` when there are none. Otherwise the active entries rekordbox never read: `FileType` 0 and no `Length`, Sampler captures excluded. `count`, `cloud` (how many are cloud entries) and up to 10 `examples` with the entry's ID, title and file name. The file may be empty, cut short by a failed conversion, or not audio. The summary prints **Not read by rekordbox**. Information only. (#283) |
| `owning_devices` | Entries per owning device (`djmdContent.DeviceID`, with the name from `djmdDevice` where present): `device_id`, `name`, `tracks` and `service_tracks`. Another device's local entries keep its paths and can look missing here, and rekordbox's own XML export covers only this database's entries. The summary prints an **Owners** line when there is more than one. Information only. (#254) |
| `player.ffmpeg` | Whether an FFmpeg that the player bar could use was found in the environment the run had: its `PATH`, `WORKBENCH_FFMPEG` and the usual install folders (see [Decoding with FFmpeg](TRACK-PLAYBACK.md#decoding-with-ffmpeg)). A scheduler can start the job with another `PATH` or user than the desktop app, so the app on the same computer may find a different answer. It does not change the exit status. The report does not say where FFmpeg was found. |

The statuses are those of the integrity checker: `clear` (no finding in the captured scope), `issue`, `review` (a candidate or quality gap to look at), `unknown` (the evidence is insufficient) and `not_checked`.

The printed summary repeats the check titles, statuses and counts, the last Cloud Library Sync and the changes not yet uploaded (when the library has that bookkeeping), whether FFmpeg was found for the player, and the result. It never shows library content or a path.

### With `--include-paths`

The report then also holds `source.path` and a `findings` list:

- one entry for each metadata consistency finding (`"check": "metadata"`), with its `section` (`missing`, `implausible` or `variant`), the fields or values concerned and, where the finding concerns one track, its `track_id`, `title`, `artist` and recorded `path`;
- for a library folder, one entry for each group of tracks recorded with the same path (`"check": "duplicate_paths"`), with the `track_id`, `title`, `artist` and `path` of each track.

A path is given as the library records it; a collection XML records a file URL. The capture holds only a count for broken record references, so they are not listed. When a database fails its integrity or required-fields check, no track records are read and `findings` is empty.

Such a report contains private library data. Keep it where only you can read it.

## Compare with a baseline

Create the baseline with a first run without `--baseline`, then pass that file on later runs:

```bash
./.venv/bin/python health_check.py /mnt/library/rekordbox --report /home/dj/library-health/baseline.json
./.venv/bin/python health_check.py /mnt/library/rekordbox --report /home/dj/library-health/health.json --baseline /home/dj/library-health/baseline.json
```

These counts are compared. A count is worse when it is higher than in the baseline.

| Check | What the count is |
| --- | --- |
| `schema` | Required track fields that the database lacks. Library folder only. |
| `relationships` | Library folder: rows that refer to a track that is absent or deleted. Collection XML: playlist entries that match no single track. |
| `duplicate_paths` | Groups of tracks recorded with the same path, ignoring letter case and the direction of slashes. Library folder only. |
| `metadata` | Tracks without a title, artist, album, genre, year or BPM, plus year, BPM, rating and duration values outside the review thresholds, plus groups of artist, genre or album names that differ only in case, spacing or Unicode form. |

A count that is `null` in either report is not compared. Database integrity has no count: a failed integrity check is an issue and gives status 1 by itself.

The number of tracks is recorded and compared in one case only. A library folder without any track is worse than a baseline that had tracks: the run ends with status 1, `regressions` lists it as `tracks` and the summary prints, for example, `Baseline: Tracks fell from 5000 to 0`. Every count of an empty library is 0, so no check would report that loss. A smaller number of tracks is not judged, because tracks are also removed on purpose. A collection XML without tracks cannot be read and ends the run with status 2.

The baseline must be a report of this command for the same kind of source. A missing or unreadable baseline, a file of another kind, or a baseline for a collection XML when the source is a library folder (or the reverse) ends the run with status 2 before the source is read.

A report written with `--include-paths` records where its source was. Such a baseline is accepted for that source only: with another library folder or another XML file the run ends with status 2 before the source is read. A library folder and the `master.db` in it are the same source. A report written without `--include-paths` records no location, so the command cannot tell whether it belongs to this source: a baseline of another library of the same kind is then compared without notice. Keep one baseline file for each source, and create a new one after a library moved to another folder.

`--baseline` and `--report` may name the same file: the baseline is read first. Each run then compares with the run before it, so a count that rose once is accepted on the next run. Keep a separate baseline file and replace it deliberately to keep a fixed reference. After an upgrade of Library Workbench, create a new baseline, because a later version can count differently.

## Schedule it

### cron

```cron
# Every day at 07:30. The summary is mailed only when the status is not 0.
30 7 * * * /home/dj/rekordbox-migration-helper/.venv/bin/python /home/dj/rekordbox-migration-helper/health_check.py /mnt/library/rekordbox --report /home/dj/library-health/health.json --baseline /home/dj/library-health/baseline.json > /home/dj/library-health/last-run.txt 2>&1 || cat /home/dj/library-health/last-run.txt
```

cron mails whatever a job prints, when mail is set up for the account. The line above keeps the output of every run in `last-run.txt` and prints it only after status 1 or 2.

### Windows Task Scheduler

Save a small command file, for example `C:\Tools\library-health\health-check.cmd`:

```bat
@echo off
"C:\Tools\rekordbox-migration-helper\.venv\Scripts\python.exe" "C:\Tools\rekordbox-migration-helper\health_check.py" ^
  "%APPDATA%\Pioneer\rekordbox" ^
  --report "C:\Tools\library-health\health.json" ^
  --baseline "C:\Tools\library-health\baseline.json" ^
  >> "C:\Tools\library-health\health.log" 2>&1
exit /b %ERRORLEVEL%
```

Register it once, as the Windows account that owns the library:

```bat
schtasks /Create /TN "Library Workbench health check" /SC DAILY /ST 07:30 /TR "C:\Tools\library-health\health-check.cmd"
```

Task Scheduler shows the exit status in **Last Run Result**: `0x0`, `0x1` or `0x2`. `health.log` collects the summaries.

## What it does not check

- **Audio files.** No audio file is looked for or opened. Audio availability is always `not_checked`. Use **File health** or **Media inventory** in the application.
- **Analysis files.** Waveform and beat grid files are not inventoried. Analysis assets are always `not_checked`. The **Deep** scope of the integrity checker in the application covers the folders you select there.
- **The live database.** The integrity result describes the private copy made at that moment, not the database rekordbox has open.
- **A collection XML beyond its own content.** XML cannot establish database integrity, required fields or repeated recorded paths. These three checks are `not_checked` for an XML source.
- **The cloud Copy or Move setting.** It is always `unknown`: paths and database rows cannot prove it.
- **Duplicate audio, cues, beat grids, ratings or exports.** The command does not compare audio or two snapshots and does not verify a backup or an export.
- **A library that lost some of its tracks.** Fewer tracks than in the baseline are not reported. Only a library folder without any track is.
- **Whether a baseline without a path belongs to this source.** Only a baseline written with `--include-paths` is tied to its source.
- **Legacy and device libraries.** A v5 `.edb` database and a USB or device export are not decoded. The run ends with status 2. Export the collection as XML in rekordbox and check that file.

There is no overall health score, and the command repairs nothing.

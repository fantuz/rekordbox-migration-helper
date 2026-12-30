# rekordbox library internals for clean-ups and merges

This chapter collects what a real clean-up showed about rekordbox's `master.db`, Cloud Library Sync and the rekordbox interface. Use it before you plan removals, merges or cue moves, and when you build a check on top of a library copy.

The evidence comes from one library on rekordbox 7.3.0 for Windows, 10–13 December 2026. It used Cloud Library Sync with Dropbox on three computers and an iPhone. The collection went from 39,278 entries to 26,326. Every step was checked against decrypted copies of `master.db` taken before and after. Behaviour on macOS, on other versions and with Google Drive was not tested. Details and raw numbers are in [#254](https://github.com/fantuz/rekordbox-migration-helper/issues/254), [#255](https://github.com/fantuz/rekordbox-migration-helper/issues/255), [#257](https://github.com/fantuz/rekordbox-migration-helper/issues/257), [#262](https://github.com/fantuz/rekordbox-migration-helper/issues/262) and [#263](https://github.com/fantuz/rekordbox-migration-helper/issues/263), and in the sibling notes [fantuz/recordbox#210](https://github.com/fantuz/recordbox/issues/210), [#211](https://github.com/fantuz/recordbox/issues/211) and [#212](https://github.com/fantuz/recordbox/issues/212).

## Copy the database correctly

- **Copy `master.db` and `master.db-wal` together**, from the same moment. A `master.db` paired with an older `-wal` gave "database disk image is malformed". Close rekordbox first, or take both files in one step and run an integrity check on the copy.
- **Pause sync first.** With sync on, rekordbox's agent reads the database in the background and later writes what other computers changed.
- **Never write to `master.db` directly.** All the changes described here were made through rekordbox itself. The database is only read.
- **Filter on `rb_local_deleted = 0`.** Removed rows stay in every synced table as tombstones (12,954 in `djmdContent` at the end of this clean-up).

## Tables and fields worth checking

| Table and field | What it holds | What to do with it |
| --- | --- | --- |
| `djmdContent.FolderPath` | The path rekordbox opens. A drive path for local entries; a cloud path for cloud entries (see below). | Match XML `Location` against it, and also against `OrgFolderPath`. |
| `djmdContent.OrgFolderPath` | For a cloud entry, the local path the file was uploaded from, on the computer that uploaded it. | rekordbox's XML import matches this path too. Two entries can answer to one path. |
| `djmdContent.ServiceID` | `0` for local entries, `2` for every Dropbox cloud entry in this library. | Use it with the path to classify an entry. The Google Drive value is not known yet. |
| `djmdContent.DeviceID`, `MasterDBID` | The device that owns the entry, and the database that created it. | Group by owner. A cloned computer shares both values with its source (#254). |
| `djmdContent.rb_file_id` | An NTFS file reference for the file on the computer that last located it: sequence number in the upper 16 bits, record number in the lower 48. Set on 11,307 of 26,326 entries. | Identifies a file on one computer only. Don't compare it across computers. |
| `djmdContent.StockDate` | The **Date Added** column in rekordbox. | `DateCreated` is the file's own date and `created_at` the row's. Don't swap them. |
| `djmdContent.Rating` | Stars, `0`–`5`. | XML uses `0`, `51`, `102`, `153`, `204`, `255` for the same stars. Convert both ways. |
| `djmdContent.FileType` | `1` MP3, `3` MP4, `4` M4A, `5` FLAC, `11` WAV, `12` AIFF, `16` AVI, `64` Sampler capture (`.rbsc`). `0` appeared on 62 MP3 and 5 MP4 entries, 66 of the 67 never analysed. | Treat `64` as Sampler material, never as a duplicate track. |
| `djmdContent.usn`, `rb_local_usn` | Cloud and local change numbers of the row. | See *Sync state* below. |
| `djmdCue` | Every cue: `Kind` `0` is a memory cue; `1`, `2`, `3`, `5`, `6`, `7`, `8`, `9` are hot cues A–H. | Automatic cues carry the comment `CUE(Auto)` or `1.1Bars`. Count them apart from manual cues. |
| `contentCue.Cues` | A JSON copy of the same cues, kept with `rb_cue_count`. | Expect it to change whenever `djmdCue` changes. |
| `contentFile` | The analysis files (`DAT`, `EXT`, `2EX`, `3EX`) and artwork of each entry, with their `Hash`, `Size` and local path. | Useful to find analysis files. It holds no hash of the audio. |
| `djmdSampler`, `djmdSongSampler` | Sampler folders and banks (`ParentID` tree), and the slots: `SamplerID`, `ContentID`, `TrackNo`. | Hold every entry a slot uses (see *Sampler*). |
| `djmdDevice`, `djmdProperty` | The devices that created entries; this database's `DBID` and `DeviceID`. | Cloud files live under `/contents_<DBID>/`. |
| `agentRegistry` | Sync bookkeeping, one row per `registry_id`. | Read only the rows named below. Don't read, print or store `agentCredentials`: it holds a sync credential. |

**Desktop analysis files hold no cues.** Their `PCOB`/`PCO2` sections were empty. On the desktop, cues live in `djmdCue` and `contentCue` only (#255).

## Cloud entries

A cloud entry has `ServiceID = 2` here. Three path forms appeared:

- **`/contents_<DBID>/<artist>/<album>/<file>`** for files rekordbox uploaded. The file name is not the original:
  - lowercased (15,164 of 15,262);
  - cut to 44 characters before the extension;
  - given a `(2)`, `(3)`… suffix when the name is already taken (9,062 of 15,262).

  So a `(n)` suffix in a cloud path says nothing about duplicates. Compare `OrgFolderPath`, size and audio evidence instead.
- **A path relative to the Dropbox root**, such as `/Album folder/Track.flac`, for tracks added from inside the Dropbox folder. `OrgFolderPath` then holds the local Dropbox path, for example `C:/Users/<name>/<Team> Dropbox/<Name>/Album folder/Track.flac`. These entries play normally and show a Dropbox icon. They are easy to mistake for missing local files.
- **`/Contents/Loopmasters/…`** for rekordbox's own demo tracks, with `ServiceID = 0`.

**Cloud twins.** A cloud entry whose `OrgFolderPath` equals the `FolderPath` of a local entry is a second entry for the same file (#263). The two drift apart: BPM, key label, rating and beat grid can differ.

- **On the computer that holds the local file**, loading the cloud entry opens the local twin, and cues set in the deck are saved to the local entry.
- **On a computer without the local file**, the cloud entry opens as itself and keeps the cues set on it. That is how 18 hot cues were placed on four cloud entries.

## Sync state

`agentRegistry` holds three useful rows:

- `lastSyncTime` (`date_1`): the last completed sync.
- `lastUpdateCount` (`int_1`): the highest cloud change number received. After a complete sync it equals `max(usn)` across the synced tables.
- `localUpdateCount` (`int_1`): the local counter. It is at or above every `rb_local_usn`.

**An edit has reached the cloud when its row's `usn` is at or below `lastUpdateCount`.** Check that before you change the library on another computer, and after a clean-up before you call it done. Since 1.6.0 the Source analyzer and the [health check](HEALTH-CHECK.md) report these counters and the rows not yet uploaded, reading only these three rows. Removals replicate: **Remove from Collection** on one computer removes the entries everywhere, whoever owns them (#254).

## Sessions, closing backups and received changes

- **rekordbox writes `master.backup.YYYYMMDD.db` when it closes.** It writes one per day, and a later close that day overwrites it. The file's modification time is the close time. Each backup holds `localUpdateCount` and `lastUpdateCount` as they were at that close, so the rows a session wrote or received have a local write counter between two backups' `localUpdateCount`.
- **No start time is recorded.** At start, rekordbox 7.3.0 wrote `networkAnalyze6.db` and `automixPlaylist6.xml` (both 16:35:24 on 13 December). `automixPlaylist6.xml` was written again at 18:40:21, just before the close at 18:40:33, so only the earlier of the two is a start.
- **Received changes keep their original time.** A change made on another computer arrives with that computer's `updated_at` and a new local `rb_local_usn`. Changes received at start come as a burst: their `updated_at` is before the start, though their counter is in the new session.
- **Nothing logs removals.** Neither the database nor rekordbox's folders keep a log of who removed what. The removed rows themselves (`rb_local_deleted=1`, with `updated_at` and `rb_local_usn`) and the closing backups are the record. [Library history](LIBRARY-HISTORY.md) reads them.

## Moving cues and ratings

| Route | What it changes | Which entry it reaches |
| --- | --- | --- |
| XML **Import To Collection** | Rating, the whole cue set, beat grid and BPM, key and play count, all replaced by the XML values. | The entry created first among those matching the path, by `FolderPath` or `OrgFolderPath`. That may be a cloud twin. |
| Setting cues in a deck | Only the cues set. With quantize on, each cue snapped to the beat grid, 0–9 ms from the time asked. | The local twin where it exists on that computer, otherwise the loaded entry. |
| Direct write-back | Whatever is written. rekordbox fills the cue seek fields from the time alone: `InFrame = floor(InMsec × 0.15)` (fantuz/recordbox#210). | The row written. Not used here. |

**Copy cues by time only between entries that share a beat grid.** Copies of one recording are often analysed differently. Among 50 duplicate pairs, the first beat differed by up to 209 ms, and one pair of byte-identical twins had grids half a beat apart. Convert positions through the grids, or re-check each cue, when the grids differ.

**Read cues from `master.db`, not from an XML export.** rekordbox's own export left out automatic cues that the database has, and once added cues it doesn't have (#255).

## Beat-grid times in the analysis files

**A beat's time is truncated, never rounded.** rekordbox places each beat at a whole-number position `pos` on a sample lattice and divides it by the lattice unit, `unit`, which is the sample rate or a quarter of it. The DAT's `PQTZ` and the EXT's `PQT2` table hold one value split in two:

```
us = pos * 1_000_000 // unit      # microseconds, floor
PQTZ ms = us // 1000              # whole milliseconds in the DAT
PQT2 fraction = us % 1000         # the remaining microseconds in the EXT
```

Rounding instead of truncating matched only about half of the reference beats. This rule comes from [Beatgrid Reconstruction](https://github.com/fantuz/rekordbox-beatgrid-reconstruction) (README and `writer.py` at `f5bd328`), which reproduced every timestamp of its three reference tracks with it. Workbench's 1 ms **Shift a beat grid** changes whole milliseconds only and, like rekordbox, empties the fraction table rather than rewriting it (#278).

**The header shift.** `PQTZ` also carries a signed shift in milliseconds. Workbench and Beatgrid Reconstruction add it to every stored time. Prolink sends the stored whole milliseconds on the wire (fantuz/recordbox#221). In every grid edit captured in rekordbox 7.3.0, a whole-grid shift or **Set 1.1** kept this shift at 0 and moved the stored times by whole milliseconds instead (fantuz/recordbox#243, 18 December 2026).

A beat stored at 100 ms with a +414 ms shift is read as 514 ms, or 514.999 ms with a matching 999 µs fraction. Workbench requires the DAT and EXT to have a single identical `PPTH` media path before it uses a fraction or bar origin. With a missing, unreadable, repeated or different path, grid comparisons use DAT milliseconds alone. [Recordbox's classic importer](https://github.com/fantuz/recordbox/blob/abac788fe3c6c9f0ea1ff9fd2e21d500bd988e74/docs/ANLZ-IMPORT-INTEGRITY.md) also applies the signed shift once and then adds the matching `0x01000002` fractions.

With a −166 ms shift the same beat lies at −66 ms (−65.001 ms), before the start of the audio. Workbench keeps such a beat when it reads, compares and hashes grids (#278). The XML format documents no negative start time, so when Workbench rebuilds a track's `TEMPO` list from the DAT it leaves those beats out, keeps the beat-in-bar numbers of the rest, and the export report counts them (`grid_beats_omitted`). **Shift a beat grid** refuses a grid outside the unsigned 32-bit millisecond range even if a nudge would bring it back in range. Recordbox leaves a grid with negative effective times unimported to protect phrase indices. We still need captures of how rekordbox handles beats before zero and whether it applies fractions together with a nonzero shift.

## Removing entries

| Route | Reaches | Watch out for |
| --- | --- | --- |
| **Remove from Collection** (selected rows) | Every synced computer. | For cloud entries the dialog adds a checkbox that also deletes the files from Dropbox or Google Drive. |
| **File → Display All Missing Files**, then **Delete** | Every synced computer. | It lists only missing entries whose owner is this computer. Other computers' entries and cloud entries on Dropbox-relative paths were not listed. Its confirmation suggests **Ctrl + Delete**. |
| XML playlist, then **Remove from Collection** on that playlist | Every synced computer. | rekordbox picks the entry for each path, so guard every path first (#262). |

**The Dropbox checkbox keeps its last state.** After one removal with it ticked, it was still ticked at the next removal. Look at it every time. Ticking it brings a second warning that files not stored locally or externally will be deleted for good. Here it was ticked only for cloud copies whose size matched the copy kept (1,470 entries). Two points were not checked:

- whether the files really left Dropbox;
- whether a computer that holds the original file of a cloud entry also loses it.

Until that is known, tick it only for cloud copies whose original file is on no computer, and never for twins.

**Import Playlist confirmed the guard of #262 again.** Five lists with one active entry per path (299, 1,509, 359, 1,470 and 358 paths) imported exactly the planned entries. A list of 189 paths shared with other entries received the oldest entry each time. No new entries were created. Select all in the imported playlist with **Ctrl + A**, remove, then check by ID.

## Sampler

The Sampler uses ordinary collection entries:

- 50 active `djmdSampler` rows hold folders and banks such as *DRUM PACK1*, *Capture* or user banks.
- 336 active `djmdSongSampler` slots point at 336 entries, all WAV:
  - 212 under `Music/rekordbox/Sampler`, as local files or as cloud copies of them;
  - 124 under `Music/PioneerDJ`, each at most 7 seconds long.
- Drum captures are separate entries of `FileType` 64 (`.rbsc`). None of the six was in a bank.

**Uploading creates duplicates of sampler sounds**: a cloud copy such as `/contents_<DBID>/unknownartist/unknownalbum/noise(2).wav` with the Sampler file as `OrgFolderPath`. Banks point at the local copy or at the cloud copy. A duplicate rule by name, size and length finds these pairs and would remove slots in use: 40 in the first duplicate round, 15 in the second, and 40 local twins in a planned removal of local copies. Hold every entry that `djmdSongSampler` uses. Since 1.6.0 Workbench does: such an entry is the suggested keeper in Duplicate review and can't be merged away, the native export checks it again, and Collection cleanup lists it as **Sampler slot**. What rekordbox does with a slot whose entry is removed was not tested.

## Duplicates: grouping, proof and holds

**Candidate groups** used three keys: title, artist and rounded length; size and length; or the file name without a `(n)` suffix, with length. On cloud paths the third key only works on `OrgFolderPath`, because of the renaming above.

**Analysis files can confirm that two entries are the same audio.** The overview waveform `PWAV` has 400 columns, each with a height from 0 to 31 in its lower five bits. Among 50 candidate pairs (25 with the same size, 25 with different sizes):

- `PWAV` was byte-identical in 33 pairs and the beat grid `PQTZ` in 32.
- The mean height difference stayed at or below 1.04 for pairs of the same size and 2.09 for different sizes.
- BPM differed by up to 1.63.

For contrast, the same entries were paired with each other outside their groups: 4,801 unrelated pairs. Their median difference was 7.36. Only 21 stayed below 2.5, and each of those involved a clip of a few seconds (one-second drum captures, four-second recordings) or two tracks whose lengths differed by minutes. None of the 21 had both entries longer than 30 seconds and lengths within 2 seconds. So use the waveform only together with matching length and BPM, and not for short clips. Workbench's exact fingerprint hashes `PWAV` and `PWV2`, so it confirms only the pairs whose waveform bytes are identical. Since 1.6.0 an XML+ZIP workspace also pairs same-titled tracks with these rules: a mean difference of at most 2.5, a lead-in of up to three columns, both tracks at least 30 seconds long and within 2 seconds of each other, and tempos that agree or are half or double.

**Hold an extra** when it:

- is in a playlist;
- is rated higher than the copy kept;
- is the only copy with manual cues;
- is used by a Sampler slot;
- shares its path with an entry that stays, so an XML list can't single it out.

**Keep ranking** used, in order: playlist membership, rating, manual cues, largest size, play count, a name without `(n)`, then the oldest entry.

## Other findings

- **AppleDouble files imported as tracks.** 78 entries pointed at macOS `._` files. They never analyse and can go.
- **Missing files differ per computer.** An entry owned by another computer keeps that computer's paths and looks missing here (#254). Decide missing entries on the computer that owns them.
- **XML preferences stay changed.** **Preferences → Advanced → Database → rekordbox xml → Imported Library** takes a file through an Open dialog and can't be set back to a file that doesn't exist. Hide the **rekordbox xml** tree again in **Preferences → View → Layout** after an import.
- **Not explored:** **File → Display All Duplicated Files**, My Tags, and the Google Drive value of `ServiceID`.

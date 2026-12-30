# Create your input files and restore an edited copy

**Before you start: keep a recent, untouched rekordbox library backup and collection XML outside the Workbench workspace. Keep your music safe too. Workbench works with copies; restoring a library in rekordbox can replace your current collection.**

For duplicate review and transformed exports you need **two files from the same library state**: a Backup Library **ZIP** and an Export Collection **XML**. Create them one after the other without adding, removing or editing tracks between them. The read-only Source analyzer is a separate option and does not require this pair.

Menu names below use the English rekordbox interface. Your version or interface language may show slightly different labels. The [official rekordbox manual](https://rekordbox.com/en/download/#manual) is the reference if a menu differs.

## 1. Save the ZIP backup

1. Open rekordbox on Windows or macOS. Wait for your collection and any pending sync to finish.
2. Open **File → Library → Backup Library**.
3. When asked whether to back up music files as well, **No is recommended for this analysis**: the backup is smaller and quicker. Workbench also accepts a backup made with **Yes**. Choosing No does **not** back up your audio; keep a separate copy of your music. When moving to another computer, preserve or transfer that music as well.
4. Choose a folder you can find easily, for example **Documents → rekordbox review**, and save the backup. Wait until it finishes. Keep the ZIP intact; do not extract it. A ZIP that was repacked or only partly copied can lack parts that rekordbox writes: without the analysis files Workbench has no waveform fingerprints, so Duplicate review in the workspace is empty and says why, and without `contents.xml` a native ZIP cannot be generated, so **XML + ZIP** export is refused with that reason. XML export still works. If rekordbox also creates a **rekordbox_bak** music folder, preserve that folder with the backup; the ZIP alone does not replace it.

This is the desktop library backup, not a USB device export. A backup without audio can still be large because it contains analysis data.

## 2. Save the XML export immediately afterwards

1. Without changing the collection, open **File → Export Collection in xml format**.
2. Save the XML in the same folder as the ZIP, for example as **collection.xml**. Any filename is accepted.
3. Wait for the export to finish. You now have two different files: one ending in **.zip**, the other in **.xml**.

If you want beatgrid information in the XML, check **Preferences → Advanced → Database → rekordbox xml → Export BeatGrid information** before making the pair. The ZIP contains native analysis; the XML is not a complete replacement for the native backup.

For Cloud Library Sync with **Dropbox or Google Drive**, export from the computer holding the intended collection. rekordbox may omit cloud tracks belonging only to other computers or mobile devices from XML. A matching pair can therefore have different XML/native track counts; Workbench shows the scope and validates IDs rather than assuming the counts must match.

### How XML playlists identify tracks

An XML playlist can refer to a track by ID (`KeyType="0"` or no `KeyType`) or by its collection location (`KeyType="1"`). The collection must appear before playlists that use locations. Workbench compares decoded locations using the spelling and case of macOS and other POSIX paths. For Windows drive letters and UNC paths it ignores case. The computer running Workbench does not determine the matching rule.

When rebuilding a track from the ZIP, Workbench preserves the server and share of a Windows network path in the XML file URI. A backslash inside a macOS filename stays part of the filename, encoded as `%5C`.

If a location matches several collection entries or none, the Source analyzer reports the unresolved reference and marks playlist coverage incomplete. It also flags unsupported key types. These references block XML and paired exports. Check the affected playlist and collection paths in rekordbox and capture a fresh pair. If the conflict comes from a staged move, choose a distinct destination or undo that move.

## 3. Load and review in Workbench

1. Open **Files & workflow → Import XML + ZIP**.
2. Under **Choose files**, select your ZIP and XML, then choose **Copy files and analyze**. Copies stay on this computer; the original files are unchanged. Large backups need space for these copies and a new output ZIP.
3. Alternatively, **Use existing files** reads the two originals at their full paths without another large input copy. Leave them unchanged and available while you work.
4. Review duplicates, references and the proposed changes. In **Prepare export**, review **Exported references**: the target follows the recorded source paths, or your explicit Windows/macOS selection for an ambiguous source. This selection does not convert paths; review deliberate reference changes separately. Confirm that your separate untouched backup exists, then choose **Generate XML + ZIP together**. If the export card reports staged merges with XML-only cues, a native ZIP cannot include them: choose **Unstage these merges** there, or export the XML separately. See [independent export verification](EXPORT-VERIFICATION.md).
5. Keep the generated files and **report.json**. Read the report before attempting a restore. The output is a working copy; file validation does not prove every rekordbox feature will restore correctly.

## 4. Restore the generated ZIP — test first

**Use a separate test computer or operating-system user profile first. Restoring may replace that profile's current rekordbox collection. Keep Cloud Library Sync paused on the test instance.**

1. Download or locate **edited-library.zip** from **Completed exports**. Do not extract it.
2. Open the test instance of rekordbox and choose **File → Library → Restore Library**.
3. Select **edited-library.zip**, open it and follow rekordbox's confirmation prompts. Let the restore finish, including any requested restart.
4. Check track counts, playlists, ratings, memory/hot cues, loops, beatgrids and playback. Check file references: a library backup without music cannot supply missing audio. A move to another computer may require relocation to the new music folders.
5. Keep your original backup until you have checked the restored library and decided how to reconcile cloud synchronization. See the [restore checklist](RESTORE-TEST.md).

Workbench never overwrites the running rekordbox library itself. The restore above is an action **you choose inside rekordbox**.

## Alternative: import the XML

**Choose this route instead of a native ZIP restore. Do not import the XML again after a successful ZIP restore.** XML contains a narrower set of library information and does not carry the audio or all native features.

1. In rekordbox, open **Preferences → Advanced → Database**. In **rekordbox xml**, use **Imported Library** to select **edited-collection.xml**.
2. If **rekordbox xml** is hidden, enable it under **Preferences → View → Layout → Media Browser**.
3. Open **rekordbox xml** in the browser tree, then **All Tracks**. Review the tracks before dragging the wanted entries into **Collection**.
4. To import a playlist, expand its folder in the XML tree and drag it into the main **Playlists** section (or use the available **Import Playlist** command). Menu wording can vary by version. Importing a playlist doesn't update tracks already in the collection: to apply merged cues, ratings and grids to existing tracks, select the tracks in the **rekordbox xml** tree and use **Import To Collection** (see below).
5. Check counts and preparation in the test library before adopting it. The XML file is not an input for **Restore Library**.

### What the XML import changes in an existing collection

These points were measured with rekordbox 7.3.0 on a library that uses Cloud Library Sync ([details](https://github.com/fantuz/rekordbox-migration-helper/issues/255)):

- **Import To Collection** updates tracks already in the collection: select them in the **rekordbox xml** tree and run it. For each track, rekordbox asks whether to load the information from the XML. **Yes** replaces the track's rating, cues, beat grid, BPM, key and play count with the values in the file. **Don't ask me again** applies that answer to later imports too.
- **Import Playlist** leaves existing tracks unchanged. It adds one matching entry for each path. If two entries share a path, only one of them is added per import.
- **Tracks are matched by file path.** A cloud track also matches the local path it was uploaded from. When several entries match one path, rekordbox uses the entry **created first**. That can be a cloud copy rather than your local track ([cloud twins](https://github.com/fantuz/rekordbox-migration-helper/issues/263)).
- About a minute after an import, rekordbox writes to most of the imported tracks again. Count and compare after that.

## Sources and tested scope

The [official rekordbox 7 instruction manual](https://cdn.rekordbox.com/files/20260409151936/rekordbox7.214_manual_EN.pdf) documents backup/restore on pages 21–22, XML browsing on page 19, playlist XML import on page 45, and the File menu on pages 245–246. The [XML format specification](https://cdn.rekordbox.com/files/20200410160904/xml_format_list.pdf) describes exported fields. These formats do not imply that all desktop, cloud and device libraries are interchangeable.

Native transformed ZIP generation is currently limited to supported v7 inputs. The project has a user-reported successful Windows 11 restore, with the rekordbox version recalled approximately as 7.2.19; that report does not certify other installations or every restore scenario.

## Entries owned by another computer

With Cloud Library Sync on, `djmdContent.DeviceID` names the computer that owns each entry. rekordbox's own *File → Export Collection in xml format* writes only the entries the exporting computer owns. Cloud entries and entries owned by another computer are left out, so the `COLLECTION Entries` count can be well below the number of tracks you see. Importing another owner's `TRACK` on this computer matches nothing and creates a new entry. The source analyzer lists the owners with their track counts. An entry owned by another computer keeps that computer's paths, so it can look missing here while it is fine on its own computer. Removing a synced entry also removes it for its owner. (#254)

Cloud entry paths, cue moves, removal routes, the Sampler tables and sync bookkeeping are described in [rekordbox library internals](REKORDBOX-LIBRARY-INTERNALS.md).

## Behaviours of rekordbox that can look like changes or slowness

These were measured on rekordbox 7.3.0 for Windows. They are not caused by Workbench, and anything that compares two copies of `master.db` will see some of them as changes.

- **Right-click on many cloud tracks is slow.** With about 17,700 cloud entries among 39,278 selected tracks, the menu took about 3.5 minutes. With the cloud tracks left out of the selection it appeared at once.
- **Cloud Library Sync reads in the background.** With sync on, `rekordboxAgent` read about 190 MB of `master.db` every 30 seconds while nobody used the app. With sync paused, nothing was read. This is a second reason to pause sync before a clean-up.
- **Planner statistics make sync heavier.** Adding them made each sync pass about 2.8 times heavier. The health check reports them as information only and never as an issue.
- **Opening a track changes `CueUpdated`**, and loading it can rewrite its key label (for example from "Bm" to "10A").
- **About a minute after an XML import**, rekordbox writes to most imported tracks again: `CueUpdated` rises once more and empty text fields become NULL.
- **A copy of `master.db` can be inconsistent.** Paired with an older `master.db-wal`, it gave "database disk image is malformed". Copy both files from the same moment, ideally with rekordbox closed.

(#257)

## Entries owned by another computer

With Cloud Library Sync, one library holds entries owned by several computers (`djmdContent.DeviceID`, named in `djmdDevice`). Another computer's local entries keep its paths, so they look missing on this one. rekordbox's own **File → Export Collection in xml format** writes only the entries this computer owns: cloud entries and other owners' entries are left out. Importing another owner's track through XML on this computer matches nothing and creates a new entry. The Source analyzer and the health check report entries per owning device (`owning_devices`). (#254)

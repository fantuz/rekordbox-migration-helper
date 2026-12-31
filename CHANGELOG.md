# Changelog

## Unreleased

## 1.12.1 — 2026-12-31

- **Signed and notarized Mac downloads.** The Apple Silicon and Intel apps now carry a Developer ID Application signature and a stapled Apple notarization ticket. Gatekeeper can check the ticket even when your Mac is offline. macOS may still ask you to confirm the first launch.
- **Verify your download.** The [macOS first-launch guide](https://github.com/fantuz/rekordbox-migration-helper/blob/v1.12.1/docs/MACOS-FIRST-LAUNCH.md) shows how to check the signature and ticket. The release includes the ZIP checksums and a separate signature record for each processor.

This update changes how the Mac app is distributed. Existing workspaces stay in place. No library migration is required.

## 1.12.0 — 2026-12-30

### Playlists and transfers

- **Keep the right tracks in XML playlists.** Workbench resolves playlist entries by ID or location and preserves their order and repeats when tracks move or merge. Case-sensitive paths remain distinct. A missing or ambiguous location prevents an export from passing independent verification.
- **Check Windows filenames before a Serato transfer.** Preview and the downloaded manifest identify tracks that a Windows destination cannot accept. The draft omits their crate entries and never renames audio. Import in Serato remains unverified.

### Beat grids and USB checks

- **Check the track before using a companion grid.** Workbench compares the embedded media paths before trusting sub-millisecond timing. A grid nudge now checks timestamps before and after the edit and refuses grids that start before zero.
- **See what ProLink inspected.** When supported, OneLibrary track and playlist counts appear separately from classic counts. Detection, failed reads and successful inspections have distinct results. A warning about an unusable OneLibrary path keeps its diagnostic without exposing the rejected path. Physical playback still requires a device check.

### OneTagger

- **Review partial writes and deferred lookups.** Provider warnings and suggested retry delays survive the handoff. Staging still requires verified tags and explicit approval.
- **Keep manual selections within 2 MiB.** Large metadata now stays in Workbench when a compact file is needed. If the selected identities and paths alone exceed the limit, Workbench asks for fewer tracks.
- **Recover an interrupted write.** If a replacement cannot be verified, Workbench keeps the backup reference and identifies the file that needs review.

### Large libraries and navigation

- **Check the size before XML analysis.** Large declared track counts trigger a warning before processing. Loading another workspace releases the previous catalogue, and saving metadata now writes compressed data incrementally.
- **Navigate with fewer keystrokes.** Collapse sidebar groups you rarely use. Within a group, move with the arrow keys, Home or End and press Enter to open a view. All 28 destinations remain available.
- **Keep more bubble labels visible.** When a long name would cross the edge of a circle, Workbench tries shorter lines at the same text size.
- **Read more guidance in your language.** History and Intelligence reports, import errors, cloud connections, failed background tasks and OneTagger instructions use the selected interface language. Saved track titles keep their original text.

### Packaging

- **Intel Mac users need macOS 10.15 Catalina or later** for the direct ZIP. The previous minimum was 10.13. The Apple Silicon ZIP and the Homebrew cask still require macOS 11 or later.
- The four package builds now target CPython 3.14.11. The release checks compare each app’s measured version with the shared pin.
- Native builds use the upstream sqlcipher3 package. Each app must report a supported OpenSSL 3.5 LTS version for both Python and SQLCipher. Source installations retain the dependencies declared by pyrekordbox.

## 1.11.0 — 2026-12-19

### Beat grids

- **Byte-identical copies bring their beat grid with their cues.** When Verify local file bytes proves that two copies hold the same audio, a merge that gives the keeper cues now also gives it the retired copy's beat grid and BPM, so the cues stay on the beats they were set on. The proof needs each entry's own file, found by its recorded path: a file found by name and size proves nothing. The proof follows later comparisons: verifying after staging adds it to the staged merge, and different bytes or a new media scan remove it. The XML export writes the donor's own TEMPO list as rekordbox wrote it, or the grid of its analysis file, and the independent check decides on its own which grid each keeper should have and refuses a plan that loses a manual cue or empties a hot cue slot. The keeper's grid stays when the files aren't proven identical, when the keeper has manual cues of its own, or when you untick the box; a keeper's automatic cues such as 1.1Bars give way to the donor's cue of the same kind instead, listed by name and time, and a merge never empties a hot cue slot, and the inspector says which grid will be used and why. A native ZIP can't carry the grid yet and is refused; Prepare export lists these merges and can set them to keep the keeper's grid in one step. Merges staged by earlier versions are unchanged. (#255)
- **Check audio against its saved beat grid.** **Library lab → Health & coverage → Check audio against its beat grid** listens to one minute of each track you select in the loaded XML + ZIP workspace and compares the beats it hears with the grid saved in the backup. It reports **Matches**, **Offset** with the measured milliseconds (and a likely MP3 start delay), **Tempo differs** (half or double tempo named), **Looks like different audio**, or **Could not check** with the reason: no grid, no local file, an online-only cloud file, no FFmpeg or no model. Results are a saved evidence report with counts, a result filter and the JSON download; the check runs in the background with Stop, one track at a time, and changes nothing. It needs FFmpeg and a model that Workbench downloads only after you accept its licence: madmom's downbeat networks (folds 7 and 8, about 820 KB, CC BY-NC-SA 4.0, non-commercial use only), checked against pinned SHA-256 digests before they are read, stored in the data folder with their licence, and removable at any time. Workbench does not bundle them. The beat tracker is NumPy code from rekordbox-beatgrid-reconstruction (MIT) and madmom (BSD-3-Clause). One minute is compared, and accuracy on real music has not been measured against rekordbox grids. [Check audio against its beat grid](docs/AUDIO-GRID-CHECK.md)

### Clean-up through rekordbox XML

- **Opt-in rules for conflicting values.** In the pair inspector and the group panel, **Highest rating wins** settles rating conflicts, and **When donors disagree, the newest donor wins** settles a hot cue slot, a cue label or the beat grid between donors: the more recently edited of two manual cues wins a slot or label when both record an edit, the donor with the latest manual cue edit wins the grid, and otherwise the donor created last wins. A manual cue always beats an automatic one such as 1.1Bars, and the keeper's own cues are never overruled. Both rules are off by default, and the staged result lists which rule decided each value. (#255)

### Library checks and clean-up

- **The cloud-first keeper is a review setting.** **Suggest the cloud entry created first as the keeper**, next to **After cues, prefer**, turns the 1.10.0 suggestion on or off. It is on by default and saved with the workspace, and the inspector says when it is off. (#263)

## 1.10.0 — 2026-12-19

### Beat grids

- **Grids whose first beats lie before the start of the audio.** A negative header shift in a DAT can put the first beats before zero. Workbench used to refuse such grids: they had no grid fingerprint or comparison in Duplicate review, their sub-millisecond table wasn't checked, and an XML export that had to rebuild such a track's grid failed as a whole. They are now read, compared and fingerprinted like any other grid, and existing fingerprints don't change. The XML format documents no negative time, so a rebuilt `TEMPO` list leaves those beats out, keeps the bar numbering of the rest, and the export report counts them (`grid_beats_omitted`). **Shift a beat grid** still refuses such a grid, because rekordbox's handling of it has not been captured. (#278)
- **Cues set on the other copy's grid are pointed out.** When the copy to be retired gives the keeper cues and the two saved grids differ by more than 1 ms, the pair inspector says that the cues keep their times, so they may not sit on the keeper's beats (half a beat away in the twin pair of #263). The merge is not held and no cue moves. (#255, #263)

### Library checks and clean-up

- **The cloud twin created first is the suggested keeper.** For a local entry and the cloud entry uploaded from its file, Duplicate review now suggests keeping the cloud entry when it was created first. Every computer sees it, and an XML import of the file's path reaches it, so the local twin's cues and rating can move onto it before you retire the local twin by selecting it in rekordbox. When the local twin is older, or a creation time is unknown, the usual rules apply. (#263)

### Clean-up through rekordbox XML

- **A warning when an XML import would reach the copy you retire.** rekordbox updates the entry created first among those matching a path. When both copies answer to one path and the copy to be retired is the older one, the pair inspector says so: retire that copy in rekordbox before importing, or keep it instead. A native ZIP restore is not affected. (#255, #262)

### USB export checks

- **The original XDJ-1000 is listed with the classic players.** The deck-compatibility result now names the XDJ-1000 among the players that read the classic Device Library, as Recordbox does, from Pioneer DJ's 2014 announcement. A test checks Workbench's model list against a fixture that pins Recordbox's lists by their digest, so the two apps cannot drift apart unnoticed. (#246)

### Interface

- **The progress dialog speaks your language.** Job titles and progress texts, such as **Checking local file health** or **Reading XML track and cue records**, were always English. They now follow the selected language, and counts such as files checked so far use the local number format. Library lab checks and exports also have proper titles instead of internal names such as "Checking source_insights". (#196)
- **Larger text in the sidebar, notes and forms.** Text that was 10 or 11 px, in the sidebar, the header notes, small buttons, form captions, folder rows, notes and the source compatibility matrix, is now at least 12 px. Uppercase group captions and eyebrow labels keep their small caps; the toolbar's buttons and selects keep their size so the toolbar stays on one row, and dialogs are unchanged. (#251)
- **The cloud connectors sit under Cloud connections.** In the sidebar, **Google Drive connector** and **Dropbox connector** are indented under **Cloud connections**, so the Files group reads as four places. Each is still its own entry, in the same order. (#251)
- **Library bubbles says what Use loaded library will do.** After loading a collection XML, the empty map names the library and its track count, and says the snapshot is saved inside Workbench without reading audio or changing rekordbox. The **Prepare library** dialog says whether the insight snapshot is saved and the audio files are scanned, and the optional scan names how many tracks it would check. (#250)

### Large libraries, memory, and clearer messages

- **Library size limits follow one memory target.** The 2 GiB target now gives a supported library size of 190,000 tracks, from a measured 10.5 KB per track for reading a collection. The file-status cache keeps one pass over such a library, 190,000 observations instead of 100,000, so a second File health pass over a large collection reuses what the first one found. The performance guide lists the derived limits and the ones not derived yet. (#188)

### Stability and diagnostics

- **A second launch no longer fails on a damaged instance file.** When the running instance's address file held JSON of the wrong shape, starting Workbench again ended with a start-up error instead of opening the running one. (#252)

### Tests and builds

- **Each package runs the CPython pinned for it.** One file, `packaging/python-runtimes.json`, now names the exact CPython of every package, and the build scripts read it. Apple Silicon no longer takes whatever 3.13 the runner has. A release refuses a package whose app reports another version. Windows and both Macs stay on 3.13.17, the last 3.13 release with Windows and macOS builds; Linux is on 3.13.18. (#216)
- **Native versions are recorded and checked.** Each package's manifest now records, measured inside the app, the CPython, OpenSSL and SQLite it loaded, and the SQLCipher, SQLite and OpenSSL built into sqlcipher3. A release refuses a package that did not record them or falls below the minimums in [Compatibility](docs/COMPATIBILITY.md). The minimums are the versions 1.9.0 shipped, and they only stop a regression. (#217)
- **The published release is audited every week.** The weekly security check now downloads the latest release and audits the Python packages each platform's package actually contains, including Windows-only ones. It also checks the native versions those packages recorded. (#217)
- **Licence texts for the native libraries.** Every package now carries the licence texts of the native code it bundles: SQLCipher and OpenSSL inside sqlcipher3 on all platforms, OpenSSL 1.1.1, libffi, bzip2, liblzma, zlib and the GCC runtime on Linux, and ncurses on macOS. They are under `licenses/native/` and listed in `licenses/INDEX.json`. The build stops on a bundled library without a catalogued licence, and a release refuses a package whose listed texts are missing. THIRD-PARTY-NOTICES.txt has a new native-components section. (#218)
- **Coverage.** New tests cover the desktop launcher's start-up paths and the on-disk proof behind collection clean-up on every system. The line floor rises to 91% and the branch floor to 82%. (#252)
- **Untranslated progress text fails the checks.** A new job title or progress text without a catalogue entry fails the unit tests, and the JavaScript key check now also reads conditional branches and local translation helpers. (#196)

### Dependency updates

- Update tinytag to 2.3.3, and the Playwright browser-test dependency to 1.66.0, Hypothesis to 6.173.3 and Ruff to 0.17.7 (#287, #288, #289, #290).

### Documentation

- **What Set 1.1 does in rekordbox.** Captures in rekordbox 7.3.0 on three tracks, two of them with a populated `0x02000002` table, show that **Set 1.1** moves the beat nearest the playhead onto the playhead, shifts every stored beat by the same whole number of milliseconds and numbers bars from that beat. It empties a populated sub-millisecond table, keeping its revision, even when no beat moves. rekordbox left bytes 48–51 of the table at zero every time, so the 1.9.0 note that rekordbox stores the Set 1.1 beat there is not confirmed. Workbench still reports, checks and keeps a nonzero value in those bytes, which Recordbox and Beatgrid Reconstruction read as a bar start, but files written by rekordbox are not expected to carry one. See [Set 1.1 in rekordbox](docs/FORMATS-AND-STEMS.md#set-11-in-rekordbox).
- **How rekordbox writes beat times.** rekordbox library internals now gives the truncation rule for analysis timestamps (whole milliseconds in the DAT, the remaining microseconds in the EXT) and says what the header shift does and doesn't settle (#278). The XML import guide says that importing a playlist doesn't update existing tracks; use **Import To Collection** on the tracks instead (#255).
- **Which browser checks run where.** [Compatibility](docs/COMPATIBILITY.md) now lists the checks each browser engine runs, says the end-to-end integrity check runs in Chromium only, and says Safari's media playback is not tested on a Mac. A test keeps the page in step with CI. (#215)

## 1.9.0 — 2026-12-18

### Beat grids

- **How two copies' beat grids differ.** Duplicate review said only whether the saved grids agreed. The import now compares the grids of each candidate pair beat by beat, constant and Dynamic alike, including the sub-millisecond part when the EXT's table matches the grid, and the pair says whether every beat lies within 1 ms, whether bar 1 starts on another beat, whether one grid is offset by a constant time (in milliseconds and as a share of a beat, such as the half-beat case in #263), or whether one runs at half or double tempo. Each case is an evidence filter. A merge still keeps the keeper's grid, so this tells you which copy to keep (#255, #263). Workspaces saved by an older version need a fresh import.
- **An MP3's start delay is named.** rekordbox times an MP3 from its first frame, so the encoder delay and any header frame (10 to 71 ms) come before the music. When only the MP3 copy's grid is later by that much, Duplicate review says the music may line up and suggests checking by ear (#278).
- **Shift a beat grid works on the older table revision.** A rekordbox 7.3.0 capture showed that a grid shift on a track whose EXT has a `0x01000002` sub-millisecond table moves the stored beats and empties the table, keeping its revision, exactly as for `0x02000002`. Workbench now does the same instead of refusing these tracks, 14% of the tables in one rekordbox 7 library.
- **Set 1.1 bar starts are no longer called corrupt.** rekordbox stores the beat chosen with **Set 1.1** in bytes 48–51 of the EXT extended grid, and keeps it when an edit clears that table. Workbench treated those bytes as reserved, so such a track's EXT counted as corrupt in format reports, USB export checks and backup manifests, and **Shift a beat grid** refused it. Workbench now reports the bar start, rejects one outside the beat table, and keeps it when a nudge clears the table, as rekordbox does. Recordbox (fantuz/recordbox#233) and Beatgrid Reconstruction read the field the same way.

### Interface

- **The unsaved-edits prompt stays still.** Waiting for a choice in **Unsaved track edits** no longer counts as a slow request, so no Loading notice moves into the prompt after 200 ms and shifts its buttons under the pointer.

### USB export checks

- **Sub-millisecond tables are checked against their grids.** When a USB folder holds a DAT and its EXT, the analysis-file check compares the EXT's table with the DAT's beat records and counts tables that match, tables rekordbox cleared after an edit, and tables that disagree.

## 1.8.0 — 2026-12-14

### Player

- **A way to the file after a decode failure.** When the browser cannot play a file, the bar now shows **Open in default media player**, **Show in folder** (selects the file in File Explorer, Finder or the Linux file manager, and works when no player is set for the format) and, when waiting ran out, **Retry**. Focus moves to the first action. Without FFmpeg, a note links to the FFmpeg instructions and offers **Check again** after installing it, with no restart. (#280)
- **The cause is named.** The panel says when a file holds another format than its name says, when it does not look like audio, or when rekordbox could not read it either. (#280, #283)
- **The list remembers.** A track that failed in this session shows the media-player mark, and its Play button opens it in the default media player instead of failing again. (#280)

### Stability and diagnostics

- **Stop and clean up no longer rewrites the working database.** Clearing the MusicBrainz response cache ran `VACUUM`, which rewrote the whole database. On a 4.8 GB data folder each exit took over two minutes. The rows are now deleted in place with secure delete, and nothing happens when the cache is empty. (#281)
- **Less memory for one snapshot key.** Reading which capture a saved snapshot came from decompressed and parsed the whole snapshot. On a computer short of memory, a File health scan failed with `MemoryError`. Workbench now reads that key from the compressed text, in a few hundred kilobytes. (#282)
- **Running out of memory is handled.** A request that runs out of memory releases Workbench's caches, answers with a message that says so, and logs the request with the process's memory. (#282, #188)
- **A more useful log.** Each start logs the version, the memory budget and its source, and the computer's memory. Each automatic Library history capture logs its start, end, duration and track count, and a capture held for low disk space is logged once. (#282)

### Library checks and clean-up

- **Entries rekordbox could not read.** The Source analyzer and the health check count active entries with no file type and no length, which rekordbox never managed to read. The file may be empty, cut short by a failed conversion, or not audio. (#283)
- **Owners in Duplicate review.** Each copy shows whether it belongs to this computer or another one. This computer's copy is preferred as the keeper. Retiring another computer's copy is held unless you tick **Retire anyway**, because the removal reaches that computer after the next sync. (#254)
- **Cloud twins in Duplicate review.** A local entry and the cloud entry uploaded from its file are marked as one file, with which entry the deck and an XML import reach. (#263)
- **Safer relocation.** A destination that is already another library entry is refused, since two entries would share one file. Entries owned by another computer are not relocated. **Audio folders** spots one disk recorded under several drive letters and can map every letter to the same folder. (#256)

### Interface

- **A calmer surface.** Cards, tiles and buttons share one radius and a soft depth, the current page in the sidebar has an accent edge, and every control shows the same focus ring. Text in the duplicate review inspector and the footer, which was 8 to 10 px, is now 12 px. The media inventory search has a name for screen readers, dialog **Close** buttons look like buttons, and unverified counts step back from the known figures. (#251, #250)
- **Translations.** Genre family names and the suggested-keeper reasons are now translated, and more server messages have all 12 languages. English uses one style: "rekordbox" mid-sentence, British "colour". Durations use the interface language's units. A sentence built from fragments is now one message, and two messages about limits the code no longer applies are gone. (#196, #197)

### Tests and builds

- **Real FFmpeg on every desktop system.** CI installs FFmpeg on Windows and Apple Silicon macOS too, so the decoded-player tests run there, including a file under a path with spaces and non-ASCII characters. (#202)
- **Coverage.** New tests cover the clean-up routes' refusals. CI measures branch coverage with its own floor, and the line floor rises to 90%. (#252)
- **A checked Windows runtime.** The Windows build now stops unless the embedded Python matches its publisher's digest or a digest pinned in the build script, and a release refuses a Windows package without that check. (#217)

## 1.7.0 — 2026-12-13

### Library history

- **See how a library changed, and where.** **Insights → Library history** shows removals, playlists created, deleted or rebuilt, and edits over time. Each batch is marked **here**, **elsewhere** (received through Cloud Library Sync) or **unknown**, with the reason. A timeline of stacked bars uses colour for the kind and a solid, hatched or outlined fill for the label, so colour is never the only cue. A sessions band shows when rekordbox was open on this computer, and a stacked area shows local and cloud entries per day. See [Library history](docs/LIBRARY-HISTORY.md).
- **Labels come from the database itself.** Each capture of a modern `master.db` writes `history.json`. It holds removed entries, which rekordbox keeps as removed rows, and deleted playlists with their rows. Each one is labelled from its local write counter, its change time and the closing backups (`master.backup.YYYYMMDD.db`, written when rekordbox closes). rekordbox records closes, not starts, so a session whose start isn't known is shown as unknown rather than guessed. Each backup is copied once, read and deleted.
- **Batches you can check.** Each batch can be opened and exported as CSV. A removal batch counts entries that still have a copy. It can be compared by entry ID with a rekordbox XML, CSV or JSON plan, and checked against the attached Dropbox folder (metadata only: present, gone or not checked). A rebuilt playlist shows titles lost, duplicates collapsed and its cloud share before and after.
- **History in track details.** An entry of a saved capture shows when it was added, its playlist events, its removal with label, its remaining copies and Workbench's journal of its changes.
- **Automatic captures and Workbench's own journal.** Workbench captures the watched library once after it starts and after rekordbox closes, when `master.db` has been quiet for 5 minutes. It then records what changed since the previous capture. Captures never overlap, and there is a setting to turn them off.
- **One year of history, and a disk limit.** History data older than 365 days is removed. When less than 20% of the data disk is free, Workbench frees its own history data in a fixed order: temporary leftovers, older automatic captures, then the oldest journal events. Snapshots, saved captures and reports are never deleted. If space stays low, automatic captures pause and the view names the five largest items you keep.

### Cloud connections

- **A reviewed preview stays attachable for 30 minutes.** 1.6.1 dropped the attach token 2 minutes after the folder check, so **Attach this location** failed with HTTP 400 ("The attachment preview expired") after a longer read of the review. Attaching still re-checks the profile, the account, the collection, the folder's identity and the mappings. When a preview is older than that, **Attach** checks the folders again and says so. (#276)

### Clean-up through rekordbox XML

- **A guard before removing by XML.** rekordbox matches an XML `Location` against `FolderPath` and against a cloud entry's `OrgFolderPath`, and when several entries match it takes the oldest. In Library history, **Check against a plan** now says which planned entries can be listed safely: a path is listed only when every active entry on it is planned. It also lists blocked paths, paths shared by several planned entries (one pass each), and entries with no local path. **Download guarded XML playlist** writes the safe paths as one rekordbox playlist for **Import Playlist**. Check the result by ID after each pass. (#262)
- **Cloud twins are reported.** The Source analyzer and the health check count cloud entries uploaded from a file that a local entry still uses, say which of each pair is older, and count pairs whose rating, BPM or key differ. On the computer holding the file the deck opens the local entry, while an XML import or a removal by path reaches the older one. (#263)
- **Owners per device.** The health check reports entries per owning device, as the Source analyzer already did. The docs say that rekordbox's own XML export covers only the computer's own entries, and that another owner's entries can look missing. (#254)

### Interface

- **Accessibility.** In-page notices are no longer complementary landmarks, so only the sidebar is one. The duplicate pair list is a named region that takes keyboard focus. Documentation chapters start at the second heading level, so each view has one `h1`. (#249)
- **"1 track", not "1 tracks".** Thirteen places that built a count by hand now use the plural-aware message, with plural forms in every language. (#197)
- **21 more server messages translated** in the cloud attach flow, and the ceiling on untranslated messages drops from 1,044 to 1,020. (#196)

### Documentation

- [Library history](docs/LIBRARY-HISTORY.md): the labels, the start-time limit, automatic captures, retention and the disk rule.
- **Minimum browser versions:** Chrome or Edge 105, Firefox 110 and Safari 16.0, set by CSS container queries. (#215)
- **Large XML files in the browser explorer:** the page reads a collection XML in 256 KiB pieces with progress and cancellation, and has no size cap. (#275)
- **More tests** for the clean-up's cloud-folder detection: Dropbox `info.json` accounts and Windows sync-root registrations. (#252)
- rekordbox library internals: closing backups, the start-up files, and how received changes keep their original change time.

## 1.6.1 — 2026-12-13

### Cloud connections

- **Attach works when every mapped path was found.** The review step used to require a complete provider listing, so one unreadable name anywhere in the scanned Dropbox folders (a macOS `Icon\r` file is enough) or a listing that reached its page limit kept **Attach this location** disabled, even with every mapped track matched and nothing unverified. Attaching now needs at least one match, no ambiguous paths and no **Unverified** paths. A track that wasn't found while the listing stopped early still stays **Unverified**. (#271)
- **Unreadable names no longer leave tracks Unverified.** A Dropbox name with a backslash or control character, such as a macOS `Icon\r` file, can't be one of the collection's paths, so it no longer makes a preview or **Check remote files** inconclusive: a mapped track that isn't listed is **Not found**. The coverage still lists up to five such names, with their control characters written out, and how many were skipped. (#273)
- **The reason says what stopped the check.** When paths stay unverified, the review step names the listing's page or entry limit. The preview returns the listing's coverage. (#271)
- **Problem rows are visible in the review.** The review table shows six rows; when some tracks are unverified, missing or ambiguous, only two matched rows come first. (#271, #273)
- **rekordbox's cloud library is recognised.** Unmapped tracks recorded as `/contents_<id>/…` are counted separately from other unmapped tracks. For Dropbox, the review checks exactly two folders below the chosen one (`rekordbox/contents_<id>` and `contents_<id>`) and, when one exists, offers **Use this setup and preview again**, which sets the cloud folder, the local folder and the `/` prefix and previews again. Cloud path suggestions label these references Dropbox when rekordbox recorded its Dropbox service for them, and Audio folders offers each `/contents_<id>` prefix beside drives and shares. (#273)
- **Size differences are ranked.** All size differences are counted; the twenty largest are kept, largest first. A difference of a fifth or more, or a recorded path inside rekordbox's cloud contents folder, is marked as possibly a different recording. (#273)
- **A partial check says so.** The notification after **Check remote files** says "Cloud check partial" with the reason (a page, entry or folder limit, unreadable names, or an incomplete provider listing) instead of "Cloud check complete". (#220)
- **Status answers during a long listing.** Dropbox and Google Drive requests no longer hold the connection lock while they wait for the network, so the connection status, connect and disconnect respond during a long check. Token refreshes are still serialised, and a renewed token is never replaced by a late failure of the old one. (#220)

## 1.6.0 — 2026-12-13

### Sampler slots are kept

- **A track that a Sampler slot uses is never merged away.** In Duplicate review of an XML+ZIP workspace it is the suggested keeper (**Used by a Sampler slot**). A merge that would retire it is held with its own reason, and the native ZIP export checks the slots again before it writes anything. When both copies are used by slots, the pair stays separate. A cloud upload makes a second entry for every sampler sound, so these pairs are common in synced libraries. (#267)
- **Sampler drum captures** (`FileType` 64, `.rbsc`) are never offered as duplicates. (#267)
- **Collection cleanup names the protection Sampler slot** instead of a generic native library link. (#267)

### Duplicates confirmed from saved waveforms

- **Copies analysed separately are found too.** Besides identical preview fingerprints, an XML+ZIP workspace pairs same-titled tracks whose saved waveforms differ by at most 2.5 of 31 per column on average, with a lead-in of up to three columns. Both tracks must be at least 30 seconds long and within 2 seconds of each other, with tempos that agree or are half or double. Such pairs show **Saved waveforms agree within the tolerance**; the thresholds come from 50 real duplicate pairs and 4,801 unrelated pairs of one library, so treat the evidence as a lead to review. Sampler captures and tracks used by Sampler slots are never matched this way. Workspaces imported before 1.6.0 gain these candidates when they are imported again. (#268)

### Cloud Library Sync state

- **The Source analyzer and the health check report sync progress.** From `agentRegistry`: the last sync time, the highest change number received, the local counter, and the rows not yet uploaded per table. The analyzer adds a note when changes are waiting; the health check report gains `cloud_sync`, as information only, and the summary prints one line about it. (#269)
- **The sync credential is never read.** `agentRegistry` also stores a credential for Cloud Library Sync; Workbench selects only the three progress rows by name, and tests check that the credential never reaches a report or a saved file. (#269)
- **`ServiceID` 0 and 2 are labelled** local and Dropbox in captured evidence, as measured with rekordbox 7.3.0. Other values, Google Drive's included, stay unverified. (#269)

### Documentation

- **rekordbox library internals**: the `master.db` tables and fields to check before a clean-up, the three forms of cloud paths, sync bookkeeping, cue moves, removal routes and the Dropbox delete checkbox, the Sampler tables, and measured waveform thresholds for confirming duplicates. (#254, #255, #262, #263)
- The health check guide documents `database_statistics` and `cloud_sync`; the export checks describe Sampler slots.

## 1.5.0 — 2026-12-11

### Health check reports the database file

- **Free pages and planner statistics, as information.** The health check report gains `database_statistics`: pages, free pages and bytes, whether planner statistics are present, and indexes that lead with a column of 20 or fewer values in tables of 100 rows or more. They are never an issue and never a baseline regression. (#253)

### Documentation

- **What rekordbox's XML import changes** in an existing collection, and what it leaves alone. (#255, #264)
- **Entries owned by another computer**, and rekordbox behaviours measured before a clean-up: slow right-click on cloud tracks, background sync reads, planner statistics, rewritten key labels. (#254, #257)

### Large libraries, memory, and clearer messages

- **A memory budget for kept libraries.** Kept libraries and path caches share a budget of a quarter of the computer's memory (1–2 GiB by default). Choose 1–16 GiB in Saved investigations → Memory budget. Only the workspace in use and the one before it stay loaded. (#188)
- **Large libraries no longer thrash the path caches.** Libraries over 131,072 tracks now keep their parsed paths; repeated availability checks at 150,000 and 250,000 tracks are benchmarked in CI. (#187)
- **Read-only checks run beside a writing job.** File health, storage comparison, byte verification and quick exports use a second lane, so they no longer wait behind an import. (#191)
- **Start-up cleans unfinished import scratch folders.** Stale `.catalog-*` attempts inside workspace folders are removed. (#192)
- **Tag capture reads up to 50,000 files.** The limit was 5,000; the capture still names any files it left unread. (#189)
- **Duplicate review opens on evidence that has groups.** Library intelligence names the earlier and later snapshot, the Activity page offers Library lab and Library preparation for XML sources, focus follows every view change, DJ insights keeps its table full-width on laptops, and the Release year chart is labelled. (#193, #194, #195)
- **More messages translate.** Server errors carry a catalogue key and parameters, so they appear in the chosen language. Parameterised errors, common upload and import errors and the Library intelligence notes are translated; a test stops untranslated errors from growing. (#196)

## 1.4.0 — 2026-12-11

### Check USB exports against the right deck catalog

- **See which catalog each deck needs.** Library Lab → Checks lists exact AlphaTheta models by the export catalog they require (classic or OneLibrary) and reports each as missing, detected only or inspected. A catalog match does not confirm the USB filesystem, firmware, codec or physical playback, and unlisted models are not qualified.
- **Find cue evidence in analysis files.** When analysis is selected, Workbench also scans bounded, regular `PIONEER/USBANLZ` files on the same volume for recognised cue entries and reports observed, absent and indeterminate evidence separately. Counts refer to files, not unique cues or catalog tracks, and the scan does not decode OneLibrary. Source media is never changed.
- **Same deck-status wording as Recordbox.** The report keeps the original prolink schema 1 fields and adds `deck_compatibility` and `file_evidence`, so an older helper still works. On Windows, cue files are now checked with the real file identity instead of being refused.

### Edit track details without losing your place

- **Open the metadata editor from a title.** Click the playing title in the audition bar, or a title in File references, to open the editor for that exact source and track. Playback keeps playing and the export-reference action is unchanged.
- **One exit flow, no lost edits.** Esc, a deliberate click outside and × behave the same. With unsaved work you can Save (local Workbench edits only), Discard changes or Keep editing. A failed save keeps the editor open with your uncommitted fields, and saving on exit cannot write MP3 tags. The title and close button stay visible above the scrollable editor.

### See which computer owns each library entry

- **Source analyzer reports tracks per owning device.** Cloud Library Sync shares entries between computers and `djmdContent.DeviceID` names each owner. The analyzer lists owners with track counts and cloud or streaming counts, and notes that entries owned by another computer keep that computer's paths and are missing from rekordbox's XML export on this one. Libraries without `DeviceID` are unchanged. Labelling these entries in file checks and holding merges for them is still to come (#254).

### Documentation

- Windows setup tells you to verify Setup or the portable ZIP against `SHA256SUMS` before first launch and explains the difference between a matching hash and a publisher signature.
- USB helper setup names the correct Prolink CLI download and shows how to start source, Linux portable, macOS and Windows builds so the helper settings reach the app. The bundled guides are in English in every interface language, and the localization guide lists what to include in a report.

### Development

- Test tooling updated: Playwright 1.65.3 and Hypothesis 6.170.32. These are test-only dependencies and do not ship.

## 1.3.28 — 2026-12-09

### Know what the USB checker actually verified

- **Separate a clean local check from deck playback.** A zero-error report doesn't certify a player's decoder or its ability to browse, load, play or seek over LINK. The result includes a short on-deck checklist without starting a network connection.
- **Diagnose missing tracks without changing catalog paths.** The checker explains why filename case and Unicode spelling can differ across systems. It still checks classic Device Library read-only, detects OneLibrary by filename only, and downloads the original helper report unchanged.

### Recover cleanly from interrupted work

- **Retry a long audition without reopening the track.** A timed-out scan no longer counts as unsupported audio. Workbench reuses completed timing measurements for unchanged files and can stop some over-length scans early.
- **Find incomplete imports without risking original files.** Failed new imports clean up only their own unpublished catalogs. Interrupted catalogs found on a later launch can be reviewed and archived; published workspaces and original inputs stay intact.

### Make library actions easier to find and use

- If copying a path is blocked, Workbench selects the visible path for manual copying. Empty duplicate results show what to check next. Activity no longer presents an unrelated ZIP report for the chosen capture.
- Source selectors distinguish saved snapshots from captures and use consistent dates. Track counts use real locale plurals, and keyboard users can navigate rating stars and reach the release histogram.

### Keep large libraries responsive

- Discovery and Quick Export can finish alongside a long import or resume. One separate slot bounds report work; jobs that write to a library remain serialized.

- Playback availability reuses the shared library index instead of decoding a second copy of very large snapshots for each request.
- Dropbox and Drive inventory reads can recover from transient errors. An incomplete Drive check stays marked as incomplete and records why; metadata that wasn't returned is not treated as missing audio.

- Duplicate review can verify larger selected tracks without an unbounded read. Cleanup and inventory use the same hard read cap; the inventory check does not recall cloud placeholders.
- Export verification closes its source stream when it has read the collection marks, including when parsing fails.

### Make packaged builds easier to verify

- The shipped documentation index is checked against the actual bundled guides. An opt-in memory benchmark distinguishes sparse snapshots from those with cues, tempo markers and raw tags.

- Linux and macOS packages include original Python dependency notices and a checksum inventory. The macOS manifest records the OpenSSL version reported by its build interpreter.
- The Intel Mac build selects CPython 3.13.17 and checks that the frozen app uses the expected OpenSSL 3.5 series. It still checks the stated macOS floor; the runtime pin does not change the minimum OS on its own.
- CI adds real FFmpeg coverage for Windows and Apple Silicon, including paths with non-ASCII characters. Playwright's Linux WebKit tests do not substitute for native Safari coverage.

## 1.3.27 — 2026-12-08

### Find the USB export check directly in Exports

- **Check your USB before sharing it.** Open **Exports → USB export integrity** and select the folder containing `PIONEER`. The check is now visible at the top of Exports, without importing a library or opening Library Lab first.
- **Get there from your usual workflow.** The shortcuts in **Library Lab → Checks** and **Workflow map → Verification** open the same checker and move keyboard focus to the export path.
- **Same read-only checks and JSON report.** Workbench still uses your separately configured, checksum-verified prolink helper to check classic Device Library exports. It does not change the USB or contact players. OneLibrary is detected only by filename. See the [setup guide](https://github.com/fantuz/rekordbox-migration-helper/blob/v1.3.27/docs/USB-EXPORT-INTEGRITY.md). [#239](https://github.com/fantuz/rekordbox-migration-helper/pull/239)

### Keep reports recoverable and show what was checked

- XML analysis publishes the summary atomically. If an older report was cut off, **Saved investigations** now lists the incomplete capture so it can be archived. This does not remove unfinished XML + ZIP imports. [#192](https://github.com/fantuz/rekordbox-migration-helper/issues/192)
- Unreferenced-file tag capture tells you how many inventory files were left unread at its limit. File health uses readable English scan states instead of raw status codes. [#189](https://github.com/fantuz/rekordbox-migration-helper/issues/189) · [#197](https://github.com/fantuz/rekordbox-migration-helper/issues/197)

### Make the workbench easier to navigate

- Confirmations stay above the header, the DJ insights table gets the full workspace width on laptops, and keyboard users can skip to the current view or move straight to a newly selected view. [#195](https://github.com/fantuz/rekordbox-migration-helper/issues/195)
- Failed imports bring their error into view. Library intelligence only offers playlist, history and collection comparisons once the required inputs have been selected. [#193](https://github.com/fantuz/rekordbox-migration-helper/issues/193)
- OneTagger and audio-folder previews keep their request time limits on browsers that have AbortController but lack AbortSignal.timeout. [#215](https://github.com/fantuz/rekordbox-migration-helper/issues/215)

### Browse and audition tracks without changing views

- Combine local access, browser audition candidates, cloud location and personal stars in DJ Insights, the Bubbles and Tonality track lists, Library Intelligence results and Play History sessions. Each filter can keep or exclude its matches. Counts use results across pages and show how many rows match the other active dimensions before applying that filter. An audition candidate matches local-file and browser-format evidence, not a decoding test.
- Play with the same availability checks across these views. Where rating is available, personal stars stage edits in the selected library copy, without changing rekordbox or audio files. File Health also offers direct rating for eligible rows.
- A Dropbox download or hydrated placeholder shows the normal **Play** icon once Workbench verifies it can read the local file. The provider badge still identifies its origin. Synced-root playback retains the existing external-player confirmation.

### Clarify the selected library and find the right guide

- Collection context distinguishes a saved snapshot from a source capture even when their names match. The chip starts with the source name, preserves its text direction and shows the full label in its tooltip. [#194](https://github.com/fantuz/rekordbox-migration-helper/issues/194)
- The in-app documentation has stable chapter ordering and uses each guide's actual title. Maintainer notes sit under **Contributing**, and the README and health-check guide now distinguish the packaged commands from source checkout usage. The security policy reflects the current release line. [#201](https://github.com/fantuz/rekordbox-migration-helper/issues/201)

## 1.3.26 — 2026-12-08

### Check a USB export before you share it

- **Find missing files and broken references.** Open **Library Lab → Checks → USB export integrity**, or follow the link from **Exports**. Choose the folder containing `PIONEER`. The checker reports missing audio, unreadable classic Device Library catalogs, broken playlist references and missing analysis files. You can also check ANLZ file structure. It does not modify the export, decode audio or contact a deck.
- **See what was actually checked.** On a USB with both formats, the report checks the classic Device Library and flags OneLibrary by filename only. It does not open the OneLibrary database, compare the two catalogs or certify playback on any CDJ.
- **Keep a report for troubleshooting.** Download the versioned JSON report when you need to compare results or share a diagnosis. Review it before sending: it can contain export-relative filenames.

### Set up the optional helper

Workbench does not bundle or install prolink. Use a trusted standalone build that supports `doctor --json` schema version 1; older builds without `doctor` won't work. Configure the executable's absolute path and SHA-256 once. See the [setup guide for Windows, macOS and Linux](https://github.com/fantuz/rekordbox-migration-helper/blob/v1.3.26/docs/USB-EXPORT-INTEGRITY.md). The rest of Workbench works without the helper. [#237](https://github.com/fantuz/rekordbox-migration-helper/pull/237)

## 1.3.25 — 2026-12-07

### OneTagger playlist handoff

- **Keep the exact filename in the default M3U download.** Workbench now writes literal UTF-8 paths for current OneTagger on the same computer. Spaces, accents and literal percent sequences are preserved, so `First Mix.mp3` and `First%20Mix.mp3` stay distinct. Download a fresh playlist if you saved one with an older Workbench. [#233](https://github.com/fantuz/rekordbox-migration-helper/pull/233)
- **Legacy exports are still available on request.** For OneTagger 1.7.2, which decodes every path, the explicit `?format=legacy-percent` export downloads as `onetagger-selection-legacy-percent.m3u`. Use the default for current OneTagger. If you are handing off a selection on another computer or your library moved, use the structured Selection JSON workflow instead of a local-path M3U.
- **Reject invalid rows rather than writing an ambiguous playlist.** The regression cases cover neighboring files with space and percent spellings, Unicode, ordering, and Windows drive and UNC paths. Creating either M3U does not edit audio or library files. Selection JSON and report formats are unchanged.

### Rekordbox library fidelity

- **Show native cue colours on the waveform.** Workbench reads the explicit palette index from native captures. An RGB colour from a uniquely matched XML mark takes precedence. An unset index keeps the theme colour rather than assuming a Rekordbox preference. [#231](https://github.com/fantuz/rekordbox-migration-helper/issues/231)
- **Keep cue colours when rebuilding XML.** If there is no matching XML colour, use only the 11 palette values observed in Rekordbox XML. Six additional picker swatches are supported for display but are not added to XML. Independent verification checks the exported values and the report counts omitted colours.
- **Preserve MP4 and M4A format labels.** Tracks rebuilt from the native catalogue now export as `MP4 File` and `M4A File` for the two verified database codes. Unknown codes retain the existing donor fallback; the separate verifier rejects incorrect labels. [#232](https://github.com/fantuz/rekordbox-migration-helper/issues/232)

## 1.3.24 — 2026-12-07

- If Workbench stops during a OneTagger file write (closed, crashed or lost power), the next start removes the hidden partial copy (`.workbench-onetagger-….tmp`) it left beside the original and shows the write as interrupted instead of permanently running. The write controls stay usable. Originals that may already have been replaced are listed with their kept backups. [#185](https://github.com/fantuz/rekordbox-migration-helper/issues/185)
- The XML export keeps the hot cue colours of duplicate-merge keepers. Each rebuilt cue takes its colour and type from the input XML mark at the same slot and time: from its own track first, then from the keeper or a donor, so a native-only keeper takes its XML donor's colours. The native cue colour value is no longer turned into a wrong RGB value. A cue whose only colour is native is written without one and counted as `cue_colours_omitted` in the export report. Independent verification now checks colours against the input XML and fails when one is wrong or missing. [#205](https://github.com/fantuz/rekordbox-migration-helper/issues/205)
- A track that the XML export rebuilds from the backup database (a native-only merge keeper or playlist track) now carries its Composer, Remixer, Label, Colour, TrackNumber, DiscNumber and Kind. Values the database lacks are taken from the XML track it replaces. Independent verification checks each of these fields. [#206](https://github.com/fantuz/rekordbox-migration-helper/issues/206)
- On a full data disk, the page keeps its action token and its **Stop and clean up** button, and shows a translated notice with the data folder, its free space and **Retry**. Library lab, Duplicate review and Saved investigations open read-only instead of failing. Cached collection results and file statuses are skipped when they cannot be saved. Requests and background jobs that fail because the data disk is full or read-only now say so (HTTP 507) and name the data folder, instead of showing a generic error or raw `[Errno 28]`/SQLite text. [#221](https://github.com/fantuz/rekordbox-migration-helper/issues/221)
- Background operations are sturdier. An unexpected failure during an operation now shows a short reference that is also written to the application log with the technical details; the page no longer shows file paths or raw error text. If the page loses contact with the application for a moment, the progress dialog stays open, shows "Reconnecting…" and keeps following the operation for about a minute. After a reload it also follows again an operation that is still running. Cancel now takes effect promptly in folder comparisons, media inventories, XML reading and analysis, and Library lab checks, including while their findings are saved. An operation that finishes after Cancel is reported as cancelled unless it had already published its result, while MusicBrainz retrievals and report deletions still report what they completed. [#190](https://github.com/fantuz/rekordbox-migration-helper/issues/190)
- Pages are now served with a strict Content-Security-Policy. Only the app's own script files run, so an inline script or event handler hidden in a library value is refused. Plugins, other origins and a changed `<base>` are blocked too. Audio, waveforms, images and downloads keep working through `blob:` and `data:` addresses. The browser checks and the docs screenshot tool now fail on any policy violation. [#200](https://github.com/fantuz/rekordbox-migration-helper/issues/200)
- The Mac apps now state and enforce their minimum macOS: macOS 11 Big Sur or later on Apple silicon, and macOS 10.13 High Sierra or later on Intel. The build had bundled NumPy binaries that need macOS 14, so on macOS 12 or early macOS 13 the app quit at start-up. It now bundles the NumPy build made for the oldest supported version and fails if any bundled binary needs a newer macOS. `Info.plist` declares the minimum, so Finder explains the requirement instead of the app quitting. The Homebrew cask requires macOS 11 or later. [#210](https://github.com/fantuz/rekordbox-migration-helper/issues/210)
- Audio folder mappings now match a recorded folder by whole folder names. Before, when letter-case folding changed a name's length (for example `D:/Straße` against a recorded `D:/STRASSE/...`, or the same on a `//NAS/...` share), playback, File health and the cloud preflight could cut the relative path in the wrong place and look for the wrong local file. [#224](https://github.com/fantuz/rekordbox-migration-helper/issues/224)
- The desktop app keeps the same address when port 8765 is busy. It tries ports 8766 to 8774 in order before any free port, prints one line naming the port it chose, and uses that port again at the next launch, so the language, display options and layout the browser keeps for that address are no longer reset. On Windows the port is bound exclusively, so another program cannot share it. [#213](https://github.com/fantuz/rekordbox-migration-helper/issues/213)
- Tonality, Bubbles and DJ insights keep the answers they have computed for a saved snapshot, so going back to a view with the same filters is immediate. At 30,000 tracks a second visit took 1.2–1.5 s and now takes about 0.01 s. File health statuses are still the latest scan. Opening Share now sends one export preview request instead of two identical ones. The source benchmark holds a second visit to Tonality and Bubbles to 0.3 s at 33,000 and 100,000 tracks. [#199](https://github.com/fantuz/rekordbox-migration-helper/issues/199)
- The player bar now says **Measuring waveform…** while a track's waveform is read or measured, instead of showing an empty row that looked like a track without a waveform. The waveform, or **No waveform for this file**, then takes its place at the same height, and screen readers hear politely when the wait ends, without the focus moving. [#228](https://github.com/fantuz/rekordbox-migration-helper/issues/228)
- Independent export verification now compares every native table, not just the track, cue, playlist and relation tables. A change after the writer to My Tag or history rows, an artist used only as a remixer, or an unplanned artist, album, genre or label row now blocks the export. Artist, album, genre and label tables may gain only the rows that planned metadata edits add. The XML check rejects anything under the root other than `PRODUCT`, `COLLECTION` and `PLAYLISTS`, and any `COLLECTION` content other than tracks. `PRODUCT` must also match the rekordbox version recorded at import. [#207](https://github.com/fantuz/rekordbox-migration-helper/issues/207)
- DJ insights genre families now ignore accents: tags such as "Électro", "Tëchno" or "Electrónica" join the same family as their plain spelling instead of "Other / unmapped". A few common spellings in other languages ("Техно", "テクノ", "Дабстеп", "Électronique", "Elektro") are now recognised as well, and text search in DJ insights also ignores accents. [#198](https://github.com/fantuz/rekordbox-migration-helper/issues/198)

## 1.3.23 — 2026-12-06

- Native **ZIP** and **XML + ZIP** exports work again for libraries with cues. Since 1.3.19, any backup whose database held at least one cue was recorded as having no `contents.xml`, so these exports were refused and the message asked for a new Backup Library ZIP, which failed the same way. Workspaces saved by 1.3.19 to 1.3.22 are checked again against their backup ZIP when you export, and the record is corrected once the input check confirms it is the analysed file, so they do not need to be imported again. A backup that really lacks `contents.xml` is still refused with the same explanation; when the backup ZIP itself has gone, the message now says so. [#204](https://github.com/fantuz/rekordbox-migration-helper/issues/204)
- A data folder that is moved as a whole, for example restored to another disk or account, or the source `.data` folder moved to the portable location, keeps its saved workspaces. They stay available in **Saved sessions** and resume or reattach with their decisions, staged references and media search results. Before, the app asked for **Reattach originals** and then reported the saved review as unavailable. Originals kept in the data folder's `inputs/` folder, audio folder mappings inside the data folder, and the report and export folders shown in the interface follow the move. A copy made without file times (plain `cp -r`, exFAT) still resumes when the originals' content was recorded at import; their content is checked instead. A copied folder keeps audio folder mappings pointing at the original location while it exists. Paths are still saved in full, so an earlier release started on the same folder finds them after a rollback. [#208](https://github.com/fantuz/rekordbox-migration-helper/issues/208)
- The data folder now records the format of its working state.
  - A release started on a folder written by a newer release in a format it cannot read stops with a dialog that names that release, and exits with status 1. It no longer reads part of the folder.
  - Fields that a later release adds to a saved session are kept when the session is saved again.
  - A stored library document in a form from a later release is reported as written by a newer Library Workbench, and a damaged one as damaged. Before, these showed a raw JSON error or an unexpected error.
  - Every write to the working database names its columns, so a column added by a later release does not break writes after a rollback.
  - Several parts of the app opening a new or older working database at the same moment no longer fail with "trigger already exists" or "database is locked".
  
  [#209](https://github.com/fantuz/rekordbox-migration-helper/issues/209)
- **Stop and clean up**, a confirmed Ctrl+C and an operating-system termination request (SIGTERM) now remove the temporary analysis copies first, so they finish on a full disk. Clearing the MusicBrainz cache and writing `cleanup-last.json` come afterwards; if they fail, the result shows a warning and the app still closes. A termination request closes the app even when the copies cannot be removed, and the next start removes them. Workspace state, filter presets, media search results, storage audits and `cleanup-last.json` are saved as complete replacements, so a failed save on a full disk keeps the previous file and leaves no `.tmp` file behind. [#222](https://github.com/fantuz/rekordbox-migration-helper/issues/222)
- A desktop start that fails now shows a dialog with the reason, the data folder and, for a full or read-only disk, its free space. Windows shows a message box, macOS an alert, and a Linux desktop `zenity` or `notify-send`. On macOS and with `zenity` the dialog closes by itself after five minutes, so an unattended launch still ends. The desktop app does not start when its data disk has less than 32 MB free. A start that fails or is killed while setting up its temporary folder no longer leaves a folder behind that later starts never remove. Recovery removes only folders whose identity file is empty or cut short; a folder with any other identity is left alone. [#223](https://github.com/fantuz/rekordbox-migration-helper/issues/223)
- A Google Drive check no longer fails when a file or folder name contains `/` or `\`, such as `AC/DC - Thunderstruck.mp3` or `Rock/Metal`, which Drive allows. Workbench skips such names and counts them as unsupported, and the Google Drive page explains this beside the check time. Other tracks keep their evidence. A track not found in a folder that holds such a name stays **Unverified**, because it may be that file. Cloud connections lists such folders but does not open them; paste the link or ID of that folder, or of a folder inside it, to attach it. Preparing a download is no longer blocked by the name of another file in the same folder. [#219](https://github.com/fantuz/rekordbox-migration-helper/issues/219)
- The player bar no longer waits forever on "Loading audio…" when the browser neither plays a file nor reports an error. If the browser has not read the file's length 10 seconds after it was given the file, or after the last part of it arrived, the bar plays the file through FFmpeg when FFmpeg is installed. Without FFmpeg, the bar says that this browser could not decode the audio, offers **Open in default media player**, and keeps **Retry**, since the file may only be slow to arrive, for example from a network folder that is waking up. With FFmpeg installed, any file whose type the browser reports it cannot play now goes to FFmpeg at once, not only Apple Lossless, WMA and compressed AIFF-C. [#214](https://github.com/fantuz/rekordbox-migration-helper/issues/214)
- Audio folders can map music recorded on a Windows share, such as `\\NAS\Music` or `file://NAS/Music`. Enter `//NAS/Music` (at least the server and share) as the recorded folder, and the mounted or copied folder on this computer as the local folder. The share is matched as text, ignoring letter case as for drive letters, and playback, File health and Find missing files use the files in the local folder. Workbench never opens the share itself. A share still cannot be chosen as the local folder, or as the recorded root of a cloud attachment; there, the message now points to Audio folders. [#212](https://github.com/fantuz/rekordbox-migration-helper/issues/212)
- In the automated checks, a unit test that hangs now prints the stack of every thread and fails within about two minutes, as does a test that keeps the process from exiting. Before, the run waited until the 15-minute job limit cancelled it without a trace. The checks run the suite through `packaging/run_unit_suite.py`, which behaves like `python -m unittest`; `LIBRARY_WORKBENCH_TEST_TIMEOUT` changes the limit. Each unit-suite step has its own time limit, so the diagnostic files still upload after a hang. [#211](https://github.com/fantuz/rekordbox-migration-helper/issues/211)
- THIRD-PARTY-NOTICES.txt and the README now state the project's purpose, independence and trademarks: a personal, non-commercial project developed with the sibling project [fantuz/recordbox](https://github.com/fantuz/recordbox), not affiliated with AlphaTheta, and not meant to clone or replace licensed software. The statement is informational and is kept separate from the license terms; the MIT license and the third-party licenses are unchanged.
- The guides now show screenshots of the main views: the Workflow map before and after a library is loaded, Share & offline summary, DJ insights, Collection statistics, Tonality & tempo, Library bubbles, the track details panel, the player bar with its cues and waveform, the play button hints, a Duplicate review pair, Collection cleanup and File health. Two more show DJ insights in Arabic, right to left, and the Workflow map in Japanese at phone width. They use the light theme, with one dark example, and an invented library. A few guides also named the wrong place or label: the four goal buttons are on **Files & workflow**, not the home page; the player button is **Open in default media player**; and the Duplicate review option is **Recording groups**. [#203](https://github.com/fantuz/rekordbox-migration-helper/issues/203)

## 1.3.22 — 2026-12-06

- Long MP3 and ADTS files get a separate, bounded FFmpeg packet-scan budget. The scan retains exact sample counts and the packet positions used for waveform seeks, instead of rejecting a file because its estimated duration is slightly over the limit. [#180](https://github.com/fantuz/rekordbox-migration-helper/issues/180)
- The player can show explicit XML cue colours in a paired workspace when exactly one cue matches the native slot, cue type and timing. Ambiguous matches and native-only colour values still use the theme colour. This does not write to the library or claim a verified native rekordbox palette. [#174](https://github.com/fantuz/rekordbox-migration-helper/issues/174)
- Packaged Workbench exposes the existing read-only `health-check` command for scheduled checks without starting the browser or modifying the source library. The report and exit codes are the same as in the source checkout. [#158](https://github.com/fantuz/rekordbox-migration-helper/issues/158)
- Includes Dependabot's lxml 6.2.1 runtime update and Hypothesis 6.170.27 test update. [#142](https://github.com/fantuz/rekordbox-migration-helper/pull/142) · [#143](https://github.com/fantuz/rekordbox-migration-helper/pull/143)

## 1.3.21 — 2026-12-05

- Cue flags close together on the player waveform no longer cover each other. When cues are closer than 24 pixels, for example two hot cues half a second apart in a 10-minute track on a phone-width window, their flags move apart, and each can be clicked to jump to its own cue. A hot cue line stays at the cue's time, with its flag joined to it by a short bar; a memory cue or outlined triangle moves along the bottom edge, joined to a tick at its time. For a track with cues the waveform is now 48 pixels tall, so the flags at the top and the triangles at the bottom each have a 24-pixel row and a moved flag never covers a triangle, even when a hot cue and a memory cue are at the same time. When many cues are bunched together on a narrow player, the flags are packed closer and can overlap in part, but each keeps a part you can click. Hovering over a cue no longer brings it to the front, so the pointer can reach its neighbour. The player bar now leaves 16 pixels at each side, so a cue at the start or end of a track keeps its whole target 12 pixels from the edge of the window, where Firefox draws the page scrollbar over the page and takes the click.
- Changing the language while the player bar is open no longer puts its seek bar and focus back as they were when the language changed. The views reload first, and on a slower computer a cue chosen in the meantime lost focus and the seek bar went back to its old position while the time beside it stayed right. The player bar redraws itself in the new language and keeps its own state.
- The browser checks play, seek and draw the waveform of 8-, 24- and 32-bit integer, 32-bit float and six-channel AIFF in Chromium, Firefox and WebKit, as they did for 16-bit stereo. `docs/TRACK-PLAYBACK.md` no longer says these formats were checked in Chrome only.
- The player draws its seek handle itself, 16 pixels wide in every browser, so cues line up with it in Firefox and WebKit too. Firefox and WebKit on Linux drew a 20-pixel handle, which left a cue near the start or end of a track up to 2 pixels from the handle's centre. The browser checks now measure the handle on screen in all three engines and require each cue to be within 1.5 pixels of it.
- The player bar shows a waveform for MP3 tracks of any size or length. Until now, an MP3 larger than 12 MiB or longer than 10 minutes, such as a 320 kbps track of more than about 5 minutes or a long mix, showed no waveform. Without FFmpeg, Workbench now reads 120 short pieces spread over the time of the track, at most 2.8 MiB in all whatever the file size, and measures the level of each. For a variable-bitrate MP3 it uses the table the encoder writes at the start of the file, so a quiet intro or breakdown appears at its time and the waveform lines up with the cues. On a test machine, the waveform of a 12.6 MB 320 kbps MP3 and of an 11-minute MP3 appeared about a second after pressing Play. With FFmpeg installed, the page samples the file in the same way, since it is quicker than FFmpeg, and asks FFmpeg only when its own reading gives no waveform (see below). Without FFmpeg, FLAC, M4A and other files larger than 12 MiB or longer than 10 minutes still show no waveform (see `docs/TRACK-PLAYBACK.md`).
- When a track has no waveform, the player bar now says **No waveform for this file**, and its cues sit on a dashed line. Since 1.3.20 a track with cues but no waveform showed only a solid line, which looked like the waveform of a silent track.
- With FFmpeg installed on the computer, the player bar plays Apple Lossless (ALAC) `.m4a`, WMA and compressed AIFF-C files (such as IMA ADPCM or µ-law) in Chrome, Edge and Firefox, and WMA in Safari too. FFmpeg decodes the file on your computer and Workbench streams the result to the browser as WAV, so seeking works and the bar shows a waveform. A file the browser fails to decode, such as AAC in a Firefox on Linux without the system's FFmpeg libraries, is tried once more with FFmpeg before the bar reports a failure. Workbench does not bundle FFmpeg: install it with `brew install ffmpeg` on macOS, `winget install Gyan.FFmpeg` on Windows or your Linux package manager. Workbench finds it on `PATH`, in the usual Homebrew, MacPorts, WinGet, Chocolatey and Scoop folders, or in the folder named by the `WORKBENCH_FFMPEG` environment variable. Nothing is uploaded and no temporary file is written. FFmpeg may read only the one file it is given, at most three FFmpeg processes stream audio at a time, and each stops when its stream ends, on a seek, and when the player closes or plays another track. Workbench never runs an `ffmpeg` from the folder it was started from. Without FFmpeg, the player works as in 1.3.20. The scheduled health check reports whether FFmpeg was found. The automated checks play synthetic files decoded by FFmpeg on Linux; decoding on Windows and macOS has not been checked with a real FFmpeg (see `docs/TRACK-PLAYBACK.md`).
- With FFmpeg installed, every file FFmpeg can read shows a waveform in the player bar, not only WAV and AIFF. This includes FLAC and M4A files larger than 12 MiB or longer than 10 minutes, which the page does not decode itself. The page still measures first the files it can measure itself, MP3 files of any size and other files up to 12 MiB and 10 minutes, and FFmpeg measures them only when the page gives no waveform, for example when its byte range reads fail. The page is quicker and keeps the FFmpeg processes free: in the browser checks on a test machine in Chromium, the waveform of a 12.6 MB MP3 appeared 0.5 to 0.6 seconds after Play from the page and about 2 seconds from FFmpeg, and that of an 11-minute variable-bitrate MP3 after about 0.9 seconds from the page and 4.7 to 5.0 seconds from FFmpeg. A file up to 10 minutes long is decoded in order; a longer file is sampled with one-second windows at 60 evenly spaced times, so a mix of any length shows its waveform in about 4 seconds, including one-hour and four-hour 320 kbps MP3 files (decoding the one-hour file in order takes 16 seconds). Each window is decoded at its exact time, also in a variable bit rate MP3 without a Xing header: in MP3 and `.aac` (ADTS) files, FFmpeg starts each window at the byte position of a packet that `ffprobe` listed when it counted the file's length. Counting takes about 1 second for a one-hour 320 kbps MP3 and 3 to 3.5 seconds for four hours. When FFmpeg needs more than 15 seconds, the bar shows no waveform and says so.
- Without FFmpeg, tracks whose file type the browser cannot play, such as WMA, are marked before you press Play: their play button shows an open-elsewhere icon, and its tooltip and screen reader description say that this browser cannot play the file type and to open it in the default media player. The button keeps its size, so lists do not move. The mark comes from the file type and what the browser reports it can play; no file is opened to draw a list. `.m4a` and AIFF files are not marked, because their file type does not tell whether the browser can play them; they are still named when you press Play. With FFmpeg found, nothing is marked. The page learns only whether FFmpeg was found, never where.

## 1.3.20 — 2026-12-05

- **Refresh** under **Cloud library locations** is now a protected action. It used a plain page request that clears the remembered locations, which any website could have triggered in your browser. Every request that changes something now needs the token of the open Workbench page, as `SECURITY.md` states.
- AIFF tracks play in the player bar in Chrome, Edge and Firefox, which cannot decode AIFF. Workbench sends the samples of an uncompressed AIFF or AIFF-C file (`NONE`, `twos`, `sowt` or `fl32`, up to 8 channels) to the browser as WAV while it reads them, so seeking works and the bar shows a waveform. The file is not changed and no copy is kept. Other AIFF-C encodings, such as IMA ADPCM or µ-law, are not converted. The automated checks play 16-bit stereo AIFF in every browser; other sample formats were checked in Chrome only (see `docs/TRACK-PLAYBACK.md`).
- The player bar says at once when the browser cannot play an Apple Lossless (ALAC) `.m4a`, a WMA file or an AIFF-C file in an encoding Workbench does not convert (such as IMA ADPCM or µ-law), instead of trying and then reporting a decode failure. Apple Lossless plays only in Safari, WMA in no browser, and Safari may play the AIFF-C encodings; **Open in default media player** stays available. Workbench reads only the file's container headers to find the codec. It does not decode these formats itself.
- The player at the bottom of the window draws cue points on its waveform, which is now 40 pixels tall for a track with cues. A track without cues keeps the smaller waveform. A hot cue is a line with its letter on a flag at the top, a memory cue is a triangle on the bottom edge, and a loop is a shaded span from its start to its end. Click a cue to jump to it. While the player has keyboard focus, **[** and **]** jump to the previous and next cue, and the arrow keys move between cues. Hovering over a cue shows its letter, name and time, and screen readers announce them when a cue has keyboard focus. Cue colours come from a collection XML; cues from a native library or an XML + ZIP workspace use the theme colour until Workbench has checked how rekordbox stores those colours. Names are cut to 40 characters, and up to 64 cues per track are drawn. Cues close together can overlap on the waveform; the keys still reach each one. A collection XML analysed by an earlier version shows its cues without letters, colours, names or loops until you analyse the XML again.

## 1.3.19 — 2026-12-05

- Find missing files from File Health. Check a page of saved references using existing Audio folders mappings and see the expected path, size evidence, check time, and any online-only result.
- Advanced relocate recognizes files that are already accessible through saved mappings and flags another track's claim on those files for review.
- Duplicate review of an XML + ZIP workspace can be worked through from the keyboard. **J** and **K** select the next and previous candidate across pages, **M** stages the merge, **S** skips, **U** undoes the decision and **G** stages a recording group. The keys need no modifier key, are listed under **Keyboard shortcuts**, can be turned off, and are ignored while you type in a field or have another dialog open. A decision key or button acts only on the comparison on screen.
- The Duplicate review candidate list shows the position in the whole filtered result, for example “Candidate 120 of 3,340”. A decision that removes the candidate from a filtered list selects the candidate in its place, and keyboard focus stays on the selected row.
- Collection statistics lists **Quality upgrade candidates** for the selected capture or snapshot: lossy tracks with a low recorded bitrate that you play often, ranked by plays, then rating, then playlists, with adjustable limits and a CSV download of the full list. FLAC, WAV, AIFF and ALAC records and tracks without a recorded bitrate are counted and not listed. An M4A or MP4 record above 512 kbps is counted as Apple Lossless; at or below 512 kbps it is judged by its bitrate, so an Apple Lossless file with an unusually low bitrate can be listed.
- Check a library from a scheduled job. `python health_check.py <library folder or collection XML> --report health.json` runs the Quick integrity checklist without a browser or a web server and writes a JSON report of statuses and counts. It ends with status 0 (no issue), 1 (a check reports an issue) or 2 (the check could not run), for cron and Windows Task Scheduler. With `--baseline previous.json` it also ends with status 1 when a count is higher than in the earlier report. The report holds no titles, artists or paths unless you add `--include-paths`. The command runs from a source checkout. The packaged applications have no launcher for it. The Windows package contains the script, but running it from there is not tested. See the [scheduled health check guide](https://github.com/fantuz/rekordbox-migration-helper/blob/v1.3.19/docs/HEALTH-CHECK.md).
- Native ZIP exports with many staged merges no longer spend more than a second per merged track in the database step. Each lookup now uses the track's own index.
- Native ZIP verification passes for rekordbox 7 libraries that store the cue counter as text, and for merges that restore a cue from the serialized cue cache. Expected values now follow each column's declared type and default.
- Native ZIP export explains which staged merges require XML-only cues before starting the export. Those merges can be kept in an XML-only export. A generated backup is verified structurally; restoring it in rekordbox remains your own check.
- **Prepare export** shows how many staged merges go into keepers with cues that exist only in the collection XML, with up to five keeper titles. **Unstage these merges** removes every staged merge into those keepers in one step, so **XML + ZIP** can proceed; a separate XML export still keeps them. On a synthetic workspace with 14,000 staged merges, unstaging 300 took about 0.3 s, where one undo at a time took 0.15 to 0.2 s each.
- A backup ZIP without `contents.xml` is refused for **XML + ZIP** and native ZIP export as soon as you ask, with the reason and what to do. The export previously failed part-way with "There is no item named 'contents.xml' in the archive". XML export is unaffected.
- When a backup ZIP carries no analysis files, the activity log and the empty Duplicate review list say that no waveform fingerprints were available and point to Source analyzer. The workspace previously showed 0 candidate pairs with no reason.
- A collection XML analysis and its saved snapshots take about a tenth of the disk space. The analysis stored the same library document twice and each snapshot stored a third copy, all uncompressed: 295 MB for a 100,000-track library, now 25 MB. Existing analyses and snapshots stay readable. Snapshots and XML analyses saved by this version cannot be opened by an earlier version.
- Moving between pages no longer slows down with the size of the selected library. For a library read from a synthetic collection XML, the header's two status requests took 0.4–0.5 s each at 30,000 tracks and 1.1–1.8 s each at 100,000; both now take a few milliseconds after the first. A view that is already cached returns in about 0.006 s.
- File references, DJ insights, Collection statistics and captured Duplicate review open faster on large libraries. Each track reference is parsed once and reused, and cloud locations are worked out once per folder when file names carry no percent escapes. For a synthetic 100,000-track snapshot in a newly started Workbench, the first File references page takes 2.0–2.8 s, DJ insights 2.8–3.7 s and the Duplicate review candidate counts 2.8–3.5 s. A library read from a collection XML records escaped file names and more data per track, and is slower: DJ insights took 6.9–8.0 s at that size.
- Views of a saved library no longer decode it for every request. Stars, Library lab pages, saved history, Library intelligence options, the File health page, the quality upgrade list and later File references pages read one shared copy. For a synthetic 100,000-track snapshot, stars for five tracks take about 0.015 s where 1.3.18 took 0.5–0.8 s, and a later File references page takes about 0.02 s where 1.3.18 took 8–10 s.
- The selected library now stays in memory between requests: about 160 MB for a 100,000-track snapshot and about 250 MB for a collection XML of that size, which records more per track. At most two libraries are kept.
- Each list in a Library lab report keeps up to 50,000 findings, up from 10,000: Native source insights, STEMS eligibility and provider cache evidence. The summary gives the number of findings, the number kept and the limit, and STEMS checks keep counting chunk sets and manifest entries past the limit. Checks of folders and ZIPs still keep findings for the files and folders they inspect and for missing analysis folders, whatever the limit, so such a report can hold several times the limit: a STEMS check of an invented 50,000-track library with a 60,000-set provider cache kept 391,256 findings, 291,256 of them for files and folders, and added 933 MB to the database. When the 45-second deadline stops an Assets, Formats or STEMS check, the summary shows **deadline reached** and a warning. A page of a saved report reads only its own rows: for a synthetic 50,000-finding report, a page, a later page or one filter takes 0.012 s or less, where it took 0.8–2.3 s; two filters take 0.04–0.08 s, a sort 0.08–0.23 s and a search 0.05–0.18 s. The JSON download is sent in pieces and takes 0.4–0.6 s and under 1 MB of memory, where it took 1.4–1.6 s and 218–335 MB (peaks traced by Python's tracemalloc). Each list of 50,000 findings adds about 74 MB (Native source insights) or 109 MB (STEMS eligibility) to the private database. A report saved by an earlier version counts its findings once, when it is first opened: about 0.3 s at 50,000 findings.
- In Library lab you can choose to keep 100,000, 250,000 or 500,000 findings in each list of new reports instead of 50,000. Each choice shows the measured disk use, memory and typical time of one list that reaches it: 74–109 MB on disk, 25–112 MB of memory while the check runs and about 1.5 s to save at 50,000; 0.74–1.09 GB, 0.25–1.1 GB and about 13 s at 500,000. For a large library, reading it takes more memory than the findings: the peak of a 200,000-track library was the same at both limits. A check of a folder of 140,000 invented provider chunk sets peaked at 872 MiB at 50,000 and 927 MiB at 500,000. While a report is saved, it needs about as much disk space again, and other changes wait until the save ends: a settings change waited up to 4.3 s during a 300,000-finding save. **Delete report…** removes one saved report after a confirmation and compacts the database file when the disk has room for about twice what the file keeps. Compaction rewrites the file, so its time follows what the file keeps, not the size of the deleted report: 1.0–1.1 s for a file that kept 148 MB and 3.0–3.1 s for one that kept 927 MB on the 4-core test machine. Recordbox source matching checks up to 50,000 selected source files, up from 10,000: 3.8–5.0 s for 50,000 invented files on a 4-core test machine, inside the 45-second deadline.
- Reloading the interface no longer downloads and rebuilds the 2.9 MB translation script. It is built once and revalidated, so a warm reload transfers 60–72 KB.
- Offline exports are much smaller. The standalone page and the minisite carry only the interface text the explorer uses, in every language. For a 40-record library the standalone page is about 0.2 MB, down from 3.0 MB. The minisite is about 0.3 MB unpacked, down from 3.1 MB, and its ZIP is 0.08–0.09 MB, down from 0.93–0.94 MB.
- A job started while another is still running now says that it is waiting and names the job ahead of it. It previously showed 0% with its own title until the other job finished. Cancelling a waiting job ends it at once.
- Duplicate review for a captured library uses the whole workspace for the candidate list until you open a group. **Close** in the comparison returns to the wide list. The wide list shows whole column headings in any font or language for as long as the Track column can spare the width, and the Track column stays readable beside an open comparison.
- Collection statistics opens for a library loaded from a standalone collection XML.
- An uploaded collection XML is listed by its file name in source and collection pickers, where it previously showed an internal temporary path.
- On a narrow window or phone, choosing a page scrolls to its heading. The page previously stayed at the top of the stacked menu.
- A page chosen while the Workbench is still starting keeps its scroll position when start-up ends. It previously jumped back to the top, for example after **J** or **K** in Duplicate review.
- An error notice leaves when you choose another page. It previously followed you from page to page until dismissed.
- An unexpected application error reports a short reference that matches the application log, in place of a generic server message.
- The footer text meets the 4.5:1 contrast minimum in both themes. It measured 4.1:1 and 3.0:1 in the dark theme and 4.0:1 in the light theme.
- In Library bubbles, a part of the category-detail panel that scrolls can be reached with Tab and scrolled with the arrow keys.
- Another web page can no longer display Workbench inside a frame. Every response also forbids content-type sniffing and sends no referrer.
- On Linux and macOS, a workspace folder that already existed is made readable by your account only at start-up. The desktop launcher previously created it with ordinary permissions.
- NumPy is pinned to an exact version like the other runtime dependencies, so two builds of the same commit install the same packages.
- GitHub checks now measure the line coverage of the unit suite (about 90% of the application modules) with a floor, and time the saved-snapshot views most people open at 33,000 and 100,000 tracks against budgets. The first views are also timed in a newly started process.
- GitHub checks now fail on unused imports, undefined names and loop-variable closures in the Python sources (ruff). The 110 existing findings are fixed.

## 1.3.18 — 2026-12-02

- Automatic releases reuse the specific successful packaging run and verify its source commit and artifacts before publishing.
- Includes the Library integrity journey, bookmarkable duplicate and file-reference filters, and on-demand SHA-256 verification for duplicate groups from 1.3.17.
- Includes the ad-hoc signed macOS archives, Homebrew cask, and release recovery improvements from 1.3.17.
- Verify the seal of the extracted macOS app and the Homebrew-installed app after a normal launch and shutdown. Keep Python bytecode and workspace writes outside the signed bundle.
- Add macOS first-launch guidance for checking downloaded archives and reporting signature failures.

## 1.3.17 — 2026-12-02

- Start from the Library integrity check in Library journeys. Review saved evidence and open each check in its matching view.
- Bookmark the evidence mode and supported filters in Duplicate review and File references. Search text and library details stay out of the link.
- Verify audio bytes in a duplicate group on demand with SHA-256. The check uses a read budget and saves scoped evidence for the captured group.
- Resume an interrupted release when the existing version tag points to the exact validated commit and release creation is still pending.
- Verify the ad-hoc seal and launch the extracted macOS package. Publish the signed executable’s CDHash and SHA-256 for each architecture.
- Install Workbench through its Homebrew tap with a checksum-pinned ZIP for Apple Silicon or Intel. Releases include an updated cask definition for tap maintenance.

## 1.3.16 — 2026-12-01

- Open common captured duplicate searches with one click. The presets count matching results across the saved collection and follow the selected review status.
- Find missing artists, missing albums and placeholder metadata in DJ Insights. Open the selected snapshot in MusicBrainz or OneTagger for review. Same artist and title matching requires a meaningful saved value in both fields.
- Retry Playwright dependencies against Ubuntu’s signed archive when the Azure mirror fails. Let WebKit finish a background request before reloading in the delivery test.
- Includes the 1.3.15 improvements to duplicate path and size comparisons, saved analysis folder evidence, and advisory keeper scores.

## 1.3.15 — 2026-12-01

- Compare advisory keeper scores in captured Duplicate review. Saved manual cues take priority, and each card shows the score inputs, playlist memberships and recent file evidence.
- Sort and filter duplicate groups by confidence and inspect why a group received its tier.
- Flag duplicate records with separate saved analysis folders, estimate additional analysis size from completed recursive inventories, and browse unlinked folders separately.
- See group counts for each evidence mode and return to the last mode used in the browser tab.
- Compare recorded paths across drives, mounts and user profiles in captured Duplicate review. Edit the roots used for matching, inspect distinct roots and filter by root count.
- Review normalized rekordbox USB filenames alongside recorded size or duration evidence. Show explicit original-path links separately from duplicate groups.
- Open conflicting current-path sizes from Collection statistics and compare recorded sizes in captured Duplicate review.
- Filter captured duplicate groups by recorded size tolerance or by the number of records, with live counts for the record-count presets.

## 1.3.14 — 2026-11-30

- Start in-browser audio before waveform loading. Keep the player height stable while it loads, show saved cue points on the timeline, and use icons for play, pause, and retry. Preview errors explain when to retry or use the default media player.
- Reuse saved track metadata for playback and keep small browser byte-range requests small. Show local file size, check time, attributes, and the observed path in File References. MusicBrainz previews reuse recent file checks. Keep up to 100,000 observations so large collections can reuse results across passes.
- Show an in-page loading state for slow initial views and keep navigation available. Start independent startup reads together.
- Group the existing sidebar pages under Sources, Files, Insights, Enrich, Cleanup, Migration, and Help.

## 1.3.13 — 2026-11-30

- In Dropbox attachment review, compare exact file paths from a small sample of native Rekordbox tracks against the selected cloud folder. See examples from across the collection, check local availability, and preview a suggested recorded prefix before attaching.
- Limit the suggested Dropbox root `/` to native cloud references. Manage local remapping separately in Audio folders.
- Prefer the signed Ubuntu Azure package mirror on hosted runners when all required indexes are available. Browser checks wait for refreshed results before interacting with them.

## 1.3.12 — 2026-11-30

- Choose Dropbox Member home or Team root and verify the local folder, remote folder, and recorded prefix separately. Skip recursive scans for unmapped libraries and scan only relevant captured content branches when they can be identified. Verify folder identities when Dropbox includes the selected folder in its listing.
- Choose a Google Drive folder explicitly and show its name during review. Google Drive previews and checks skip unrelated subfolders and hold duplicate, shortcut, or incomplete paths for review.
- Archive and restore large groups of saved investigations without combining their metadata into one database value. Workspace maintenance shows when it is loading or applying changes and blocks duplicate submissions.
- Keep offline Explorer paging responsive by reusing the ordered results. Show loading feedback sooner in Library bubbles.
- Skip the duplicate collection context request when opening the Workflow map or Files directly. Reuse the basic metadata capture when preparing richer native snapshots.
- Let local file-health scans, source inventories, and saved-investigation selections process beyond their previous size limits. Keep scan progress and cancellation checkpoints.
- Keep the locked progress dialog steady by showing only its operation status during long file operations.

## 1.3.11 — 2026-11-30

- Play accessible local tracks in a compact audition bar that stays visible across views. Seek with the waveform or slider, adjust volume, and open the track in the system player when needed. The bar closes when the track ends.

## 1.3.10 — 2026-11-30

- Library bubbles fits labels with fewer browser layout operations. The graph stays in place when tracks are paged or sorted, and changing the graph’s colour leaves its position and selection intact.
- Browse categories and tracks independently. Draft filters stay pending until you apply them, and a failed query clears outdated collection results and download links. Breadcrumbs move focus after navigation completes, so WebKit keeps the button in place during a mouse click.
- Standalone web exports place bubbles without a collision search and keep the graph when the table is sorted or paged. A real category named Other opens its tracks, and exports without category data hide the graph.

## 1.3.9 — 2026-11-30

- Show loading and prevent conflicting actions while File references, MusicBrainz, OneTagger or Audio folders read data. Keep other views available.
- Clear missing OneTagger selections with an inline message. Use tighter layouts and clearer emphasis in both enrichment views and File references.
- Show 100 tracks per page in File references.
- Recover cleanly when the MusicBrainz batch saved in the browser is gone. Saved results can still open if their source snapshot has been removed.
- Fetch catalog IDs for the displayed Library lab page during regular browsing and library-ID searches.
- Check a single track from **Captured file references**. Workbench shows its local access status and shares the refreshed evidence with other playback views.
- Open OneTagger on the saved snapshot that matches the current collection. The page explains how to prepare a source or create a selection when either is missing.
- Use **Browse executable** to select OneTagger in the desktop file dialog on Windows, macOS, or Linux with Zenity or KDialog. Numbered copies of the Windows CLI download are accepted. Use **Save CLI path** to keep the selection.

## 1.3.8 — 2026-11-30

- Align the key badge at the top right of the BPM and length cell in DJ Insights.
- Give local, unavailable, unchecked and cloud audio distinct play controls. Reuse recent file status across view changes. Explicit checks update the indicator, and Workbench verifies file access again when opening a track.

## 1.3.7 — 2026-11-30

- Look up a Beatport track from Track Details with OneTagger 2.6.1 and approved catalog access. Review the match and stage the track and release IDs in Workbench. Preview and confirm saving those IDs to an accessible MP3. Workbench backs up the original before replacing it.
- Show the saved catalog track ID in library results, with the release ID in Track Details. Use `library-id:<id>` to find a record by its library identifier. Find duplicate candidates by shared Beatport track ID and review the file evidence.
- Use the local OneTagger CLI to enrich selected audio copies with MusicBrainz, iTunes or Deezer. Download reviewed copies, stage individual fields, or approve backed-up replacement of selected originals.

## 1.3.6 — 2026-11-30

- Open **Find nearby tracks** in Track Details to start a fresh shortlist in **Tonality & Tempo** using the track's saved collection snapshot and key. The search includes the relative key and adjacent positions on the same Camelot ring.
- Workbench starts with an editable range of ±4 BPM around the captured tempo. When tempo is unavailable, the search starts with both BPM bounds blank. Edit either bound and apply the filters to refine the shortlist.

## 1.3.5 — 2026-11-30

This release adds a Windows Setup option and improves how DJs filter, sort and review tracks in Workbench.

- Install Workbench for your Windows account with a Start menu shortcut and a regular uninstall entry. Setup uses the tested portable payload and keeps the workspace across upgrades and removal. The portable ZIP remains available.
- Open **Continue after an update** in Workflow map to resume a saved session or review which past investigations can be archived.
- In **Tonality & Tempo**, choose **Nearby keys** to include the selected key, its relative key and adjacent keys on the same Camelot ring. Combine this with minimum or maximum BPM. The summary, results and CSV use the same filters.
- Sort supported result tables by column, including numeric sizes, tempos and counts. Collection views with server-side sorting order the full result set. Track rows use consistent spacing for IDs and metadata.

## 1.3.4 — 2026-11-29

This release improves collection review, file recovery and feedback while Workbench scans or exports a library.

- In Advanced relocate, review any candidate that two missing entries claim or that already plays for another entry. These candidates stay out of the staging action.
- GitHub release notes retain the download table and link the complete commit log. Long histories show the newest commits that fit on the release page.

- Tighten the workspace layout with clearer active navigation, restrained contrast, and compact result panels in both themes.
- Reveal fresh results after explicit filters and refreshes while preserving keyboard input and respecting reduced motion.
- Break down recorded sizes by format and open File Health at the selected scan status.
- Show bold, colored saved keys and filter File References by key across supported notations.
- Dim and block the workspace during foreground file operations. Show concise errors and copyable diagnostics with operation and response information.

- Group and search File references across the selected collection, with quick filters for shared, changed, empty and cross-platform paths.
- Compare recorded and observed byte totals in Collection statistics, with path deduplication, cloud references and File Health scan coverage.
- Review duplicates with recorded ISRC, duration, size and extension evidence. Apply Collection cleanup presets or combine detailed filters and review a bounded page selection.
- Inspect Recordbox STEMS by model and optionally compare cache keys with observed source metadata, including both MP3 timeline modes.

## 1.3.3 — 2026-11-28

- In **Enrich → OneTagger bridge**, import or rescan ID3 tags that contain separate artist, genre or composer values. Workbench reads the values from the source file and verifies the combined text before offering it for review.
- Validate the calendar portion of recorded release dates before proposing a year. Invalid dates remain visible as read warnings. Saved selections and OneTagger results versions 1 and 2 continue to work.

## 1.3.2 — 2026-11-27

This release updates dependencies and gives DJs more detail when inspecting saved rekordbox analysis files and USB exports.

### Dependency updates

- Require NumPy 2.5.5 or newer in native packages and Linux source installs. Update GitHub’s dependency review action to 5.0.1 and the Hypothesis test dependency to 6.170.17.

### Analysis files and USB exports

- In **Library lab → Formats & STEMS**, open a PSSI finding and expand **Phrase entries** to see the recorded start beats, phrase types and raw values. Workbench reads the original analysis without changing it. A matching source grid is needed to convert beat positions to playback times.
- Inspect a USB export folder or backup ZIP and filter for **USB catalog folder** to see whether each `PIONEER/rekordbox` directory contains the classic Device Library catalog, OneLibrary or both. Partial scans can miss sibling files. The report identifies observed catalog names. Catalog contents, agreement and playback on a physical player need separate verification.

## 1.3.1 — 2026-11-26

- Before moving a Recordbox library, open **Library lab → Formats & STEMS** or **STEMS workflows** and select the saved STEMS folder or its backup ZIP. The report counts speed and sound-quality files, shows their total uncompressed size, and lists cache keys with both versions in the same folder.
- Review pairs with different frame counts. Ambiguous ZIP names and incomplete archive scans are flagged. A renamed file with a valid cache header still counts toward the storage total, with its model shown as unknown.
- On Linux, scanning a local `.stems` file preserves its access time where the filesystem permits, so checking a live cache can leave Recordbox's eviction order intact.

## 1.3.0 — 2026-11-25

- Open **Collection cleanup** to see which references belong to each Windows drive or macOS volume, which local files are missing, and which duplicate references have a verified keeper. Cloud, external media and DJ preparation evidence can protect a track. Linux supports the full report.
- On the original Windows or macOS computer, preview up to 25 selected references and their keepers. Workbench rechecks them before creating a separate snapshot. The original collection and audio stay available for recovery.
- Preview a 1 ms beat-grid nudge for a track in a paired XML and desktop backup ZIP. Library lab shows the first and last beat times and which analysis files change before you download a separate ZIP for comparison.
- Recognize populated and cleared desktop secondary beat tables in Formats & STEMS. XML recovery now accounts for the native grid’s signed timing offset when placing tempo entries.
- Duplicate review compares the effective beat times, tempos and beat numbers captured for each track. Reimport an older XML/ZIP pair to include the timing offset in its comparisons.
- Native backup export checks Hot Cue Bank entries before applying duplicate merges. If a merge would affect a linked cue, Workbench explains which merge needs review.
- Keyboard navigation in Library Bubbles keeps the focused category selected when scrolling moves another bubble beneath a stationary pointer.
- Packaging now uses one runner per Mac architecture for source and application checks, and Linux can reuse a verified Python runtime matched to its compiler and development packages. Browser and connector checks share their installed browsers and run in parallel.

## 1.2.4 — 2026-11-20

Library Workbench makes cloud scans easier to follow and helps DJs review collections shared across computers.

- Follow Dropbox and Google Drive operations in the central progress dialog. Folder scans count metadata pages and entries, library comparisons show completed tracks, and confirmed single-track downloads show the filename and exact byte count. Metadata checks read file information only.
- Preview mappings for library paths recorded on another Windows or macOS computer. Workbench suggests detected cloud folders and recorded prefixes, keeps manual choices available, and shows sample matches before attachment. Dropbox results explain incomplete scans and unmapped paths.
- See cloud-location counts in Collection statistics and filter by provider across library views. The shared **Hide metadata sidecars** option reports how many entries it hides and keeps ordinary music under `contents_*` visible.
- Edit personal star ratings directly in live track tables and Duplicate review. Edits are staged in Workbench’s private sidecar. The captured library retains its original ratings.
- Find collection context, snapshots and source controls together in the compact toolbar. Media inventory identifies the active workspace, search folders and candidates for relocation. Duplicate review fits more rows, and File health keeps its sort headings legible.
- Return from a Library Bubbles branch with the Collection breadcrumb after keyboard navigation. The button keeps its position while you click it in WebKit.
- Reuse folder suggestions when revisiting Cloud connections. In a 40,000-track synthetic library, the same suggestions took about 5 seconds on the first visit and 5 milliseconds on repeat visits, down from about 10 seconds on each visit.

## 1.2.3 — 2026-11-19

Maintenance packaging refresh of the validated 1.2.2 application.

- Set the release version to **1.2.3** for the application, native packages and source archive.
- Refresh versioned Windows, macOS and Linux downloads, checksums and the complete commit history through the existing validated-build release workflow.

Release scope: version metadata and these release notes. Application behavior, dependencies, cloud permissions and data formats match [1.2.2](https://github.com/fantuz/rekordbox-migration-helper/releases/tag/v1.2.2). The Dropbox download/play, format inspection, journal integrity and browser diagnostics improvements are part of that existing baseline.

## 1.2.2 — 2026-11-19

This update makes Dropbox file presence and playback clearer, strengthens ANLZ inspection, and validates detached database journals before recovery.

- Show **Reachable** when Dropbox returns metadata for the mapped file, keeping cloud presence separate from local access and recording the check time. Compare remote size with captured native `FileSize` or XML `Size`: matching, different and unavailable sizes stay distinct. Matching names and sizes do not establish audio identity.
- Offer **Play** for a remotely reachable, downloadable Dropbox track whose local copy is absent. Require an explicit **Download and play** confirmation for that one recording; wait for the complete size- and Dropbox-hash-verified file, refresh local availability, and recheck its content and attached location before opening the computer's default audio player. A download-only action refreshes availability without launching a player.
- Preserve single-file consent, remote-revision checks, cancellation and existing-file protection. Keep incomplete transfers outside cloud folders; changed destinations or content block playback. Cover same-size replacements and Windows file-descriptor timestamp behavior without weakening the final content check.
- Inspect signed PQTZ timing shifts and effective endpoints, recognize known plain/masked PSSI version-0/1 headers and count/stride/mood constraints, and validate required NUL termination in known extended cue comments. Keep unknown revisions Unsupported and phrase entries opaque; these checks do not rewrite grids or certify native STEMS readiness.
- Keep keyboard focus on the current bubble branch after it finishes loading. Repeated activations and superseded requests no longer move focus away from the current control; controlled browser checks cover both cases.
- Validate detached database/WAL page sizes before private recovery, including encrypted libraries. Preserve committed WAL data and tolerate incomplete trailing frames; request a fresh capture for conflicting nonempty journals, invalid headers or page-size mismatches. Strengthen source identity checks while keeping older saved journal reports readable.
- Extend synthetic unit/API and real-server browser checks for cloud size evidence, single-file download/play consent, failure preservation, source isolation and format boundaries. Update Playwright to **1.65.2**, include the reviewed synthetic Play confirmation screenshot in source packages, and update pinned Actions cache restore/save tooling to **6.1.0**.

Release scope: merged [PR #82](https://github.com/fantuz/rekordbox-migration-helper/pull/82), [PR #83](https://github.com/fantuz/rekordbox-migration-helper/pull/83), [PR #85](https://github.com/fantuz/rekordbox-migration-helper/pull/85), [PR #86](https://github.com/fantuz/rekordbox-migration-helper/pull/86) and the keyboard-focus correction in [release PR #87](https://github.com/fantuz/rekordbox-migration-helper/pull/87), since 1.2.1. Remote presence checks remain metadata-only; no queue or bulk synchronization is authorized. Dropbox download/play uses the existing read scopes, a maximum 8 GiB per file, existing parent folders and supported same-filesystem private staging. Google Drive retains its existing individual download and local playback flow; the combined download/play action applies to Dropbox. Remote hashes verify the downloaded provider revision, not the original recording expected by a saved library. Automated provider and filesystem acceptance uses synthetic responses and generated data; live accounts, team policies, desktop synchronization, native restore and physical player compatibility remain separate validation. Database preflight checks leave sources unchanged and do not upgrade the bundled SQLCipher engine or establish universal recovery of damaged libraries. Reload open browser tabs after upgrading. See the [Dropbox guide](https://github.com/fantuz/rekordbox-migration-helper/blob/v1.2.2/docs/DROPBOX-CONNECTOR.md), [File health evidence guide](https://github.com/fantuz/rekordbox-migration-helper/blob/v1.2.2/docs/CLOUD-FILE-HEALTH.md), [format inspection guide](https://github.com/fantuz/rekordbox-migration-helper/blob/v1.2.2/docs/FORMATS-AND-STEMS.md) and [database capture checks](https://github.com/fantuz/rekordbox-migration-helper/blob/v1.2.2/docs/FORMAT-SOURCES.md#database-and-journal-capture).

## 1.2.1 — 2026-11-19

This release guides Dropbox and Google Drive connections to verified library locations, separates local access from cloud presence, and fixes Dropbox checks that stopped on unsupported paths.

- Guide Dropbox and Google Drive authorization through Cloud connections, retaining autodetected locations and requiring a complete account/source/folder preview before explicit attachment. Support selected-file destinations outside provider desktop roots, preserve both providers, and keep ambiguous or changed mappings unverified.
- Add Google Drive metadata verification and individually confirmed checksum-verified downloads, with browser OAuth/PKCE, optional OS credential storage, folder identities, indexed filtering and failure-preserving evidence. Keep Google selected-file mode separate from provider desktop stream/mirror settings and Rekordbox's default upload preference.
- Extend real-HTTP browser and filesystem tests for selected-file caches, wrong/ambiguous cloud folders, attachment consent, provider coexistence, and individual download cancellation. Document setup, official Rekordbox account/sync models and live-account validation limits.
- Separate File health's Local access and Cloud presence results, showing the saved provider check and its time for the same collection without a new cloud request. Keep cloud presence distinct from local residency and preserve uncertainty after account, source or mapping changes.
- Clarify Dropbox member-home and team-root namespaces, callback registration and permission errors. Keep metadata checks usable when individual paths are unsupported, preserve partial-listing uncertainty, and require verification after folder inputs change.
- Order the release-year histogram by newest year by default, with a compact Most tracks first choice. Preserve unknown-year placement, Hide unknown behavior and chart totals.
- Repair missing pip in an existing Linux source virtual environment before checking installed requirements. Select supported Python 3.13+ interpreters, preserve incomplete environments, and explain matching Debian venv packages. Add offline startup regressions for repair, dependency fingerprints and interpreter boundaries.
- Wait for complete background responses before browser reload checks and for collection loading before approval checks. Preserve error and approval assertions, and retain recovery traces for diagnosis.

Release scope: [PR #79](https://github.com/fantuz/rekordbox-migration-helper/pull/79), with Debian startup and browser workflow fixes before publication. Both providers require your own registered OAuth client and browser authorization on the computer running Workbench. Metadata checks do not download recordings or change provider synchronization settings; each download requires a separate confirmation. Downloads retain the 8 GiB limit, existing-parent-folder requirement and same-filesystem staging outside cloud folders. Provider and filesystem tests use synthetic responses and fixtures; live accounts, team namespaces and desktop synchronization remain unverified. Google Drive Shared Drive layouts and ambiguous paths remain unsupported or unverified. Reload open browser tabs after upgrading. See the [guided connection setup](https://github.com/fantuz/rekordbox-migration-helper/blob/v1.2.1/docs/CLOUD-CONNECTIONS.md), [Dropbox guide](https://github.com/fantuz/rekordbox-migration-helper/blob/v1.2.1/docs/DROPBOX-CONNECTOR.md), [Google Drive guide](https://github.com/fantuz/rekordbox-migration-helper/blob/v1.2.1/docs/GOOGLE-DRIVE-CONNECTOR.md) and [File health evidence guide](https://github.com/fantuz/rekordbox-migration-helper/blob/v1.2.1/docs/CLOUD-FILE-HEALTH.md).

## 1.2.0 — 2026-11-19

This release connects Library Workbench to Dropbox for cloud-file verification and individually approved downloads into the normal local Dropbox folder.

- Add a dedicated Dropbox connector page with browser-based OAuth/PKCE, public app-key setup and registration guidance. Offer supported operating-system credential storage or a session-only connection; Workbench does not collect Dropbox passwords or app secrets.
- Map a detected local Dropbox folder to an authorized account, remote folder and namespace. Check saved library paths through bounded, paginated metadata listings without reading audio or changing sync settings. Keep unseen entries unverified when a listing is incomplete, and preserve prior evidence after a failed recheck.
- Browse indexed remote evidence with whole-collection status filters, Unicode search and pagination. Keep local availability separate from remote presence and invalidate evidence when the account, source or folder mappings change.
- Download one absent file after a short-lived filename, destination and size confirmation. Recheck the account, library, mapping and remote revision; verify byte count and Dropbox content hash; stage outside the Dropbox tree; and publish the complete file without overwriting existing files or placeholders. Existing cloud placeholders retain the individual Play confirmation flow.
- Add the Dropbox setup and confirmation interface in all 13 supported languages, a File health shortcut, reviewed screenshots and the registration guide. Harden credential cleanup, callback-log redaction, profile isolation and folder-boundary checks.
- Expand metadata, consent, transfer-failure and filesystem integrity tests, plus real-HTTP Dropbox workflows in Chromium, Firefox and WebKit. Stabilize the existing OneTagger persistence browser test by completing its background poll before a deliberate reload, retaining all error assertions.

Release scope: [PR #77](https://github.com/fantuz/rekordbox-migration-helper/pull/77). Dropbox account access requires a registered public app key and browser authorization on the computer running Workbench. Automated provider responses are synthetic; live account, team-namespace and desktop selective-sync behavior remain unverified. Google Drive account integration remains deferred; its existing local discovery and File health filters remain available. Downloads require existing local parent folders and same-filesystem private staging, and are limited to 8 GiB per file. Dropbox controls reconciliation of the final local file; Workbench does not start bulk downloads or change sync policy. Library snapshots, captured references and original databases remain unchanged. Reload open browser tabs after upgrading. See the [Dropbox setup guide](https://github.com/fantuz/rekordbox-migration-helper/blob/v1.2.0/docs/DROPBOX-CONNECTOR.md) and [cloud file-health guide](https://github.com/fantuz/rekordbox-migration-helper/blob/v1.2.0/docs/CLOUD-FILE-HEALTH.md).

## 1.1.11 — 2026-11-19

This release makes cloud-file checks safer, streamlines collection exploration, and gives OneTagger bridge its own enrichment page.

- Give OneTagger bridge its own Enrich sidebar page and direct Workflow map entry. Keep its snapshot picker in the compact header controls, provide Audio folders on the bridge, and preserve selections when navigating between enrichment tools.
- Add colored Dropbox and Google Drive path filters to File health, metadata-only cloud-placeholder evidence, and fresh single-track confirmation before opening cloud-managed audio. Absent cloud paths retain unknown remote availability; scans neither open audio nor query providers.
- Move Collection context and tool snapshots into two default-collapsed orange/pink controls above the page header, retaining their selectors and actions, including inside expanded Bubble maps.
- Align every Bubble filter in one responsive panel, keep numeric ranges together, summarize active criteria, and collapse after successful Apply. Preserve unapplied drafts when changing key display.
- Display recognized musical keys alphabetically, in Camelot or Open Key notation, grouping equivalent tags without rewriting their source values. Share the preference with key filters, tonality tables, File view and Library intelligence sessions; retain source-format counts.
- Add release-year and saved-genre histograms to Collection statistics and a compact shared Hide unknown choice. Exclusions apply independently per chart, preserve known zero values and show displayed/excluded totals.
- Extend real-server browser regressions and synthetic cloud-attribute, cache-migration, key-grouping and playback-consent tests. Document Dropbox metadata API and local-client limitations; actual remote presence and hydration remain unverified.

Release scope: [PR #75](https://github.com/fantuz/rekordbox-migration-helper/pull/75) and [PR #76](https://github.com/fantuz/rekordbox-migration-helper/pull/76). Cloud labels and placeholder attributes are local evidence; Dropbox/Google Drive account authorization and remote file-presence checks are not implemented. Scans do not open audio, while opening a cloud-managed track requires fresh individual confirmation. Key display changes preserve original tags. Native rekordbox restoration and actual Windows/macOS cloud hydration remain unverified. Reload open browser tabs after upgrading. See the [cloud file-health guide](https://github.com/fantuz/rekordbox-migration-helper/blob/v1.1.11/docs/CLOUD-FILE-HEALTH.md), [interface guide](https://github.com/fantuz/rekordbox-migration-helper/blob/v1.1.11/docs/INTERFACE.md) and [OneTagger handoff guide](https://github.com/fantuz/rekordbox-migration-helper/blob/v1.1.11/docs/AUDIO-MATCHING-AND-ONETAGGER.md).

## 1.1.10 — 2026-11-18

This release makes library preparation and recovery easier to follow, adds local cloud-location discovery, and improves Library bubbles navigation.

- Start new sessions on a clickable workflow map connecting inputs, transformation, enrichment, verification and outputs. Returning views and direct links remain available, with guidance about the evidence each feature needs.
- Offer metadata preparation after native, XML-only or paired XML+ZIP loading. Reuse the matching saved collection snapshot, preserve the selected source for queued work, and keep optional file-availability scanning unchecked. Bubbles and File health require no additional manual Rekordbox export.
- Clarify which loaded XML+ZIP workspace Media inventory searches. Remove incorrect search folders without deleting files, group optional path mappings, restore successful search roots, identify previous results after settings change, and keep drafts separate by workspace. Checking a restored destination requires loading that destination.
- Put bubble counters before filters, grouping controls and clickable breadcrumbs. Open legend categories with a click or Enter/Space, preview evidence on hover/focus, and show 15 complete desktop rows with contrasting scrollbars and a translated scroll hint. Keep zero-area categories accessible and preserve source metadata and circle-area ratios. Let shared header controls wrap at intermediate desktop widths.
- Discover Dropbox and Google Drive locations from bounded local configuration and operating-system registrations, including custom Dropbox team/customer folders and multiple accounts. Skip unavailable or online-only roots and links; do not sign in, mount drives, move music or start a scan automatically. Users can inspect locations and explicitly select search roots or a library folder.
- Suggest possible relocated library folders from recorded database paths and matching trailing directory components, retaining ambiguity and unknown identity. No old path means no relocation claim; path similarity does not verify database or audio identity. Library discovery remains separate from audio-reference relocation. Keep detected roots within the existing server-selected audio-access boundaries and handle Windows path casing and macOS system aliases.
- Check the paired importer's consumed tables/columns before catalog creation, with readable errors, case-insensitive content fields and safe retry/source-preservation regressions. Incorporate the latest pinned Recordbox findings: `PDSTEMS1` caches may be evicted, sampler/sequence WAV files are derived audio, and runtime FX/preferences do not establish native fields, STEMS readiness or migration equivalence.
- Extend real-server Chromium, Firefox and WebKit coverage for preparation, inventory, cloud discovery, keyboard/mouse bubble navigation, responsive/RTL layouts and unchanged source bytes. Check scrollbar contrast and wheel scrolling across native scrollbar policies. Keep new controls translated across all 13 interface languages and refresh synthetic workflow screenshots.
- Use the standard Ubuntu archive for browser/compiler dependency downloads, including hosted-runner mirror-list files, to avoid regional mirror stalls while retaining all source, native-package and security gates.

Release scope: merged [PR #72](https://github.com/fantuz/rekordbox-migration-helper/pull/72) and [PR #73](https://github.com/fantuz/rekordbox-migration-helper/pull/73), together with prior improvements. File health checks accessibility of nonempty readable audio files; Advanced Media inventory separately reads tags/duration. Neither establishes full decoding, audio identity or native STEMS readiness. See the [workflow guide](https://github.com/fantuz/rekordbox-migration-helper/blob/v1.1.10/docs/WORKFLOWS.md), [cloud discovery guide](https://github.com/fantuz/rekordbox-migration-helper/blob/v1.1.10/docs/CLOUD-DISCOVERY.md) and [Recordbox integrity review](https://github.com/fantuz/rekordbox-migration-helper/blob/v1.1.10/docs/RECORDBOX-INTEGRITY-REVIEW.md). Reload open browser tabs after upgrading to receive the updated interface.

## 1.1.9 — 2026-11-17

This release adds reviewed label/composer imports and a real OneTagger producer-to-importer test, and includes the report-review and integrity improvements shipped in 1.1.8.

- Accept version-2 OneTagger reports with optional label and composer values. New selection manifests request version 2; version-1 reports and older producers remain supported with their original five fields. Missing tags never authorize clearing library values.
- Independently read label/composer, offer unchecked field choices and stage only explicitly approved values. Apply those values through XML Label/Composer and native LabelID/ComposerID lookups with independent export verification. Composer support reads existing tags; it does not add composer lookup to providers.
- Reduce repeated metadata reads when several library IDs reference the same file. Reuse a read only within the current import or staging operation, validate file state on every reuse and recheck it before committing. Read shared native artist/composer lookups once during export verification.
- Require a pinned production OneTagger batch to produce actual JSON for the Helper importer in CI. Test version 2, legacy negotiation, provider fallback, cancellation, explicit staging and stale-file rejection with an offline provider. A separate 500-reference regression verifies read reuse and invalidation after file changes.
- Retain the 1.1.8 review protections: bounded raw JSON, provider/run evidence, partial outcomes, explicit field approval, stale-review blocking, private review downloads and saved evidence across restarts, with controls in all 13 interface languages.
- Retain the 1.1.8 integrity checks for active-loop and captured metadata changes, playlist moves and type conversions, renumbered parent IDs, non-PMAI `.3EX` variants and bounded PQT2 counts/fractions. Keep unsupported evidence and native STEMS readiness explicit.
- Extend Chromium, Firefox and WebKit checks for label/composer while retaining version-1 fixtures. The source archive includes both shared report fixtures and the producer-to-importer test runner.

New release scope: merged [PR #70](https://github.com/fantuz/rekordbox-migration-helper/pull/70), together with all prior improvements. Only approved metadata fields are staged by the Helper; personal stars, BPM, musical key, grids, cues, play counts, playlists, references and audio bytes remain outside these handoff edits. A compatible OneTagger producer is required for version-2 fields. See the [versioned results guide](https://github.com/fantuz/rekordbox-migration-helper/blob/v1.1.9/docs/ONETAGGER-RESULTS.md) and [integrity review](https://github.com/fantuz/rekordbox-migration-helper/blob/v1.1.9/docs/RECORDBOX-INTEGRITY-REVIEW.md). Offline provider tests do not certify live matching, native restoration or physical players.

## 1.1.8 — 2026-11-17

This published release introduced verified OneTagger report review and broader preparation-workflow integrity checks.

- Extend snapshot comparisons to known active-loop switches, captured title/BPM/key/play-count/analyzed values, playlist moves and folder/smart/manual conversions. Resolve parent identities across renumbered IDs and retain unknown evidence without assuming a change.
- Keep non-PMAI `.3EX` variants Unsupported instead of falsely reporting corruption. Check the observed PQT2 revision's count/body agreement and fractional ranges; retain checksum and unsupported semantics as unverified.
- Add synthetic regressions and real-server Playwright checks for comparison filters/downloads, duplicate playlist members, folder/ZIP format parity and saved reports across restart. Document the broader [Recordbox integrity review](docs/RECORDBOX-INTEGRITY-REVIEW.md), public fixture evidence and outstanding identity/recovery/backup/STEMS questions.
- Import version-1 OneTagger tagging-results JSON into the existing field-review workflow. Require the exact saved selection, membership and paths; independently verify final file state and tags. Retain application/run identity, before/after tags, fallback-provider evidence and partial/cancelled outcomes without automatically staging edits.
- Accept bounded raw JSON files, reject duplicate keys and nonfinite numbers, and read year components from stored release dates. Add review downloads, verification counts and outdated-review notices. Recheck selected files before committing staged fields and roll back changes if files changed during staging.
- Translate the new controls across all 13 interface languages and extend shared-fixture, API and real-server Playwright checks for report import, stale evidence, explicit field selection, input preservation and restart recovery. Personal stars, cues, grids, BPM, keys, playlist membership and recorded references remain outside this report-import contract.

Release scope: merged PRs #67, #68 and #69. Published from `eaef775`; this changelog section records the already published release without changing its tag or packages.

## 1.1.7 — 2026-11-17

This update adds STEMS workflow checks for containers, provider caches and source eligibility, with saved evidence reports and expanded cross-platform validation.

- Add **Library lab → STEMS workflows** with source-only advisories or selected folder/ZIP inspection, declared session/engine/model profiles and provider-specific Apple Music/Spotify restrictions. Preserve private native service evidence without guessing numeric provider IDs; missing evidence stays Unknown.
- Recognize NI-style `.stem.m4a`/`.stem.mp4` containers using bounded metadata, stereo track/enable flags, sample rates and presentation/edit-list checks. Keep sample-entry types, codec-profile uncertainty, generic multistream files and native acceptance distinct.
- Inspect RB Stems Plus cache markers, eight-channel FLAC STREAMINFO, RBD1/RBD2 descriptors, preparation manifests and retention sets. Check expected chunks per cache root/ZIP, source metadata changes and declared model/profile mismatches; report unavailable locations and support rechecking after reconnect. Never combine split caches to claim completeness.
- Add five globally applied report filters, full filtered downloads, translations across all 13 interface languages and a documented evidence profile. Extend unit/API and existing real-server Playwright pipeline checks for STEMS workflows, pagination, stale/missing/split caches, cancellation, scope/privacy boundaries, disconnect/reconnect and saved reports across restart.
- Correct explicitly selected source-root aliases on macOS and close prefix probes before metadata parsing on Windows so replacement checks can run. Keep budget-limited cache headers Not checked and unread expected chunks Unknown instead of reporting corruption or missing chunks.

Release scope: merged [PR #65](https://github.com/fantuz/rekordbox-migration-helper/pull/65). Native STEMS readiness remains Unknown; consistent manifests and recognized structures do not establish audio identity, separation quality or hardware compatibility. See the [STEMS workflow guide](https://github.com/fantuz/rekordbox-migration-helper/blob/v1.1.7/docs/STEMS-WORKFLOWS.md) for supported evidence, limits and recovery checks.

## 1.1.6 — 2026-11-17

This update adds format and STEMS inspection, native source insights, and more precise backup and tempo evidence.

- Add **Library lab → Formats & STEMS**, with bounded ANLZ framing, grid/tempo and repeated cue-group checks, player-settings CRC validation, classic catalog headers, separate OneLibrary detection and recognized Recordbox STEMS cache structure. Keep source association, unsupported formats and native STEMS readiness explicit.
- Add **Native source insights** for captured composer/remixer/original-artist/lyricist relationships, raw analysis flags, cue anomalies and bounded smart-playlist definitions. Resolve key and signed MyTag references without executing rules or guessing BPM-rule units.
- Combine report section, severity, validation and text filters before pagination and full JSON downloads. Expose captured native evidence in single-track details and localize the new controls across all 13 interface languages.
- Correct player-settings `.DAT` classification in backup coverage; report device catalogs separately and verify captured `.3EX` members individually. Keep ZIP checksum success separate from invalid settings payloads.
- Add synthetic format/source regressions and real-server Playwright checks for the new sections, filters, source preservation, saved reports, native details and mobile controls in the existing CI workflow.

- Check exact backup member paths and retain tempo evidence from XML-only collections.
- Keep smart playlists with unavailable rule definitions visible, distinguish STEMS inspection limits from corrupt lengths, and leave truncated grid tempo comparisons inconclusive.
- Link OneTagger and its existing reviewed M3U handoff workflow from the README.

Release scope: merged PRs #61, #62 and #63. Format inspection and checksum results do not certify native STEMS readiness, rekordbox restoration or physical player compatibility. Unsupported or incomplete evidence remains explicit; original libraries and audio are not rewritten by these inspections.

## 1.1.5 — 2026-11-16

This update adds migration-readiness reports and real-server browser checks, strengthens original-input verification, and rejects invalid metadata before it can block an export.

- Add **Library lab → Health & coverage → Migration readiness**, with saved evidence reports and full JSON downloads. Controls are localized across all 13 supported interface languages.
- Inspect backup ZIP coverage for database, analysis, artwork, settings and music members; identify missing captured analysis references. Optionally verify member SHA-256 and ZIP CRCs within a 512 MiB read budget, leaving unread members explicitly unverified. No files are extracted or restored.
- Add a versioned CDJ-2000NXS2 format-family profile, FAT32 single-file size checks, and recorded destination-name advisories. Missing evidence stays Unknown; these metadata checks do not certify decoding, firmware, a device database or physical playback.
- Compare saved BPM with newly captured XML average/grid tempo, highlight possible half/double-tempo disagreements, and list recognized saved keys in Camelot wheel order while retaining original notation. These reports do not analyze audio or rewrite BPM, keys or beatgrids.
- Record full-file SHA-256 fingerprints at import and verify content on resume and before/after export. Reject XML/ZIP changes even when file size and modification time are preserved; retain known content identities when reattaching originals. Hashing supports cooperative cancellation.
- Reject XML-invalid characters in all exportable text overrides before committing them, preserving prior values, edit history and revisions on rejection.
- Bound completed in-memory job results to 256 records or one hour, protect active jobs and completion callbacks, and synchronize task insertion/pruning. Saved reports, decisions and exports remain available in their history views after a transient job record expires.
- Run real-server Playwright workflow-integrity checks in Chromium CI, covering competing tabs, scoped edits, restart/reset persistence, export checksums and source preservation. Add migration-report acceptance, invalid-edit rejection, responsive controls, and first-table/search timing checks on a 5,000-track synthetic snapshot.

Release scope: merged [PR #59](https://github.com/fantuz/rekordbox-migration-helper/pull/59). Backup coverage is not a restore test. Player profiles and tempo/key reports are read-only advisories. Older/native-only snapshots may lack comparative XML tempo evidence; capture fresh matching inputs when needed. Existing workspaces without full-file hashes validate their recorded XML digest/native pair identity before upgrading. Full-file verification adds disk reads for large backups, and an expired task ID returns 404 without deleting persisted outputs. Real rekordbox restoration and physical player compatibility require separate validation.

## 1.1.4 — 2026-11-16

This update strengthens access to audio on mounted libraries, makes MusicBrainz matching more auditable, adds reviewed OneTagger tag transfers, and independently verifies exported libraries before publication.

- Cache bounded case/Unicode directory resolution for mounted Windows audio and reject replaced mapped volumes without falling back to another recorded local file.
- Label nonempty readable files Accessible while keeping existing `playable` API keys; empty files are Unverified and cannot be launched.
- Preserve original tags, search cleanup steps, every MusicBrainz query attempt and candidate disagreements, with version checks in both directions.
- Add a local OneTagger M3U/manifest handoff, tag rescan and explicit field-level review with stale-edit checks, atomic sidecar staging and provenance.
- Independently read XML/native ZIP outputs against original-input expectations and frozen decisions before publication, covering metadata, references, cues and playlist order. Add encrypted mutation regressions and browser coverage for the handoff workflow.
- Verify resolved native metadata lookup values as well as track references. Render OneTagger selection and review values as text, with browser regressions for HTML-like tags; exercise mounted-path caching on case-insensitive volumes too.

Release scope: merged [PR #57](https://github.com/fantuz/rekordbox-migration-helper/pull/57). Local OneTagger handoff requires the user to run OneTagger separately; synthetic acceptance covers handoff and tag read-back but does not certify a complete installed OneTagger or rekordbox restore workflow.

## 1.1.3 — 2026-11-16

This patch makes import retries and metadata editing safer, keeps failed saves from changing the working session, and distinguishes missing metadata from genuine zero values.

- Retry failed or cancelled import analysis with a fresh catalog and publish it only after successful analysis, retaining uploaded inputs and the previous active workspace.
- Reject stale manual metadata saves, resets, bulk normalization and MusicBrainz staging using persistent edit revisions. Bind export approval to those revisions and capture values, history and provenance consistently.
- Restore working decisions, references, names, acknowledgements and derived policy state when saving fails. Preserve the prior inventory file when publication fails.
- Preserve unknown duration and size values through XML/ZIP catalog import, snapshots, statistics and zero-value filters; keep explicit numeric zero distinct from missing metadata.
- Align repository safeguard documentation and the main ruleset template with the verified active configuration, including required checks, native CodeQL protection and no bypass actors.

- Automatically publish reviewed version bumps after the main build and security checks pass, reusing validated packages and rejecting changed source commits, missing release notes or existing tags. Retain the manual release workflow for recovery.

Upgrade notes: reload open browser tabs after updating so they receive the current metadata edit revision. Older imported catalogs that already stored unknown duration or size as zero cannot recover that distinction automatically; reimport the original XML and ZIP to rebuild those values accurately.

## 1.1.2 — 2026-11-16

This update improves editing libraries through Linux mounts while preserving Windows/macOS export destinations, and makes workspace recovery and library review more reliable.

- Bind active-workspace actions to the reviewed workspace and revision, reject stale tabs, and retain the previous workspace when import publication fails.
- Recover interrupted uploads, reuse completed files when retrying the same selection, and deduplicate analysis submissions.
- Add source-scoped Audio folders mappings for Windows libraries on Linux/macOS mounts, shared by playback, File health and MusicBrainz eligibility. Local access mappings never rewrite original metadata or exported references.
- Separate exported Windows/macOS references from local playback aliases. Infer the target from recorded paths, validate deliberate destination edits at staging and in both writers, and require an explicit recovery export prefix. Mixed or unknown sources require a target choice.
- Constrain new local audio mappings to server-selected home/data folders, detected volumes or explicitly configured audio roots; reject sibling-prefix and symlink escapes. Resolve the CodeQL path findings and replace the browser test's URL-prefix assertion with exact parsed-origin checks.
- Sort full filtered collections before pagination across metadata, history, insights and intelligence results; retain per-tab sources, filters and sort choices through navigation and reload.
- Complete MusicBrainz batch sorting, including candidate, confidence, year, community rating and saved file-status criteria. Preserve sort choices through previews and refreshes; keep saved File health evidence distinct from current playback availability.
- Review alternative MusicBrainz recordings and select an explicit release for album or release-year staging. Retain provenance and invalidate stale approvals without changing personal stars.
- Add colored zero-duration and zero-size metadata filters to captured duplicate review and DJ insights, preserving unknown values and comparison siblings. Refresh duplicate availability badges after local mapping changes.
- Add DJ insight perspectives for missing BPM/key, played tracks without manual cues, four-star favourites without manual cues, and tracks at least ten minutes long.
- Add Windows/macOS target profiles to the detached Serato legacy-format draft, including source-aware defaults, validated roots and mapped path examples. Report destination collisions and omit affected records and playlist references instead of linking them to another file. Serato application acceptance remains unverified.
- Complete translations and dynamic language switching for the new MusicBrainz, File health, journal, offline sharing and target-path controls across the supported interface languages.
- Include the user-provided MusicBrainz and library-bubble README screenshots in the verified source package, with their documented provenance.
- Extend failure regressions and browser acceptance for mapped playback, export references, navigation, filters and reviewed enrichment. Document repository safeguards and the separate CodeQL findings check. See the [delivery report](https://github.com/fantuz/rekordbox-migration-helper/blob/v1.1.2/docs/DELIVERY-REPORT-2026-11-16.md).

## 1.1.1 — 2026-11-15

This update adds advanced relocation and makes current-library enrichment, queued batches and workflow results easier to use.

- Add opt-in advanced relocation in Media inventory: bounded local folder searches, renamed-file tag/duration matching, ranked candidate evidence, unresolved filters, recovery reports, and backup guidance. Stage and undo reviewed unique references in export copies; recheck candidates and reject stale results. No live library or audio deletion is performed.
- Keep MusicBrainz batches visible in queue order with individual progress and recent completed results. Retry stalled browser status requests, prioritize the running batch in the banner, and release queue reservations when a job is cancelled before its worker starts.
- Rename the enrichment section to Enrich current library. Default to the loaded XML/ZIP environment, offer connected Rekordbox sources, and prepare their metadata locally in the same workflow. Block new batches without an available collection while retaining historical results for review.
- Default new batches to playable tracks, with a deliberate unavailable-audio override, excluded counts, and a second availability check before new provider lookups. Show loading, empty and retry states in category dropdowns; share concurrent requests and cache immutable target lists.
- Keep MusicBrainz progress visible while scrolling, open results directly, preserve dismissal until the queue changes, and respect reduced motion. Add compact side-by-side Rekordbox and Serato export cards on Files & workflow.
- Scroll Browse playlist results into view in Library intelligence and move keyboard focus to the new list without leaving the page.
- Move Chart to playlist into the Library intelligence tool grid as its sixth card, retaining explicit fetch/review controls and bounded result scrolling.

## 1.1.0 — 2026-11-15

This update brings whole-collection sorting, clearer file-health evidence, queued MusicBrainz enrichment, instant personal-star edits, offline bubble charts and opt-in source journal monitoring.

- Sort saved native duplicate-review and file-reference results across the complete filtered collection before pagination. Keep stable page boundaries, accessible headings and loading feedback.
- Add a Playable? column and Not playable filter to File health, with global indexed sorting. Missing and Inaccessible count as No; Unverified and unchecked records remain distinct. Give file-status badges clearer coloured outlines.
- Queue up to eight independently approved MusicBrainz batches through one shared provider worker, with aggregate progress and cancellation. Broaden text matching with bounded fallback searches and up to 20 candidates while retaining exact ISRC lookup and manual match approval. Acoustic fingerprinting is not included.
- Add instant 0–5 personal-star controls alongside the existing colour palette. Save and reset working edits without unlocking advanced fields; captured sources and original audio remain unchanged.
- Add interactive, keyboard-accessible offline bubble charts to shared HTML explorers and minisites using the existing disclosed metadata. Public summaries remain aggregate-only. Restrict page navigation to known local destinations.
- Add off-by-default DB/WAL/journal activity monitoring for saved modern source captures. Wait for stable file metadata before a new private snapshot, throttle refreshes, and discard stale responses after monitoring or selection changes. This detects file activity, not uncommitted transactions or guaranteed live database consistency.
- Increase optional recursive source inventory to 1,000,000 entries or 120 seconds while preserving depth limits, cancellation and unknown evidence for unscanned files.
- Document Serato 4.x library-layout evidence and the limits of the legacy-format draft exporter. Serato 4.x import compatibility remains unverified.
- Extend synthetic regression coverage for global sorting, enrichment queues, instant ratings, offline navigation and delayed journal responses; close the journal test's SQLite connection before Windows cleanup.

## 1.0.9 — 2026-11-15

This stable update adds sortable results and whole-library file-health investigations, simplifies targeted MusicBrainz enrichment, and improves snapshot edition timestamps and playlist/file availability evidence. Source music and rekordbox libraries remain unchanged.

- Add accessible click-to-sort headers to bounded result tables, with a file-status column beside local playback controls. Sorting in paged tables affects displayed rows; File health uses indexed, library-wide server sorting.
- Add opt-in, cancellable local File health scans with SQLite-backed status totals, search, filtering and global sorting. Distinguish not-yet-checked records from scanned Unverified evidence; no original media or database is modified.
- Simplify MusicBrainz enrichment with a quick target selector for balanced genres, deterministic random, specific genre/album/year/playlist and missing metadata, plus explanatory parameters and unchanged consent/staging safeguards.
- Fix storage-reconnection focus refresh to bypass the SQLite audio-status cache (with focus-event throttling); distinguish absent native playlist membership from genuinely empty playlist collections and keep unknown membership counts unverified.
- Record exact snapshot save times with timezone-aware UTC timestamps and display local date/time/zone across snapshot selectors, keeping older date-only records compatible.

## 1.0.8 — 2026-11-15

Improve local-library access, compact navigation guidance, MusicBrainz enrichment, duplicate review density, and persistent advisory file-health evidence. No changes are made to original audio or Rekordbox databases.

- Add bounded SQLite-backed local audio-file evidence shared by playback availability and duplicate comparisons. Display playable, missing, inaccessible and unverified classifications with a refresh action and advisory filtering; no source modifications or automatic deletions.
- Consolidate temporary-copy and page-specific information banners into the shared, responsive header between titles and selectors. The Play history, Collection statistics and Library lab explanations retain translated content and working help links behind Details.
- Highlight the local-library entry on the home page and shared header; use category-only, smaller multiline bubble labels.
- Add shared loading feedback after 200 ms, elapsed time and a one-second waiting notice, with a clearer message after 30 seconds without a response or progress change. Keep background status checks quiet and clear feedback after completion, cancellation or failure.
- Remove the permanent selection-like accent from Saved investigations; mark only the current sidebar page as active, preserving a distinct keyboard focus outline.
- Give MusicBrainz a dedicated page under Enrich, with its own snapshot selector and consistent shortcuts, journey steps and background result links.
- Give captured-library duplicate candidates more width and denser rows, compare records in compact cards, and keep review actions above the records.

## 1.0.7 — 2026-11-15

Features already included in the previously published v1.0.7 release are recorded here rather than attributed to v1.0.8.

- Add Japanese, Arabic with right-to-left layout, European Portuguese and Brazilian Portuguese to the web interface and offline explorers; preserve regional preferences and mixed-script library metadata.
- Connect captured master.db sources to statistics, native duplicate review, recorded file references and saved play history without requiring XML/ZIP imports.
- Add granular, reversible saved-investigation cleanup with dependency previews and restore support.
- Space the shared collection label and selector, emphasize the direct snapshot action, and reduce the temporary-copy banner to one sentence.
- Test native source switching, unknown metadata, history ordering, cleanup/restore and immutable inputs with synthetic regression fixtures.
- Hardened database discovery and direct-file selection, with explicit legacy v5 companion-file inspection and stricter XML ratings/key handling.
- Added larger resumable MusicBrainz background pilots, saved-batch progress and separate tag evidence.
- Added playlist contents, collection lenses, repeated-history detail, reviewed ListenBrainz chart M3U8 export and a detached Serato database/crate draft.
- Added local default-player controls across live track views, compact metric cards and colour-coded navigation.
- Added a maintained factual README feature inventory and synthetic interface screenshots generated by GitHub browser checks.
- Limited screenshot examples to 12 explicitly invented records; release verification rejects audio files and recognized library databases.
- Keep duplicate review in split panes or an accessible side drawer, retain its actions in view, and bring chart/report actions and investigation previews ahead of long lists.


## 1.0.2 — 2026-11-13

This update adds guided library workflows, clearer access to advanced tools and shareable offline summaries with explicit privacy choices.

- Add resumable migration and integrity journeys with explicit evidence states and shared collection context.
- Promote offline sharing with public aggregate, selected-list and private presets, field disclosure and XML-only input.
- Make snapshot comparison, metadata editing and MusicBrainz easier to discover with labelled accent cards.
- Add playlist-overlap, saved-session progression, collection-evolution and staged-duplicate-impact views.
- Add per-operation cooperative cancellation, cached duplicate pagination and 33k/100k GitHub performance checks.
- Reuse verified release artifacts only for the exact trusted main commit and version, and cache the pinned Linux runtime.
- Add 139 translated interface messages across German, French, Italian, Spanish, Greek, Polish, Czech and Russian, keeping all nine interface languages complete.
- Refresh validation guidance and distinguish user-reported success from unverified compatibility.

## 1.0.1 — 2026-11-13

This update adds a self-contained Linux application, clearer review of duplicate groups and step-by-step instructions for preparing and restoring library copies.

- Self-contained Linux x86-64 TAR.GZ with bundled Python/dependencies, a glibc 2.28 build baseline, Ubuntu 22.04 executable checks and an XDG workspace. Linux source remains available.
- Five-archive release verification and download tables include the new native Linux package.
- Source discovery reads location fields from rekordbox Agent options and saved preferences, finds external Master folders, and maps Windows/Mac profile hints inside user-mounted volumes without mounting disks or exposing unrelated options.
- Multi-copy review lists all members, supports donor exclusions, previews accumulated cue/rating conflicts and direct-match requirements, and stages compatible donors with reversible batch history.
- Prominent, translated ZIP/XML creation and restore instructions link to a bundled step-by-step guide. The guide distinguishes native restore from alternative XML import and explains separate audio preservation.
- English interface and Markdown spelling checks run in GitHub CI. Native builds run independently, with macOS 26 used for Apple Silicon validation. A Windows 11 restore report is recorded with the approximate user-recalled version and its limits.

## 1.0.0 — 2026-11-13

The first 1.0 milestone brings the current library analysis, cleanup preparation and migration tools together in Windows x64, Mac Intel, Mac Apple Silicon and Linux source downloads. Native rekordbox ZIP restoration remains experimental and needs an isolated Windows restore test.

- Library tools include duplicate/cue review, reference and cloud-copy checks, snapshot comparison, analysis/STEMS audits, history browsing and genre/BPM preparation coverage.
- DJ insights, tonality/tempo statistics and offline HTML/ZIP metadata explorers support reviewing a collection without sharing audio or private comments.
- Nine interface languages, retained decisions/reports and acknowledged temporary-copy cleanup support repeatable local workflows. MusicBrainz remains an optional, explicitly enabled proof of concept.
- Release notes now list all six downloads directly: four platform archives, checksums and the complete commit log with full messages. Linked commit summaries include merged branches and a comparison with the previous stable release.

- Colour cloud: explicit loaded-library capture, visible source/loading/empty states, bounded group-detail calculations and a large-library regression.
- Bubble maps: expanded canvas, stable wider circle spacing and a fixed horizontal category-detail panel.
- Readability: grouped, resizable text navigation, compact header, balanced summary cards and larger duplicate-review controls and comparison details.
- File view: comments open directly, labelled colour palette saves without unlocking, and private export recaps retain saves and resets. Working colour edits map to verified native IDs or documented XML RGB values.
- Language changes preserve inspected comparisons, keeper choices and draft options; removed comparisons use a valid fallback.
- Centred operation progress blocks navigation during long tasks. Native ZIP copying and verification report progress inside large members.
- Download badges follow the project platform layout; new package/artifact names omit the preview suffix and release notes generate platform links.
- Additional translation-catalogue, locale/storage, responsive-layout and three-engine browser checks run on GitHub alongside native package validation.

## 0.4.5 — 2026-11-13

- DJ Insights: most/least played, preparation opportunities, rediscovery and repeatable random picks, with separate saved-count, history-entry and session evidence.
- Interactive library bubbles and Colour cloud: drill into genre families, artists, years, musical keys and saved track colours; size by track count, recorded usage or duration; save a personal colour legend and export SVG/CSV reports.
- Tonality & tempo: saved-key coverage, BPM histograms, mean/median/range and duration statistics. Unknown values stay explicit.
- Per-track File view: freely staged Comments in a collapsed editor, with explicit unlocking for other metadata and guarded XML/native-copy export.
- Library lab: snapshot cue/rating/playlist comparison, metadata consistency, collection coverage and analysis/STEMS asset audits. Retained snapshots also support play-history browsing and offline HTML/ZIP metadata explorers.
- Opt-in MusicBrainz proof of concept: bounded sampling, selectable request pacing, separate local evidence and a disable flag. No background provider queries.
- Temporary analysis copies are removed on acknowledged shutdown; reports, review decisions, comments and deliberate exports remain available.
- Automatic native builds for pull requests and `main`, automatic preview releases for version tags, a web release form, checked package/source digests and dependency audits. Windows x64, Mac Intel, Mac Apple Silicon and Linux source downloads are included.

Native ZIP restoration inside a licensed Windows rekordbox instance still needs real-world validation. Mac packages are ad-hoc signed and are not notarized. Keep an untouched rekordbox backup before preparing transformed copies. Private libraries and audio are not distributed.

## 0.4.0 — 2026-11-12

Initial public portable preview: local library analysis, duplicate/cue review, copy preparation and Windows/macOS/Linux packages. Later library-lab and DJ-insight features are included in 0.4.5.

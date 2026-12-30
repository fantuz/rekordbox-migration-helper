# Format, STEMS and native source inspection

Library lab includes **Formats & STEMS**, **STEMS workflows** and **Native source insights**. They save local evidence reports. Combine section, severity, validation, asset family/provider, cache state, source eligibility/provider and text filters; the JSON download includes all matching rows beyond the visible page. The [STEMS workflow guide](STEMS-WORKFLOWS.md) covers session declarations, NI containers and provider-cache completeness.

## Formats & STEMS

Select a saved snapshot, enter one or more absolute folder or backup-ZIP paths, one per line, and choose **Inspect formats**. Up to 20 scopes are accepted. A folder can contain device exports, player settings, ANLZ files or named STEMS candidates; a native desktop database is not required for the file checks. ZIP members are read directly without extraction.

| Format evidence | Checks performed | Remaining limits |
| --- | --- | --- |
| PMAI analysis containers | Framing, declared file/section lengths, section order and repeated tags; bounded PQTZ tempo/time validation; legacy/extended cue groups and known nested entries | Unknown sections are retained as identifiers. Individual waveform, phrase and vocal-detection payloads are not fully decoded. |
| Non-PMAI `ANLZ*.3EX` | Recognizes the observed desktop MessagePack embedding layout and reports whether it carries a native track ID or an unassigned ID. PMAI files with this extension receive container checks. | Unknown layouts remain unsupported. An embedding alone cannot identify the audio or establish native STEMS readiness. |
| PQTZ tempo | Known 24-byte header, beat count, increasing raw times, beat/BPM values, distinct tempos in BPM, signed header shift and effective first/last timestamps | Negative effective times remain preroll evidence. Unknown headers retain Unsupported nested evidence. Saved BPM comparisons require one unambiguous captured file reference. A path match does not independently establish audio identity. Variable grids need review rather than automatic correction. |
| PQT2 extended grid | For revisions `0x01000002` and `0x02000002`, checks the declared count and fractions (0–999 microseconds within a millisecond). For the desktop revision `0x02000002`, identifies populated and cleared tables. Reports a nonzero value in bytes 48–51, which Recordbox and Beatgrid Reconstruction read as a **Set 1.1** bar start (the one-based DAT beat), and rejects one beyond a populated table. rekordbox 7.3.0 left these bytes at zero. | A standalone EXT cannot establish which DAT it mirrors. Previewing a nudge checks a populated desktop table, and the bar start of a cleared one, against the companion DAT. Unknown revisions remain unsupported. |
| PCOB / PCO2 cues | Separate hot/memory groups; declared entry counts and bounds; known cue/loop times; extended UTF-16 comments including required final NUL for nonempty known-profile comments | Legacy active-loop evidence is retained separately from extended comments. Missing extended active-loop data stays unknown. Unsupported entry revisions are shown rather than guessed. |
| PSSI phrase structure | Versions 0 and 1, 32-byte header, 24-byte entries, count, mood, end beat and bank. Each retained entry includes its stored index, one-based start beat, numeric kind and nine additional 16-bit words. | The mood determines the displayed phrase type. An unrecognized kind retains its number. The mask is inferred from the header. Beat positions refer to the source grid. |
| Player settings | Recognized MYSETTING.DAT, MYSETTING2.DAT, DEVSETTING.DAT and DJMMYSETTING.DAT layouts, lengths and CRC16/XMODEM | DJMMYSETTING covers header plus payload; the others cover payload only. Unknown payload revisions remain unsupported. No settings are written. |
| Classic `export.pdb` / `exportExt.pdb` | File/page alignment, header, table count, unique table types and initial/final page pointers | Header recognition does not decode device tracks or validate every page, row, relationship or player. |
| `exportLibrary.db` | Separate OneLibrary filename evidence | Encryption, schema and records are not decoded. Classic catalog changes cannot be assumed to update OneLibrary. |
| Recordbox `PDSTEMS1` cache | Magic, bounded frame count, exact logical byte length, four stereo sources at 44.1 kHz, duration and PCM16 layout. Original filenames identify the speed or quality variant and allow same-folder pairing by cache key. | Renamed files can still pass structural checks. The header carries no model or source identity. [Checking a Recordbox STEMS backup](STEMS-WORKFLOWS.md#checking-a-recordbox-stems-backup) |
| NI `.stem.m4a` / `.stem.mp4` containers | Bounded ISO boxes, versioned NI JSON, four producer labels, mix/stem enable flags, stereo sample entries and presentation/edit timelines | Codec profiles, audio decoding, sample tables, mix consistency and target-player acceptance remain unverified. Generic five-stream media is not sufficient. |
| RB Stems Plus cache | Location marker, model/key layout, eight-channel FLAC STREAMINFO, finite RBD1/RBD2 descriptors, manifests and retention | Per-location completeness and selected source size/mtime consistency are metadata evidence; native preparation and audio identity remain unknown. |
| `.rbsc` and other named candidates | Filename evidence and supported container signatures | No native STEMS-ready count or player compatibility is inferred from a name or extension. |

Validation states are **Recognized**, **Corrupt**, **Unsupported** and **Not checked**. Recognized describes the checks listed for that format, not complete recovery or audio playback. Structural problems, unsupported semantics and budget-limited evidence are separate findings. In nested cue groups, entry-validation details remain available under **Show evidence**.

PQTZ reports retain raw timestamps and the signed header shift separately, with
effective endpoints calculated once. PSSI presence remains a separate boolean
from its nested structural checks. A framing-recognized container can therefore
contain an unsupported or budget-limited nested revision. Expand **Phrase
entries** to inspect the original beat numbers and header bytes 28 and 29.
The report checks that starts increase and fall between beat 1 and the
declared end beat. **Show evidence** includes the complete decoded header
in hex. Converting a start beat to a playback time requires a matching source
grid. The meaning of header bytes 28 and 29 remains unknown. STEMS readiness
requires separate evidence. The inspector reads up to 4,096 phrase
entries per section and retains details for up to 64 across the file.

![Expanded PSSI report for two synthetic phrases, showing their start beats, types and raw words.](screenshots/phrase-entries.png)

The inspector reads at most 2 MiB per prefix and 8 MiB of metadata per run. Local NI containers additionally support sparse metadata seeks within that actual-byte budget; ZIPs retain prefix-only inspection. It never allocates PCM buffers from a cache's declared frame count. A length-consistent Recordbox cache above the inspection policy's 12-hour limit stays Not checked; a policy limit alone does not establish corruption. Analysis inspection allows at most 1,024 sections and 4,096 entries per cue group; retained position details are capped at 64 per group. Inventory retains the existing directory, entry and time limits. Inspection checks a soft deadline between operations; a slow operating-system read can still delay cancellation until the next checkpoint.

The optional SHA-256 checkbox reads selected candidate bytes within the shared 256 MiB hash budget. Reports label newly computed fingerprints as **computed**: there is no trusted expected digest for an arbitrary selected file. A fully read ZIP member additionally has its embedded CRC checked. Identical analysis-member-set verification remains a separate comparison. Header inspection and full-file fingerprinting have separate byte counters; skipped, changed, unavailable and budget-limited files cannot become fully fingerprinted results. Local source stamps and the selected ZIP stamp are checked before report publication.

The [official rekordbox FAQ](https://rekordbox.com/en/support/faq/rekordbox7/) describes three-stem and four-stem modes. It also identifies `.rbsc` as DRUM CAPTURE samples with account and export restrictions. PSSI phrases and PVDI vocal activity are analysis evidence, not separated audio. This feature does not download models, perform separation, rewrite caches or delete assets.

### Which USB catalog did Workbench find?

In **Formats & STEMS**, inspect the drive folder or its backup ZIP. Choose **USB catalog folder** in the findings filter to see the observed filenames in each `PIONEER/rekordbox` directory. For ZIPs the path before `!/` identifies the archive. If a directory has multiple spellings of a catalog name, the count follows one example. Loose catalog files elsewhere retain their individual findings.

`export.pdb` names the classic Device Library catalog, `exportExt.pdb` is its companion, and `exportLibrary.db` names OneLibrary (formerly Device Library Plus). A mixed directory has both main catalog names. The two catalogs can contain different playlist orders and histories. Check the specific player and firmware against AlphaTheta’s list. [Official USB export compatibility](https://rekordbox.com/en/support/usb-export/) · [AlphaTheta OneLibrary FAQ](https://rekordbox.com/en/support/faq/onelibrary-7/)

The folder finding uses filenames already observed in this scan, including when the content-read budget runs out. A partial scan can miss siblings. Individual classic-file findings give the available header checks. OneLibrary records, catalog agreement and player playback remain unverified. For a public example, the rbox v0.3.1 mixed export contains both catalogs under the same directory. [rbox v0.3.1 fixture](https://github.com/dylanljones/rbox/tree/9677e21448fe3a8462111b7df099b5608efcba90/.testdata/RBv7/demo/export/PIONEER/rekordbox)

## Preview a beat-grid nudge

1. Load the collection XML and its matching desktop **Backup Library** ZIP using **Use XML/ZIP backup**. Open **Library lab → Formats & STEMS → Shift a beat grid**. Search by title, artist or track ID and choose a track.
2. Choose **1 ms earlier** or **1 ms later** and click **Preview shift**. Confirm the recorded media path, compare the first and last beat times and check which files will change. If Workbench cannot establish which files belong to the track or cannot interpret a timing section, the preview explains what blocked the edit.
3. Click **Download analysis ZIP**. The ZIP contains just that track’s analysis set. Keep the full native backup for **Restore Library**. The preview and download both leave the imported backup and the installed library intact.

![Preview of one track's first and last beat times and affected analysis files](screenshots/beat-grid-nudge.png)

The shift moves each stored beat by the same millisecond. Beat numbers, tempo changes and the existing signed header offset are preserved. If the EXT contains a populated `PQT2` table, revision `0x01000002` or `0x02000002`, Workbench checks its beat count, first and last records, and checksum against the DAT. A verified table is cleared in the output, keeping its revision, matching a one-click whole-grid shift observed in the desktop application. A nonzero bar start in bytes 48–51 stays in the cleared table and the preview names its beat. rekordbox was not seen writing one; see [Set 1.1 in rekordbox](#set-11-in-rekordbox). Already-cleared and absent tables retain their respective forms. Verified companion files travel with the DAT, including any preserved cues, waveforms and embeddings.

A nudge requires every stored and effective beat time to fit in 0–4,294,967,295 ms before and after the edit. For example, a beat at −1 ms blocks a 1 ms shift to the right even though the result would be zero. Read-only comparisons retain those beats. Workbench accepts EXT fractions or a bar origin only when the DAT and EXT each name the same media path once and the table matches the DAT. When that check fails, Workbench compares DAT milliseconds alone.

The desktop behavior was checked against two independent tracks. Both have a DAT, EXT, 2EX and 3EX. One has 725 beats and a populated secondary table. The other has four beats and no secondary table. The after-files matched for all eight members.

The older revision `0x01000002` was captured separately in rekordbox 7.3.0 on 18 December 2026. The track had 551 beats at 124 BPM and a populated table. One click of **Shift the whole Beatgrid right** moved every stored beat by 10 ms and left the signed header offset at zero. It emptied the table to its 56-byte header with the revision unchanged, and nothing else in the DAT, EXT or 2EX changed. One click left restored the DAT byte for byte, while the table stayed empty. That is the same form as the desktop revision, so Workbench treats both alike. Workbench nudges by 1 ms; the click step in rekordbox was 10 ms in that capture. Loading the track also created a `.3EX` file. In the 34,334 EXT files of one rekordbox 7 library, 14% of the tables had the older revision. A new-grid placement, a BPM edit, and timing changes on USB devices each require different evidence. Workbench limits this editor to a uniform nudge on an eligible desktop backup. [Recordbox implementation and validation](https://github.com/fantuz/recordbox/pull/22)

The same timing rules apply when Workbench restores a native-only track to collection XML. For example, a stored beat at 257 ms with a −7 ms header offset exports at 0.250 seconds. The track keeps its own summary BPM while each grid entry retains its individual tempo. In Duplicate review, a grid match requires the same effective beat times, tempos and beat numbers. Older saved workspaces lack timing-aware fingerprints, so their grids remain unconfirmed until a fresh import.

### Set 1.1 in rekordbox

Workbench does not change bar numbering. These captures record what a tool that does must reproduce. They come from rekordbox 7.3.0 on 18 December 2026, on three tracks: one with a cleared `0x01000002` table and two Dynamic grids with populated `0x02000002` tables.

- **Set the first beat of a bar to the current position** takes the beat nearest the playhead, before or after it, and moves it onto the playhead. Every stored beat moves by the same whole number of milliseconds, the rounded distance between the playhead and that beat, and bars are numbered from it. Tempos, the beat count and the signed header offset stay the same. With the playhead 28.9 ms after a beat, every beat moved 29 ms later. With the playhead 1.05 ms before a beat, every beat moved 1 ms earlier. With the playhead on a beat, only the numbering changed.
- A populated table is emptied to its 56-byte header with its revision kept, even when no beat moves. A table that is already empty stays empty. rekordbox left bytes 48–51 at zero on all three tracks.
- On one track, a Set 1.1 that moved no beat also added a beat at the end of the grid, where the track ends.
- rekordbox writes the files when the GRID panel closes. It rewrites a track's files, with the same bytes, when it unloads a track that was edited in that session. Undoing a grid edit after the panel has closed changes the display but is not saved, and reloading the track discards it.
- Loading a track puts the playhead on the grid's first beat. One **Fine** beat jump is 220 samples, about 4.99 ms. One whole-grid shift click is exactly 10 ms on Dynamic grids too.

The emptied table cannot be rebuilt in rekordbox. The DAT can be put back exactly with whole-grid shifts and Set 1.1 at a calculated playhead position. [Capture details](https://github.com/fantuz/recordbox/pull/243#issuecomment-7855083606)

## Native source insights

Capture a modern native library into a saved snapshot, select **Native source insights**, and choose **Check native evidence**. Older snapshots and XML-only sources may lack these fields; a fresh native capture is required to recover them.

- Composer, remixer, original artist and lyricist IDs resolve through the captured artist table. Resolved, unresolved, empty and not-captured values remain distinct. A lyricist foreign key is not displayed as an artist name.
- Release date, disc/track numbers, hot-cue autoload and raw analysis flags retain their captured values. Native BPM scaling, track duration in seconds and cue times in milliseconds are explicit. No native STEMS-ready flag is inferred.
- Cue checks identify unsupported native kinds, missing/invalid start times, invalid loop ends and inconsistent active-loop evidence. Native hot slots A–P retain their existing Kind mapping; an eight-pad device layout does not change that mapping.
- Smart-playlist definitions expose all/any logic, condition labels, operators, raw values, key lookups and signed MyTag IDs. Aliases include grouping → colour, producer → composer and counter → play count. BPM-rule units remain unverified rather than being guessed from value magnitude.
- Unsupported conditions are retained for inspection. Rules are never executed or applied to playlists. Document/entity declarations, nested unsupported structures, malformed definitions and excessive sizes/counts are held. Definitions above 64 KiB retain their criteria hash rather than their full text. The inspector allows at most 128 direct conditions.

A Native source insights report keeps at most 50,000 findings unless you choose a larger limit, up to 500,000, under **Findings kept per list** in Library lab. The summary gives the number of findings, the number kept and the limit, and **findings complete** is No when some were not kept. Counters still describe all checked evidence. A saved report opens and pages in about the same time at any size; sorting and search read every matching finding. Single-track details also expose captured native evidence. These records and smart rules stay in private snapshots/reports and are excluded from shareable metadata exports.

## Backup coverage correction

The four known player-settings basenames are classified before generic `.DAT` analysis files. Device catalogs have their own component. Optional ZIP byte verification also checks recognized settings CRCs: a sound ZIP member can still contain invalid settings bytes, and the report distinguishes those results. Captured `.3EX` references are checked as exact files; a `.2EX` sibling does not cover them.

## Evidence and validation

These screenshots use generated synthetic records and files from the real-server browser checks:

![Formats and STEMS controls, evidence counters and report filters](screenshots/formats-stems.png)

![Native source insights and filtered smart-playlist evidence](screenshots/native-source-insights.png)

The work follows independently checked public layouts and the pinned [Recordbox implementation](https://github.com/fantuz/recordbox/tree/2cbe1de9bca9042dbab0676c6866ce1f6dcc1988). Its MECHANICS.md is a research ledger, with some stale entries and local-only reverse-engineering claims; it is not an official compatibility contract. The [broader integrity review](RECORDBOX-INTEGRITY-REVIEW.md) distinguishes the new engine/workflow changes, public PQT2 checks and remaining assumptions. Additional NI and cache-provider sources are pinned in the [STEMS guide](STEMS-WORKFLOWS.md).

Development checks independently inspected 15 public [rekordcrate fixtures at a pinned revision](https://github.com/Holzhaus/rekordcrate/tree/68cd702e9c78bde4b9eab477e0a7547a0cb69768/data). Their cue lists were empty; populated cue coverage in CI uses invented entries, with complementary legacy active-loop and extended-comment assertions. Public binary fixtures and local libraries are not distributed with this application.

Unit checks exercise malformed lengths, overflows, corrupt settings, unknown revisions, source mutation, cancellation, read limits, signed IDs, unresolved fields, rule bounds, filtered pagination and input preservation. Real-server Playwright checks run through the new tabs, filters, downloads, saved reports, native track evidence and mobile controls. They use generated synthetic files and real HTTP/SQLite operations, without intercepting API responses. Native library restoration, model quality, OneLibrary record support and physical-player acceptance require separate evidence.

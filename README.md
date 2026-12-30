# rekordbox Migration Helper · Library Workbench

<!-- project-badges:start -->
<p align="center">
  <!-- Build confidence and release availability -->
  <a href="https://github.com/fantuz/rekordbox-migration-helper/actions/workflows/check-and-package.yml"><img src="https://github.com/fantuz/rekordbox-migration-helper/actions/workflows/check-and-package.yml/badge.svg?branch=main" alt="Cross-platform build and runtime checks" height="20"></a>
  <a href="https://github.com/fantuz/rekordbox-migration-helper/actions/workflows/security.yml"><img src="https://github.com/fantuz/rekordbox-migration-helper/actions/workflows/security.yml/badge.svg?branch=main" alt="Security checks" height="20"></a>
  <a href="https://github.com/fantuz/rekordbox-migration-helper/releases/latest"><img src="https://img.shields.io/github/v/release/fantuz/rekordbox-migration-helper?label=release" alt="Latest stable release" height="20"></a>
  <a href="https://github.com/fantuz/rekordbox-migration-helper/releases"><img src="https://img.shields.io/github/downloads/fantuz/rekordbox-migration-helper/total?label=downloads" alt="GitHub release downloads" height="20"></a>
  <br>
  <!-- Release package architectures -->
  <a href="#start"><img src="https://img.shields.io/badge/Windows-x64%20setup%20%7C%20ZIP-0078d4" alt="Windows x64 installer and portable ZIP" height="20"></a>
  <a href="#start"><img src="https://img.shields.io/badge/macOS-Apple%20Silicon%20ARM64%20%7C%20Intel%20x86--64-333333" alt="macOS portable packages for Apple Silicon ARM64 and Intel x86-64" height="20"></a>
  <a href="#start"><img src="https://img.shields.io/badge/Linux-x86--64-6e5719" alt="Linux x86-64 portable package" height="20"></a>
  <br>
  <!-- Why a DJ might use the project -->
  <a href="#feature-inventory"><img src="https://img.shields.io/badge/DJ_library-health-72509a" alt="DJ library health and maintenance" height="20"></a>
  <a href="SECURITY.md"><img src="https://img.shields.io/badge/privacy-local--first-176d5e" alt="Local-first: files and libraries stay on this computer" height="20"></a>
  <a href="docs/ONETAGGER-RESULTS.md"><img src="https://img.shields.io/badge/OneTagger-bridge-365aa2" alt="OneTagger selection and results bridge" height="20"></a>
  <a href="docs/LOCALIZATION.md"><img src="https://img.shields.io/badge/interface-13%20languages-2e7d32" alt="Thirteen interface languages" height="20"></a>
  <br>
  <!-- Openness, contribution and source details -->
  <a href="LICENSE"><img src="https://img.shields.io/github/license/fantuz/rekordbox-migration-helper" alt="MIT license" height="20"></a>
  <a href="CONTRIBUTING.md"><img src="https://img.shields.io/badge/contributions-welcome-2e7d32" alt="Contributions welcome" height="20"></a>
  <a href="https://github.com/fantuz/rekordbox-migration-helper"><img src="https://img.shields.io/github/stars/fantuz/rekordbox-migration-helper?style=flat" alt="GitHub stars" height="20"></a>
  <a href="#start"><img src="https://img.shields.io/badge/Python-3.13%2B-3776ab" alt="Linux source runtime: Python 3.13 or newer" height="20"></a>
  <a href="SECURITY.md"><img src="https://img.shields.io/badge/security-private%20reporting-507269" alt="Private vulnerability reporting" height="20"></a>
</p>
<!-- project-badges:end -->

Library Workbench runs locally in your browser. Review duplicate tracks, check file paths and compare your rekordbox library before and after moving to a new computer or upgrading rekordbox.

<!-- project-downloads:start -->
<p align="center">
  <a href="https://github.com/fantuz/rekordbox-migration-helper/releases"><img src="https://img.shields.io/badge/Download-Releases-16794b?style=for-the-badge&amp;logo=github" alt="Download Library Workbench from GitHub Releases" height="28"></a>
  <br>
  <a href="https://github.com/fantuz/rekordbox-migration-helper/releases/latest#downloads">Latest downloads</a> · <a href="#start">Installation</a> · <a href="docs/MIGRATION.md">Migration guide</a>
</p>

| System | Choose this package |
| --- | --- |
| Windows x64 | [Setup EXE or portable ZIP](docs/WINDOWS-SETUP.md) |
| macOS | [Apple Silicon (arm64) or Intel (x86_64) ZIP](docs/MACOS-FIRST-LAUNCH.md) |
| Linux x86-64 | Portable `linux-x86_64.tar.gz` with Python included |

<!-- project-downloads:end -->

<p align="center">
  <a href="docs/screenshots/collection-statistics-counters.png"><img src="docs/screenshots/collection-statistics-counters.png" alt="Collection statistics for 401 example tracks, including ratings, cues and playlists" width="28%"></a>
  <a href="docs/screenshots/tonality-tempo.png"><img src="docs/screenshots/tonality-tempo.png" alt="Tempo histogram and key distribution for the same collection" width="38%"></a>
  <a href="docs/screenshots/library-bubbles-genres.png"><img src="docs/screenshots/library-bubbles-genres.png" alt="Genre bubbles with the 35 techno tracks selected" width="28%"></a>
  <br>
  <em>Collection statistics, tempo and genres in a 401-track sample library.</em> <a href="#interface">More screenshots</a>
</p>

**DJ insights** adds explainable rotation/discovery views, seeded genre-balanced random picks, a clickable bubble explorer and **Colour cloud**. **Tonality & tempo** inspects saved keys, BPM distributions and duration statistics. The per-track file view opens Comments directly and provides a quick colour palette; both stage local working edits without unlocking other metadata. Everything runs locally over retained snapshots. See the [DJ insights guide](docs/DJ-INSIGHTS.md) for evidence sources, unknown values, grouping rules, colour meanings, privacy and copy-export limits.

The interface is available in English and twelve other languages. Controls and offline explorers are localized; source metadata, paths, machine-readable fields and raw diagnostics retain their values. Routine panels use concise technical wording, with detailed procedures in the built-in **Documentation** view. See [translations](docs/LOCALIZATION.md), [Unicode/input checks](docs/UNICODE-INPUTS.md) and [contributing](CONTRIBUTING.md).

See the [migration workflow](docs/MIGRATION.md), [format sources for v5/v6/v7 XML and native libraries](docs/FORMAT-SOURCES.md), and [path discovery, analysis/STEMS audit and play-history guide](docs/DISCOVERY-ASSETS-HISTORY.md). The light interface uses blue, teal, amber and purple navigation accents, compact counters and rounded, spaced sections. Statistics and offline explorers separate addition year from release year. Native histories remain private local snapshot data, browsable after temporary database cleanup.

**Keep a fresh, untouched backup created by rekordbox Backup Library outside this workspace before generating transformed files. Preserve the audio separately when it is excluded from the backup. Native ZIP restoration in rekordbox remains experimental.**

## Related projects

[OneTagger](https://github.com/fantuz/onetagger) complements Library Workbench with automatic metadata lookup, manual audio-tag editing, Quick Tag and file renaming. Desktop and command-line packages are available from its [releases page](https://github.com/fantuz/onetagger/releases/latest).

Use **Enrich → OneTagger enrichment** to select the installed CLI, scan tags and run a batch of up to 100 tracks. Review the enriched copies before applying selected files with backups. You can also download copies or stage individual library fields. [OneTagger setup and workflow](docs/AUDIO-MATCHING-AND-ONETAGGER.md#run-onetagger-in-workbench) · [Results report format](docs/ONETAGGER-RESULTS.md)

## Library format credits

- Dylan Jones’s **pyrekordbox** supplies the desktop database helpers used by Workbench and documents the v6/v7 schema and ANLZ sections. **rbox** supplies the public v7 mixed USB export used to check how classic Device Library and OneLibrary catalogs coexist. [pyrekordbox](https://github.com/dylanljones/pyrekordbox) · [rbox fixture](https://github.com/dylanljones/rbox/tree/9677e21448fe3a8462111b7df099b5608efcba90/.testdata/RBv7/demo/export/PIONEER/rekordbox)
- **rekordcrate** supplies public analysis fixtures and cue layouts. Robin McCorkell’s cue-comment correction clarified the UTF-16 terminator. **vdj-ui** documented the signed timing shift that Workbench reports alongside the raw beat timestamps. [rekordcrate](https://github.com/Holzhaus/rekordcrate) · [Cue-comment correction](https://github.com/RobinMcCorkell/rekordcrate/blob/85f25448950b8cb665449a305e71eb61d332df5b/src/anlz.rs#L285-L315) · [vdj-ui timing change](https://github.com/teknopaul/vdj-ui/commit/7b33c57344c4cb6bb745d8f84dea445c732bc2a1)
- Adam Sardo’s **recordbox** provides the mood-specific phrase labels consulted by Workbench. The **fantuz recordbox** fork provides the sibling importer, grid and STEMS-cache implementations used in our cross-project checks. [Original recordbox](https://github.com/adamsardo/recordbox) · [fantuz recordbox](https://github.com/fantuz/recordbox) · [Workbench integrity review](docs/RECORDBOX-INTEGRITY-REVIEW.md)
- The **SQLite** project documents database and write-ahead log framing. **SQLCipher** supplies the encrypted SQLite engine used via Workbench’s Python binding for desktop snapshots. [SQLite database and WAL format](https://www.sqlite.org/fileformat.html) · [SQLCipher](https://github.com/sqlcipher/sqlcipher)
- **AlphaTheta** publishes the collection XML format list and the application manuals used to interpret XML exports and supported workflows. [XML format list](https://cdn.rekordbox.com/files/20200410160904/xml_format_list.pdf) · [rekordbox developer documentation](https://rekordbox.com/en/support/developer/?lang=en)

The format references identify the fields and fixtures behind individual checks. The compatibility guide records the desktop and USB operations that Workbench supports. [Format sources](docs/FORMAT-SOURCES.md) · [Compatibility guide](docs/COMPATIBILITY.md)

## Native collection views and saved investigations

- Selecting a captured `master.db` supplies Collection statistics, Duplicate review, File references and Play history without an XML/ZIP workspace.
- [Library history](docs/LIBRARY-HISTORY.md) shows removals, playlist rebuilds and edits over time from saved captures, each marked here, elsewhere or unknown. It has a timeline, a collection-size chart, batches checked against a plan or Dropbox, optional automatic captures, a one-year history window and a 20% free-space rule that never deletes your snapshots, captures or reports.
- **Duplicate review** adds recorded ISRC, duration, file size and extension evidence to candidate review. Compare native candidates by path, artist and title, or ISRC, then save review classifications locally.
- **File references** groups current, original and analysis paths by folder, volume, extension, cloud location or path platform. Quick searches surface changed or shared paths, missing references and platform differences across the filtered collection.
- **Collection statistics** compares recorded library sizes with the latest explicit File Health observations. See unique recorded-path estimates, cloud-referenced totals and how much was found at declared or mapped paths. [Collection views guide](docs/NATIVE-COLLECTION-VIEWS.md)
- Saved investigations offers item/category selection, a dependency preview and reversible archiving of captures, snapshots, reports, MusicBrainz batches, journeys, discovery/storage reports and inactive workspaces. Incomplete source analyses can also be removed.
- Start fresh by archiving current investigations and staged edits, then optionally delete archived analyses permanently after a separate preview. Original libraries, audio, inputs and completed exports are kept.
- Reuse bounded, persistent cached results for saved-collection statistics, duplicate review and file references; changing the source evidence or review decisions invalidates the relevant result. Clear result/provider caches independently of saved reports.
- Cloud connections reuses folder suggestions when you return to the same collection. Each refresh checks the current account and folder attachment.
- The central progress dialog identifies the cloud provider and current file or folder. Metadata scans count pages, entries and library tracks. Confirmed single-file downloads show transferred bytes against the approved size.
- Restore a cleanup from the same page. Archiving clears menus but retains disk space; original libraries, audio, uploaded inputs and exports are preserved.
- The shared collection header provides a direct **Save a snapshot for insight tools** action. Snapshot creation is an explicit choice.

See [Native views and investigation cleanup](docs/NATIVE-COLLECTION-VIEWS.md) for scope and limitations.

## Interface

These captures use 12 invented test records. No real music catalogue or audio is bundled.

![DJ insights with track preparation, play distribution and compact summary cards](docs/screenshots/readme-library-insights.png)

DJ insights brings saved metadata, preparation evidence and play distribution into one view.

![Track details with comments, colours and a local playback button](docs/screenshots/readme-track-editor.png)

Track details keeps listening, comments, colour choices and working edits together.

![Playlist explorer with captured track order and per-track playback controls](docs/screenshots/readme-playlist-explorer.png)

Library intelligence explores saved playlist membership and order. See [screenshot provenance and regeneration](docs/SCREENSHOTS.md).

### More views from a real library

The next two screenshots were provided by a user from their own music collection (unlike the synthetic CI examples above). They contain visible track titles, genre labels and aggregate counts, but **no audio files or databases**. They are included with explicit permission.

![MusicBrainz enrichment with candidate review, provider evidence and batch counters](docs/screenshots/musicbrainz-enrichment-real.webp)

MusicBrainz enrichment compares local tags with public recording candidates; all identity approvals remain reviewable and provider lookups are opt-in.

![Interactive library bubbles showing the distribution of saved genres](docs/screenshots/library-bubbles-real.webp)

Library bubbles explores metadata categories visually, including unknown genres and mixed families. The current category breakdown and navigation are generated locally.

## Feature inventory

- Start with a clickable **Workflow map** showing inputs, transformation,
  enrichment, verification and outputs, with direct links to the tools.
- After loading a native capture, XML or XML+ZIP pair, explicitly prepare or
  reuse the internal metadata snapshot for bubbles and optionally scan local
  files. These need no additional manual Rekordbox export. See
  [workflow and preparation requirements](docs/WORKFLOWS.md).
- Media inventory names its loaded XML+ZIP workspace, separates optional path
  mapping, restores saved scan folders and lets you remove folders from the
  next scan. Step indicators, clickable status counters, compact reference
  details and staging explanations distinguish the next settings from saved
  scan evidence.

A factual overview of the current source tree. Release downloads may lag behind `main`; the draft items below retain their stated limits.

**Inputs, discovery and compatibility**

- Discover likely rekordbox data folders from platform defaults, saved application settings and selected search roots.
- Discover custom Dropbox team/customer layouts and local Google Drive locations,
  with provider/OS evidence, bounded searches and explicit source selection.
  Review possible relocation against saved paths; missing prior evidence stays
  unknown. See [cloud-folder discovery](docs/CLOUD-DISCOVERY.md).
- Use [Cloud connections](docs/CLOUD-CONNECTIONS.md) to authorize Dropbox or Google Drive, retain those detected candidates, and preview account/source/folder matches before explicitly attaching a location. Selected-file download folders can be separate from the provider desktop root; conflicting or incomplete evidence stays unverified.
- Review full-relative-path suggestions when captured references use an old Windows profile or a cloud-relative library root. An explicit logical `/` choice and longer Audio folders aliases support mixed recorded prefixes; neither discovery nor a filename match attaches a folder automatically. The attachment review counts unmapped rekordbox cloud-library tracks (`/contents_<id>/…`) separately and, for Dropbox, offers the folders that map them after checking two exact paths; Audio folders offers `/contents_<id>` prefixes too.
- Review separate browser-platform, Workbench-host and captured-path-style hints when moving between Windows, macOS or Linux. Ordered folder choices retain manual entry; filesystem validation runs on the Workbench host and attachment remains explicit.
- Inspect `master.db` directly or through its containing folder, including differently cased filenames.
- Capture modern databases and their journals into private copies before querying them; detect changing sources. Check database/WAL page sizes before private recovery, and request a fresh capture when nonempty WAL and rollback journals coexist. See [database capture checks](docs/FORMAT-SOURCES.md#database-and-journal-capture).
- Report database integrity, required schema fields, track counts, cues, playlists and reference issues.
- Inspect standalone collection XML without requiring a backup ZIP.
- Detect legacy v5 `.edb` files and report their footprint and missing companion files; native legacy records remain undecoded.
- Distinguish desktop libraries from USB/device exports; device detection does not imply conversion.
- Load matching XML and Backup Library ZIP inputs for duplicate review and copy preparation.
- Check native Hot Cue Bank links before exporting a duplicate merge. Workbench identifies the merge to unstage if a bank uses a retiring track or an affected cue. [Native export checks](docs/EXPORT-VERIFICATION.md#hot-cue-banks-and-duplicate-merges)
- Keep tracks that Sampler slots use. In Duplicate review such a track is the suggested keeper and cannot be merged away, Sampler drum captures are never offered as duplicates, and Collection cleanup lists **Sampler slot** as a protection. [Sampler slots and duplicate merges](docs/EXPORT-VERIFICATION.md#sampler-slots-and-duplicate-merges)
- See on **Prepare export** how many staged merges go into keepers with cues that exist only in the collection XML, which a native ZIP cannot include, and unstage those merges in one step. [XML-only cues](docs/EXPORT-VERIFICATION.md#xml-only-cues-and-duplicate-merges)

**Library exploration and preparation**

- Inspect backup ZIP coverage and optional bounded SHA-256/CRC verification in Library lab; missing components and captured analysis references stay explicit.
- Run read-only export-readiness checks with a versioned CDJ-2000NXS2 format profile, FAT32 size limits and destination naming advisories; firmware and physical playback remain unverified.
- Review saved BPM versus captured XML/grid tempo, half/double-tempo candidates and saved keys in musical wheel order without changing audio or beatgrids. See [Migration readiness](docs/LIBRARY-LAB.md#migration-readiness).
- Keep immutable metadata snapshots in a separate local SQLite store. Saved editions record a timezone-aware creation time, displayed with local date, time of day and zone in snapshot selectors; older date-only evidence stays date-only.
- Compare snapshots using recorded identity evidence and inspect changes in tags and collection distributions.
- Open **Library integrity check** in Library journeys to review backup, file reference, duplicate, metadata and export readiness evidence for the selected collection.
- Check a library from cron or Windows Task Scheduler with a [scheduled health check](docs/HEALTH-CHECK.md). Use the packaged executable’s `health-check` command (the bundled console Python on Windows), or `python health_check.py` from a source checkout. No browser or web server starts. The Quick integrity checklist writes a JSON report and returns an exit status the scheduler can act on. With Cloud Library Sync, the report and the Source analyzer also show the last sync and the changes not yet uploaded; the sync credential stored beside them is never read.
- Check whether a track's audio still matches its saved beat grid in **Library lab → Health & coverage**. Workbench listens to one minute of each selected track of the loaded XML + ZIP workspace and reports **Matches**, **Offset** (naming a likely MP3 start delay), **Tempo differs** (including half or double tempo), **Looks like different audio** or **Could not check** with the reason, in a saved report with counts, a filter and JSON download. It needs FFmpeg and a model you download once after accepting its licence (madmom's downbeat networks, CC BY-NC-SA 4.0, non-commercial; never bundled), and it never opens online-only cloud files. [Check audio against its beat grid](docs/AUDIO-GRID-CHECK.md)
- See how two duplicates' saved beat grids differ: within 1 ms, bar 1 on another beat, a constant offset in milliseconds and share of a beat, or half or double tempo, for constant and Dynamic grids. An MP3's start delay is named when it may explain an offset, and the inspector warns when the cues the keeper receives were set on the other grid. When Verify local file bytes proves the two files identical, the merge brings the retired copy's beat grid with its cues in the XML export, and the inspector says which grid the keeper will use and why. [Saved beat grids](docs/DUPLICATE-GROUPS.md#when-the-saved-beat-grids-differ)
- Choose opt-in rules for conflicting values in a merge: **Highest rating wins**, and **newest donor wins** for cues and beat grid between donors, by the last cue edit or else the creation date. The staged result says which rule settled each value. [Conflict rules](docs/DUPLICATE-GROUPS.md#rules-for-conflicting-values)
- For a local entry and the cloud entry uploaded from its file, the cloud entry is the suggested keeper when it was created first; a review setting turns this suggestion off. The inspector warns when an XML import of a path both copies share would reach the copy to be retired. [Cloud twins](docs/DUPLICATE-GROUPS.md#entries-owned-by-another-computer-and-cloud-twins)
- Bookmark supported Duplicate review and File references filters. Workbench keeps searches and local library details out of the link.
- Run a bounded SHA-256 comparison of locally accessible audio in a saved duplicate group. Review cue and playlist evidence alongside the saved result.
- Browse playlists, captured order, repeated entries and missing track metadata.
- Compare playlist overlap and saved order, including tracks shared across several lists.
- Explore tracks outside playlists, recurring across saved sessions, or absent from the captured history.
- Browse native saved history by session and year, retaining repeated entries and unavailable metadata.
- Inspect session progression using saved BPM, key and colour tags; no actual transition timing is inferred.
- Rank rotation and discovery candidates using disclosed play-count, history, cue and date evidence.
- Draw reproducible, genre-balanced random selections with a selection seed.
- Follow eight optional saved journeys for both Serato migration directions, consistency checks, duplicate review, enrichment, metadata refinement, sharing, and backup preparation. Serato → rekordbox is a preparation/checklist workflow; no Serato importer is implemented. Every tool remains accessible independently.
- Browse library bubbles, Colour cloud, tonality, tempo and duration distributions. Bubble labels try shorter lines when a name would overflow its circle. Full names stay available in the category list.
- Switch alphabetical, Camelot and Open Key display across Bubble, Tonality, key filters and File view; recognized equivalents share a group while original tags stay unchanged.
- Compare release-year and saved-genre histograms alongside addition dates and track length. Hide unknown values independently per chart, with excluded counts and known zero values retained.
- Optionally **Hide metadata sidecars** by known filename patterns across statistics, DJ insights, bubbles, tonality, captured duplicate/reference views, File health and Dropbox results. The shared display choice starts off, reports excluded counts and never removes files or records. Real `contents_*` audio folders stay visible.
- Inspect Dropbox and Google Drive path counters in Collection statistics, and reuse cloud-location filters in statistics, DJ insights, bubbles, tonality and captured collection review. These classify recorded or mapped references; cloud presence and local access remain separate checks.
- List **Quality upgrade candidates** in Collection statistics: low-bitrate lossy tracks that you play often, ranked by plays, rating and playlists, with adjustable limits and a CSV download. See the [guide](docs/NATIVE-COLLECTION-VIEWS.md#find-quality-upgrade-candidates).
- Use one compact Bubble filter panel for all criteria, with active summaries and automatic collapse after successful Apply.
- Use one compact toolbar for the orange Collection context and pink Collection snapshot controls, temporary-copy notice, library input choices, language, saved sessions and theme. Collection controls start collapsed; the toolbar wraps on smaller screens.
- Bubble labels prioritize category names at a consistent 12-pixel size, wrapping up to four lines. Counts remain in the category table and accessible labels; circle areas still represent the chosen metric.
- Bubble counters precede the filters and breadcrumb navigation. Click or use
  Enter/Space on the scrolling category legend to drill down; desktop legends
  show 15 rows with a visible scrollbar, including zero-area categories.
- Focus a loaded Bubble breadcrumb after drill-down; repeated or superseded navigation preserves the current keyboard focus.
- Choose **Use local library** to open source selection without XML/ZIP exports, or **Use XML/ZIP backup** to open the paired-input import dialog.
- Compact Rekordbox and Serato cards on Files & workflow open local source analysis and the existing experimental Serato export workflow. Serato library import is not implemented.
- Audit preparation coverage, saved analysis references and STEMS-related evidence.
- Inspect ANLZ framing, grids and repeated cue groups, player-settings CRCs and classic catalog headers in **Library lab → Formats & STEMS**, with bounded reads and optional SHA-256 fingerprints.
- Check a Recordbox STEMS folder or backup ZIP for saved speed and quality separations. Filter by model and compare cache filenames with source size, time and MP3 timeline evidence from explicitly selected audio folders. [Checking a STEMS backup](docs/STEMS-WORKFLOWS.md#checking-a-recordbox-stems-backup)
- In an imported XML and desktop backup ZIP pair, preview moving one track’s entire beat grid 1 ms earlier or later. Both known sub-millisecond table revisions are handled as rekordbox does, and a bar start stored in the table by another tool is kept. Download the reviewed analysis files as a separate ZIP. See [Beat-grid nudge](docs/FORMATS-AND-STEMS.md#preview-a-beat-grid-nudge). A nudge requires representable timestamps before and after the edit. Workbench checks the media path before using a companion file’s timing fractions.
- Compare captured active-loop states, BPM/key/play-count changes, playlist moves and folder/smart/manual conversions. Inspect extended grid fractions and recognized desktop `.3EX` embeddings, including whether an embedding carries a track ID. See the [Recordbox integrity review](docs/RECORDBOX-INTEGRITY-REVIEW.md).
- Inspect signed PQTZ timing shifts, terminated extended cue comments and recorded PSSI phrases. In **Formats & STEMS → Phrase entries**, see the start beat, mood-specific type and raw fields for up to 64 entries per ANLZ file. Unknown versions remain available as presence evidence.
- Check **STEMS workflows** for NI-style `.stem.m4a`/`.stem.mp4` containers, RB Stems Plus chunk/manifest completeness, source staleness, declared engine/model profiles and provider-specific source eligibility. Inspect retention expiry and unavailable cache locations separately; see the [STEMS workflow guide](docs/STEMS-WORKFLOWS.md).
- Review captured native artist roles, raw analysis flags, cue anomalies and smart-playlist definitions in **Native source insights**. Unsupported rules and unresolved IDs remain visible; no playlist rule is executed.
- Combine finding section, severity, validation, asset family/provider, cache state, source eligibility/provider and text filters across saved evidence reports and complete filtered JSON downloads. See [format and STEMS inspection](docs/FORMATS-AND-STEMS.md).
- Inspect comments, personal stars, colour assignments and other captured metadata in a single-track view.
- Edit personal stars directly in live track rows, including duplicate comparisons, insight tables, playlist contents and the Lab editor. Click a star, clear to Unrated or reset a staged change; unknown captured ratings stay distinct. Aggregate charts continue to describe captured evidence.
- Stage metadata edits in a private sidecar; quick comments, stars and colours remain separate from the original files.
- Play available recorded audio files in the computer's default media player from live track views. Music recorded on a Windows drive or share (`//NAS/Music`) plays from a local or mounted folder mapped under **Audio folders**; Workbench never opens the share itself.
- Audition a local track in the player bar at the bottom of the window. Its waveform shows hot cues with their letters, memory cues and loops; click a cue or press **[** and **]** to jump between cues. Cues close together are drawn apart, so each one can be clicked. Uncompressed AIFF plays in Chrome, Edge and Firefox too, sent to the browser as WAV with a waveform (8- to 32-bit, floating point and six-channel files are checked in every browser). With [FFmpeg](docs/TRACK-PLAYBACK.md#decoding-with-ffmpeg) installed on the computer (not bundled), Apple Lossless, WMA and compressed AIFF-C play in every browser too, decoded locally and streamed as WAV, a file the browser cannot play or fails to decode is played through FFmpeg, also when the browser reports nothing within 10 seconds, and every file FFmpeg reads shows a waveform. MP3 tracks of any size or length show a waveform with or without FFmpeg, sampled in the page from at most 2.8 MiB of the file at the right times, including variable-bitrate files; the page measures them itself because it is quicker than FFmpeg, and asks FFmpeg only when its own reading fails. Without FFmpeg, a large FLAC or M4A file shows no waveform, and the bar says so. Apple Lossless (Safari only), WMA and AIFF-C encodings that are not converted are then named at once when the browser cannot play them; open those in the default media player. Without FFmpeg, tracks whose file type the browser cannot play, such as WMA, are [marked before you press Play](docs/TRACK-PLAYBACK.md#formats-in-the-player) with an open-elsewhere icon on their play button. See [Listen while reviewing](docs/TRACK-PLAYBACK.md) and [Cue points on the waveform](docs/TRACK-PLAYBACK.md#cue-points-on-the-waveform).
- Save bounded evidence reports for later inspection. Each list in a report keeps up to 50,000 findings, or up to 500,000 if you choose; checks of folders also keep findings for every file and folder they inspect. Delete a report you no longer need.
- Enrich the current loaded XML/ZIP library or a connected Rekordbox source, preparing local metadata within the workflow. New MusicBrainz batches default to playable audio, with an explicit override for unavailable files. Category lists show loading and retry feedback; queued and recent batches remain visible with a sticky progress notice.

**Library health, redundancy and storage**

The objective is long-term library maintainability: distinguish redundant records, unavailable tracks, metadata inconsistencies, excess physical copies, and migration readiness. Duplicate detection is only one diagnostic; unavailable audio is not a deletion recommendation.

- Cache local file-access evidence in the private SQLite sidecar and display **Accessible**, **Missing**, **Inaccessible**, or **Unverified** in native duplicate comparisons. Accessible requires a nonempty readable file; decoding and playback remain unverified. Playback checks its path live, and the existing `playable` API key remains compatible.
- Reuse bounded case/Unicode directory lookups for mounted Windows libraries, invalidating indexes when entries change and holding replaced volumes or ambiguous names.
- Explore **File health** across a saved snapshot with an explicit, cancellable scan, counts and global SQLite search, status filtering and sorting. Unchecked records remain distinct from inconclusive Unverified scans.
- From File health, **Find missing files** checks up to 50 unresolved tracks on the current page against their recorded paths and the saved **Audio folders** mappings. The read-only preview shows the recorded, expected and observed path with size evidence and check time, keeps an online-only placeholder apart from a missing file, and offers Advanced relocate when the snapshot belongs to the loaded XML/ZIP workspace. [Recovery guide](docs/RECOVERY.md)
- Open **Collection cleanup** to inspect references by drive or volume. Use a preset or combine evidence, protection and recorded size filters. On the original Windows or macOS computer, review up to 25 eligible local omissions and create a separate Workbench snapshot. Linux supports the full report. [Collection cleanup guide](docs/COLLECTION-CLEANUP.md)
- Filter that full scan by colored Dropbox/Google Drive path evidence. OS-reported placeholders and absent cloud paths remain separate from proven local deletion; scans do not open audio. Opening cloud-managed tracks requires a fresh single-track confirmation. See [cloud file health and metadata API findings](docs/CLOUD-FILE-HEALTH.md).
- Connect Dropbox and Google Drive through browser OAuth/PKCE and explicitly check remote file existence without downloading audio. Reachable cloud paths remain separate from local access and audio identity. Compare Dropbox byte counts with captured library sizes when available. Keep both providers attached, with separate account, source and folder evidence. Download only one selected absent file to its verified destination after fresh confirmation, then refresh that track's local evidence and Play controls automatically; see [Dropbox setup](docs/DROPBOX-CONNECTOR.md), [Google Drive setup](docs/GOOGLE-DRIVE-CONNECTOR.md) and [connection guidance](docs/CLOUD-CONNECTIONS.md).
- Play a reachable Dropbox track after a single **Download and play** confirmation: wait for its verified local file, then open the default audio player. Ordinary download actions do not launch playback; cancellation starts neither operation.
- Click result table headings to sort the currently displayed rows. Tables with local playback controls also show a sortable file-status column; server-paged tables do not silently reorder their entire library.
- Review connected duplicate groups with keeper selection, donor exclusions and cue/rating conflict evidence.
- Keep duplicate candidates and comparisons in separate scrolling panes, with visible review actions and a keyboard-accessible drawer on narrower screens, for captured databases and XML/ZIP workspaces.
- Review captured-library duplicates in a wider, denser candidate list with compact comparison cards and Save review above the records; retain full paths, ratings and cue counts.
- Compare automatic/manual cue labels, saved waveforms, grids, usage and path evidence.
- Find copies of a recording that were analysed separately: an XML+ZIP workspace also pairs same-titled tracks whose saved waveforms agree within a measured tolerance, with matching length and tempo, and shows **Saved waveforms agree within the tolerance**. [How the tolerance was measured](docs/REKORDBOX-LIBRARY-INTERNALS.md#duplicates-grouping-proof-and-holds)
- Stage compatible merges, retain unresolved conflicts and undo batch decisions.
- Work through Duplicate review of an XML+ZIP workspace from the keyboard: **J**/**K** for the next and previous candidate across pages, **M** stage, **S** skip, **U** undo and **G** stage a recording group, with a position counter such as “Candidate 120 of 3,340”. Decisions act only on the comparison on screen. See the [interface guide](docs/INTERFACE.md#keyboard-shortcuts-in-duplicate-review).
- Filter candidates by tags, duration, cue category, BPM, bitrate, playlist and media availability.
- Scan selected music folders for relocation candidates and stage reference corrections.
- Use opt-in [Advanced relocate](docs/RECOVERY.md) to find renamed audio through tags and duration, review unique candidates, filter unresolved entries, and download a recovery report with backup guidance. Files already reachable through saved Audio folders mappings count as available, and another track's claim on such a file goes to review. Incomplete and conflicting evidence stays in review.
- Perform optional SHA-256 verification when explicitly requested.
- Audit local and cloud-synced folders for logical size, local allocation, placeholders and possible extra copies.
- Distinguish several records referring to one file from several physical copies; account for overlapping roots and hard links.
- Retain local decisions, saved views, reports and completed exports across restarts.

**External metadata and interoperability**

- Preview MusicBrainz samples of up to 150, 300 or 1,000 tracks, balanced across selected genres.
- Open MusicBrainz from the dedicated **Enrich** sidebar section, with source selection, saved batches, progress and results on one page.
- Run opted-in lookups in the background with pacing, cached results, cancellation, resume and an in-app completion notice.
- See shared loading feedback after 200 ms, a “Waiting…” message after one second without a response or progress change, and elapsed time during longer operations. These notices do not cancel work; existing cancellation controls remain available.
- Read compact, contextual guidance in the global toolbar; expand Details to view full history, statistics and lab explanations and documentation links.
- Review recording matches, separate community ratings and vote counts, genres, tags and release-year suggestions.
- Retain original titles/artists, every search cleanup and attempted query, and candidate disagreements including version differences in both directions. Search cleanup never replaces captured tags automatically.
- Open **Enrich → OneTagger enrichment** to choose a snapshot, map audio folders and run the local CLI on temporary audio copies. Review captured tag changes, download enriched copies or stage the approved fields. The Workflow map links directly to the page.
- Use the [OneTagger bridge](docs/AUDIO-MATCHING-AND-ONETAGGER.md) to hand off up to 500 local files through a selection manifest or M3U. The JSON manifest switches to a compact form when needed to fit OneTagger’s 2 MiB limit. Import version-1 or version-2 results JSON with retained run/provider evidence, or rescan current tags. Independently verify reported tags, review partial writes, cancelled runs, provider deferrals and suggested retry delays, download review evidence and stage only approved title, artist, album, genre or year fields, plus label/composer from version 2. Stale approvals are blocked; original references, personal stars, cues, grids, keys and playlists are preserved. A required CI round trip exercises the production producer and importer with an offline provider.
- Preserve unknown ratings and personal stars; identity approval is required before staging supported suggestions.
- Retrieve public ListenBrainz weekly, monthly or yearly listening charts and match them locally to the selected snapshot.
- Review ambiguous versions and duplicate matches before exporting a chart-ordered M3U8 playlist.
- Preview Serato export coverage, omitted records and playlist entries before downloading. Each generated database and crate is read back and checked for metadata, order and valid references. A Windows target omits unusable filenames and their playlist entries, even when preparing the draft on macOS or Linux.
- Review the classic and OneLibrary catalogs separately with the [optional ProLink USB checker](docs/USB-EXPORT-INTEGRITY.md). Workbench shows OneLibrary counts when the helper inspected the catalog and distinguishes detection from a failed read.
- Generate a detached Serato `database V2` and static crate ZIP as an interoperability draft. Real Serato import remains unverified; cues, grids, ratings, history and audio tags are not transferred.

**Outputs and interface**

- Prepare XML and native backup ZIP copies from one frozen decision set, with [independent read-back verification](docs/EXPORT-VERIFICATION.md) of metadata, references, cues and playlist order before publication. A mismatch blocks the complete export set and is reported as an error. Both track-ID and location-keyed playlists preserve repeated entries through merges and relocations. A missing or ambiguous location blocks export.
- Keep native backup preparation limited to supported v7 inputs and an explicit backup acknowledgement.
- Export standalone HTML explorers and offline minisites, including filtered CSV downloads.
- Choose public aggregates, a selected track list or a private explorer; file paths are optional and audio is excluded.
- Use shared collection context and guided health-check, migration, duplicate-review and sharing workflows.
- Use compact summary cards, colour-coded navigation and light/dark themes.
- Switch between 13 interface languages without translating source metadata.
- Run Python source or packaged applications on Windows, macOS and Linux. On a Mac, [check the app's signature](docs/MACOS-FIRST-LAUNCH.md) against the release report for your processor.
- Linux source startup repairs missing pip in a valid Python 3.13+ virtual environment and explains missing Debian venv support.
- **Stop and clean up**, a confirmed Ctrl+C and an operating-system termination request remove temporary copies first, so they finish on a full disk. A desktop start that fails shows a dialog on Windows and macOS, and on Linux desktops with `zenity` or `notify-send`, with the reason, the data folder and, for a full or read-only disk, its free space.
- On a full data disk, saved work stays readable, a notice shows the free space, and failed actions name the full or read-only data folder.

This inventory describes implemented behavior, not a compatibility certification. See [compatibility](docs/COMPATIBILITY.md), [MusicBrainz](docs/COMMUNITY-RATINGS.md), [chart playlists](docs/CHART-PLAYLISTS.md) and [Serato draft limits](docs/SERATO-BRIDGE.md). Feature changes must update this inventory and their detailed guide in the same PR.

Library intelligence accepts a saved `master.db` capture directly, including playlist explorers, saved-history progression, collection views and retained reports. A separate Library lab snapshot remains useful for preserving a named comparison point. Duplicate impact requires the loaded workspace and staged merges.

## Start with a goal

Choose **Check library health**, **Migrate a library**, **Review duplicates** or **Share & offline summary** on the **Files & workflow** page. Migration progress is saved locally. A shared collection context keeps the selected snapshot and evidence scope visible.

**Share & offline summary** turns your collection into a standalone HTML page or an offline minisite ZIP. Start with XML alone, preview the included fields, then choose a public aggregate summary, selected track list or private explorer. Recipients can browse it with the app closed; no music is included. [Sharing guide](docs/OFFLINE-EXPLORER.md).

Prominent tool cards open **Snapshot comparison**, **Metadata editor** and **MusicBrainz**. **Library intelligence** adds playlist overlap, saved session progression, collection evolution and duplicate-impact summaries. [Guided workflows](docs/JOURNEYS.md) · [Insights](docs/LIBRARY-INTELLIGENCE.md) · [Validation still needed](docs/VALIDATION-MATRIX.md).

## Start

Choose your platform in the [latest release’s Downloads table](https://github.com/fantuz/rekordbox-migration-helper/releases/latest#downloads). Under **Assets**, look for `SHA256SUMS` to verify your download. Linux is the primary development platform. CI builds and tests portable packages for Windows, macOS and Linux x86-64. See [all releases](https://github.com/fantuz/rekordbox-migration-helper/releases) and [the changelog](CHANGELOG.md).

On macOS, the [Homebrew tap](docs/RELEASING.md#macos-bundle-and-homebrew) installs the architecture-specific app from a checksum-pinned release. The tap version and the latest direct download can differ between tap updates. Check the release notes for your version. The 1.12.0 Mac downloads use ad-hoc signatures. Developer ID releases include an Apple notarization ticket in each app.

Linux x86-64 users can extract the complete portable TAR.GZ, open the extracted **Library Workbench** folder and double-click **Library Workbench**. Python and dependencies are bundled. Keep the `_internal` folder beside the executable. The package targets desktop Linux with glibc 2.28+ and a browser; CI checks it on Ubuntu 22.04. ARM and Alpine/musl users can use the source version. Older releases may offer Linux source only; current development binaries are under **Actions → Check and package → Artifacts**.

For the Linux source version, use Python 3.13 or newer and run `./start.sh`. The first launch installs requirements into a local virtual environment. The application opens your browser and binds only to loopback. Use **Stop and clean up** in its footer when finished.

The desktop application listens on `http://127.0.0.1:8765`. When another program uses that port, it tries ports 8766 to 8774 in order, then any free port, and prints the port it chose. It remembers that port in the data folder (`desktop-port.json`) and uses it again at the next launch, so the language, display options and layout your browser keeps for that address stay as you left them. Start with `--port` to choose another port, or `--port 0` to let the system choose one each time.

On Debian/Ubuntu, install the venv package matching that Python interpreter. For Debian 13 with Python 3.13:

```bash
sudo apt install python3.13-venv
```

The launcher can repair missing pip inside its existing `.venv` using `ensurepip`, without deleting that environment or installing system packages. For an older checkout reporting **No module named pip**, run `./.venv/bin/python -m ensurepip --upgrade`, then `./start.sh`. Debian 12's default Python 3.11 is too old for Workbench; use a supported Python or the Linux portable package with Python included.

On Windows x64, choose **Windows x64 installer** from the release downloads when available, then open **Library Workbench** from Start. Setup works for your Windows account and keeps saved work across upgrades and uninstall. To run without installing, extract the complete portable ZIP and double-click **Library Workbench.exe**. Both options include Python and dependencies. See the [Windows setup guide](docs/WINDOWS-SETUP.md).

**Windows first launch:** [Verify Setup or the portable ZIP against `SHA256SUMS`](docs/WINDOWS-SETUP.md#verify-before-running) before opening it. Setup and the portable launcher are currently unsigned. If Microsoft Defender SmartScreen shows **Windows protected your PC**, and you downloaded this copy from this project’s [GitHub Releases](https://github.com/fantuz/rekordbox-migration-helper/releases), click **More info**, check that the file is the versioned Workbench setup or **Library Workbench.exe**, then choose whether to continue. **Unknown publisher** is expected for the unsigned build. If your organization prevents this option, follow its software approval process. You do not need to disable SmartScreen.

Mac users choose the Apple Silicon (`arm64`) or Intel (`x86_64`) archive. The [macOS first-launch guide](docs/MACOS-FIRST-LAUNCH.md) explains how to verify your download, open **Library Workbench.app** and diagnose macOS alerts. Source checkout remains available for developers.

### First steps

Workbench opens on the **Workflow map**. Until you load a library, the **Collection context** and **Collection snapshot** pills at the top read **Choose a collection** and **Choose a snapshot**.

![Workflow map on first run: the Collection context and Collection snapshot pills read Choose a collection and Choose a snapshot, above the Source analyzer and Import XML + ZIP buttons and five columns from Inputs to Outputs](docs/screenshots/first-run-workflow-map.png)

Choose **Source analyzer** to read a rekordbox data folder, or **Import XML + ZIP** to load a backup pair. To start from a collection XML alone, choose **Collection XML** in the Inputs column. On **Share & offline summary**, select the file and choose **Read XML metadata**. When **Prepare library** opens, choose **Save a snapshot for insight tools**.

![Workflow map after loading an invented 401-track XML, with the Collection context panel open: file name, rekordbox 6.8.5 XML metadata, 401 tracks, capture and snapshot dates, and 0 staged metadata fields](docs/screenshots/start-view-loaded.png)

Click **Collection context** to see which library the tools use. It names the source and shows the track count, the capture and snapshot dates and the number of staged metadata fields. The screenshots use invented data.

## Prepare your ZIP and XML

**Create both files in rekordbox, one after the other, without changing the collection between them.**

1. **ZIP:** open **File → Library → Backup Library**. Choose **No** when asked to include music for a smaller analysis backup; **Yes** is also accepted. Keep the audio backed up separately.
2. **XML:** open **File → Export Collection in xml format** and save the XML beside the ZIP.
3. In Workbench, choose **Import XML + ZIP** and select both files. Keep untouched originals outside the workspace.

To test a generated native backup, use **File → Library → Restore Library** in a separate rekordbox library and select **edited-library.zip** without extracting it. Restoring can replace the current collection. The XML is an alternative import route, not a second step after restoring the ZIP. See the [in-app and step-by-step input and restore guide](docs/INPUTS-AND-RESTORE.md) for the complete procedure.

## Two workflows

1. **Source analyzer** reads a source data folder through a private database/journal snapshot. It reports integrity, schema compatibility, track/cue/playlist counters, tracks per owning device (Cloud Library Sync shares entries between computers, and entries owned by another computer keep that computer's paths), reference issues and top-level file footprint. Recursive subfolder inventory is optional and can be cancelled while it runs. Skipped or unscanned analysis assets remain unknown. It does not modify the source. Close rekordbox and pause Cloud Library Sync during capture. No XML or ZIP input is required for this mode.
2. **Import XML + ZIP** loads a consecutive Backup Library ZIP and collection XML export. Choose files to copy them into a workspace, or use existing files by full path without another large copy. Compare duplicate groups, cues, ratings and file references, then generate XML and native ZIP together from one frozen decision snapshot.

**Library lab** includes snapshot comparison, metadata consistency, analysis asset audits, genre/BPM preparation coverage and a locked metadata editor backed by a separate local SQLite store. An opt-in MusicBrainz pilot previews up to 150, 300 or 1,000 tracks across selected genres, with background lookup pacing, saved batches and separate community-rating/tag evidence. Sources stay unchanged. See the [Library lab guide](docs/LIBRARY-LAB.md) for scope, privacy, export behavior and limits, and the [changelog](CHANGELOG.md) for additions since 0.4.0.

Source analyzer also reads standalone collection XML for v5 statistics (track counts, artist, title, BPM, duration and other available tags). Native v5 `.edb` records remain undecoded. Analysis copies are removed on acknowledged shutdown; reports, decisions and completed exports are retained. See [temporary-file cleanup and resuming](docs/TEMPORARY-FILES.md).

The **Files & workflow** page explains each step and shows the input and output paths. Completed exports remain downloadable after restarting. Separate single-format exports are also available. Both writers must validate a paired export before its files become available. XML keeps its input collection scope, which can be narrower than the native backup when cloud/device cohorts differ.

Cloud Library Sync supports **Dropbox and Google Drive**. The cloud music folder, the selected-file download destination and the master database folder can differ. Suggested Windows/Mac locations and saved database settings help locate a source, and manual path entry is always available on all platforms. [Cloud connections](docs/CLOUD-CONNECTIONS.md) retains autodetection and checks the authorized account, selected collection and full relative paths before an explicit attachment. Both optional provider connectors support metadata checks and individually confirmed downloads; attachment alone starts no content transfer. Existing online-only placeholders retain the individual Play confirmation flow. Live provider and desktop reconciliation validation remains separate from synthetic automated checks.

## Browser requirements

Use Chrome or Edge 105 or newer, Firefox 110 or newer, or Safari 16.0 or newer. For the tested workflows and playback limitations, see [Browser guidance](docs/COMPATIBILITY.md#browser-guidance).

## Check a USB export

**Exports → USB export integrity** runs the same optional, standalone
prolink checker as Recordbox. It checks a classic Device Library read-only.
When the helper supports OneLibrary inspection, Workbench also shows the
result and separate track and playlist counts. With analysis checks on, it counts
sub-millisecond beat tables that match, were cleared or disagree with their
grids. See [setup and report details](docs/USB-EXPORT-INTEGRITY.md).

## Compatibility status

| Library | Current handling | Evidence and limits |
| --- | --- | --- |
| v5 and earlier `.edb` | Format detection and file footprint | Legacy records are not decoded or converted |
| v6 `master.db` | Schema-based read-only checks | Same modern SQLCipher family; genuine v6 sample validation pending |
| v7 `master.db` | Read-only checks and experimental copy preparation | Reader/writers checked with v7.2.19 data on Linux; user reports a successful Windows 11 restore, with version recalled approximately as 7.2.19 |
| Classic USB `export.pdb` | Inspect the catalog header; optionally check tracks, playlists and analysis with the local prolink helper | Read-only; no player, LINK or playback validation |
| USB OneLibrary `exportLibrary.db` | Detect the catalog and show read-only inspection results when available | No conversion, cross-catalog equivalence or playback certification |

The major desktop conversion was v5 → v6. AlphaTheta documents that v6 → v7 needs no library conversion. This tool does not implement version downgrading. A format match or successful CI run does not establish that rekordbox will restore a generated backup correctly. See [compatibility and validation](docs/COMPATIBILITY.md).

## Review features

- Manual or mixed cues take keeper priority over automatic-only cues. Newest-added, last-played or play-count policies break ties. Cue origin is inferred from editable labels.
- Connected recording groups show every member with one keeper, donor include/exclude controls and a read-only combined plan. Compatible copies stage together; cue/rating conflicts and indirect-only matches stay held. Batch undo restores earlier choices.
- Evidence filters include recorded paths, saved preview waveforms, cue/grid agreement, ratings, usage, XML membership and optional local file hashes.
- Filters cover track length, cue category, album, artist, genre, label, format, BPM, bitrate, playlist and media availability. Saved views and resumable workspaces retain work locally.
- Collection context, tool snapshots, library input choices and global controls share a compact toolbar above the page title. Bubble filters share one responsive panel that closes after a successful Apply.
- Key notation can switch between alphabetical, Camelot and Open Key display, grouping recognized equivalents while retaining original tags.
- Collection statistics adds release-year and saved-genre histograms; a shared Hide unknown choice excludes missing values independently per chart.
- File health offers colored Dropbox/Google Drive path filters and local placeholder evidence. Cloud-managed playback asks before opening each single track; scans do not open audio or request downloads. See [cloud metadata API findings and limits](docs/CLOUD-FILE-HEALTH.md).
- Media inventory scans only selected roots. SHA-256 reads audio only on explicit request, and unavailable cloud placeholders are held.

## Cloud/local storage audit

**Cloud & storage** compares explicitly selected local, Dropbox and Google Drive music folders. It reads file metadata first and shows visible logical bytes, OS-reported local disk allocation, detected placeholders and possible extra copies. These are scoped folder measurements, not provider account usage.

Copy/Move/Unknown is a user-supplied history hint. An optional source-analyzer report links original/current database paths to physical locations, including renamed cloud files. Multiple database records pointing at one file are distinguished from multiple physical files. Exact filename and size are candidate evidence; explicit SHA-256 verification confirms content. Hard-link aliases and overlapping roots do not count as extra physical copies. Changed files and detected Windows/Mac cloud placeholders are held before hashing. No file removal is performed. Real-world cloud-enabled fixture validation remains pending; synthetic tests exercise both single-track/multiple-file and multiple-record/single-file cases.

## Quick export: an offline metadata explorer

Choose **Quick export**, select the loaded XML/ZIP workspace or a saved source snapshot, and generate a standalone HTML file plus a minisite ZIP. Double-click the HTML file, or extract the complete ZIP and open `index.html`. The application can be closed; neither output needs a server, internet connection or installed dependencies.

Browse genre, year, artist, album, BPM range, personal rating, duration, format and playlist pages. Search and combine numeric filters, drill into category tables, sort and paginate, inspect individual metadata, switch themes and save filtered tables as CSV. Unknown tags remain visible. Playlists can overlap, so playlist totals are not additive.

The export freezes captured source metadata. Staged merges and reference edits are not applied. It contains no audio, artwork, waveforms, cue timestamps, native database or cloud credentials. File paths are excluded unless explicitly selected. This read-only export does not require backup acknowledgement and is not a native backup. Older analyzer reports need a fresh capture to gain a metadata snapshot.

The optional MusicBrainz proof of concept sends selected metadata queries only after the user starts a confirmed pilot. Community evidence stays in the local working database. See [the ratings feasibility study](docs/COMMUNITY-RATINGS.md) and [the library-analysis roadmap](docs/LIBRARY-ROADMAP.md).

## Workspace locations

- Linux portable: `$XDG_DATA_HOME/LibraryWorkbench`, or `~/.local/share/LibraryWorkbench`.
- Linux source: `.data/` beside the application (existing source workspaces stay there).
- Windows: `%LOCALAPPDATA%/LibraryWorkbench`.
- macOS: `~/Library/Application Support/LibraryWorkbench`.

Set `LIBRARY_WORKBENCH_DATA_DIR` to use a different local workspace. On Linux and macOS, Workbench removes group and other access from that folder at start-up, so choose a folder used for nothing else. The data folder can be moved or copied as a whole while Workbench is stopped, for example to restore a backup on another disk or to switch from the source `.data` folder to the portable location. Saved workspaces stay available and resumable with their decisions, staged references and media search results; audio folder mappings inside the data folder follow it when it is moved. A copy keeps them pointing at the folders in the original location while those still exist. The data folder records the format of its working state. A release refuses at start-up a folder that a newer release has written in a format it cannot read, and says which release wrote it, instead of reading part of it. The optional `inputs/` folder accepts any ZIP/XML filenames. Import sessions, private analyzer snapshots and exports are separated. Export folders contain `edited-collection.xml`, `edited-library.zip`, `report.json` and an export manifest as applicable. Input files, databases, music, decisions and generated archives are excluded from source control and release source allowlists.

A private precomputed example can be configured in `.data/example.json` or through `LIBRARY_WORKBENCH_EXAMPLE`. No personal library, example database or music is distributed. README screenshots use only 12 invented test records; GitHub generates and discards them while testing. A 0.1-second silent WAV used by the playback test is never packaged. Source archives include the test generators, not their generated libraries. Release verification rejects audio files and recognized rekordbox/Serato library databases.

## Development and packaging

Run `python -m unittest discover -v` after installing `requirements.txt`. The suite covers keeper/cue rules, raw ZIP64 copying, media matching, read-only encrypted/WAL snapshots, source mutation checks, paired-export isolation, backup acknowledgement and platform discovery. CI also checks desktop HTTP startup, Unicode paths and source preservation using synthetic fixtures. No personal library data is uploaded to CI. A pinned English spell-check checks display messages, the README and Markdown documentation; it does not rewrite track metadata or translations.

Windows assembly: `python packaging/build_windows.py` on Linux with MinGW. The archive contains official embedded CPython and matching Windows wheels, checked against publisher/package digests. A Windows CI job launches the actual packaged executable, runs the analyzer and records validation in the artifact.

Mac assembly: install `requirements-build.txt`, then run `python packaging/build_macos.py` on a native Mac. Separate Intel and Apple Silicon jobs package and smoke-test the self-contained app. Linux source archive: `python packaging/build_source.py`. The self-contained Linux build runs `packaging/build_linux.py` inside the pinned manylinux glibc 2.28 image, then tests the bundled ELF on Ubuntu 22.04 with external Python unavailable. See [Linux portable packaging](docs/LINUX-PORTABLE.md).

See [the Windows restore procedure](docs/RESTORE-TEST.md) before testing transformed backups. The project uses the existing [MIT license](LICENSE); bundled dependency licenses remain separate.

## Purpose, independence and trademarks

Library Workbench is a personal, non-commercial project made with non-professional use in mind. It was developed for its author's own need to reorganise, tag, improve and clean up a DJ library, together with the sibling project [fantuz/recordbox](https://github.com/fantuz/recordbox). The two projects explore how a rekordbox library can be preserved and improved through consolidation, exports, imports, sharing and easy review, and the whole process is meant to be documented.

The projects are not affiliated with, authorised or endorsed by AlphaTheta Corporation or Pioneer Corporation. rekordbox is a trademark or registered trademark of AlphaTheta Corporation; Pioneer DJ is a trademark of Pioneer Corporation, used by AlphaTheta Corporation under license. Other names belong to their respective owners and only identify compatible formats and workflows. The projects do not intend to infringe any trademark or copyright, nor to clone or replace licensed software: they are open-source glue against failed exports, lost libraries and unreadable playlists, made without any commercial purpose.

The full statement is in [THIRD-PARTY-NOTICES.txt](THIRD-PARTY-NOTICES.txt). It is informational only and is not a license term: it does not add to, restrict or change the [MIT license](LICENSE) or any third-party license, and the licenses alone govern use and distribution.

## Releases and security

Every pull request and push to `main` automatically tests and builds Windows x64, Mac Intel, Mac Apple Silicon, Linux x86-64 portable and Linux source archives, plus Windows x64 Setup. Download development packages from the run's **Artifacts** section; the final check summary lists the correct artifact for each platform. Development artifacts are retained for 14 days.

For a release, use **Actions → Create release → Run workflow** on `main`, enter a version and choose draft or publication. The workflow builds and validates all five archives, adds the matching changelog entry, direct-download table, complete commit log and installation guidance, then creates the version tag automatically. No local push/tag or personal token is needed. Pushing a `v<version>` tag for a commit already merged into `main` also builds and publishes automatically, as in entropy-service. Plain versions become the latest stable release; alpha/beta/rc versions remain previews. Release downloads remain available separately from temporary CI artifacts. See [release instructions](docs/RELEASING.md).

For signed Mac releases, [configure the protected signing environment and verify both architectures](docs/APPLE-SIGNING.md) before enabling publication with Developer ID. Ordinary PR and development builds keep their ad-hoc signatures.

[SECURITY.md](SECURITY.md) explains private reporting and local trust boundaries. Weekly dependency checks, pinned actions and Dependabot configuration complement the repository's existing default CodeQL setup. [Repository security guidance](docs/REPOSITORY-SECURITY.md) compares DNSProxy/entropy-service and provides importable branch/tag ruleset templates. Merge-policy changes remain a maintainer choice.

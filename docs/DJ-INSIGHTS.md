# DJ insights, bubble maps, tonality and track comments

## Browse and rate tracks

The track lists in **DJ insights**, **Library bubbles**, **Tonality and tempo**
**Library intelligence** and **Play history** offer independent **Keep matching tracks** or
**Filter out matching tracks** choices for local access, browser audition, cloud location and
personal stars. Counts are for the selected browse scope; a choice shows the
number of rows that match it with the other dimensions applied. In DJ insights,
these filter counts describe the collection before its perspective or random
sample is applied. Playlist repeats count as separate entries. In Bubbles and Tonality the filters apply
to the track table and its CSV, not the chart. Existing analysis filters still
describe the selected captured evidence.

Use **File health** to refresh saved local-access evidence. Accessible means the
file was readable in that scan, not that the current browser can decode it.
**Browser audition candidate** means the scan found a readable local file
outside a recognized sync folder and the browser advertises support for its
observed audio type. It does not test the file's codec or count FFmpeg-only or
external-player options. Use the Play button to try the actual file.
Cloud location comes from recorded or mapped paths and does not say whether a
remote copy exists. One track can match both locations. The Play button checks
current playback eligibility separately. Stars in these filters include staged
personal ratings; rating directly in a row changes only the Workbench sidecar.
Refresh the listing (Apply filters) after staging changes to refresh its counts.

All these views run locally over retained Library lab/history snapshots. Choose a saved snapshot or capture the loaded XML + ZIP workspace. To use a source folder or standalone XML, run Source analyzer and save its capture in Library lab. No source database is queried in place, no audio is analyzed, and no metadata is sent to an online chart service.

## Rotation and discovery

DJ insights offers most played, least played (positive counts), known zero usage, prepared with no recorded usage, highly rated but underplayed, rediscovery of past rotation, recently added, recently used, preparation opportunities, random discovery and all matching entries. Personal stars and saved plays remain separate signals; playing a track does not establish that it is a favourite.

![DJ insights for 401 invented tracks with Most played selected: perspective buttons, metadata flag chips such as Missing genre 26, the filter form, counters (314 tracks in this view, 2,829 recorded usage, 243 with personal stars), BPM and length statistics, the first two Most played rows and the Play distribution panel](screenshots/dj-insights-overview.png)

Choose a perspective button, such as **Most played**, at the top of the page. A metadata flag chip, such as **Missing genre**, narrows the collection at once. For the other criteria in the filter form, choose **Apply filters**. The counters, the BPM and length statistics and the track table describe the current view. The **Play distribution** panel compares genre families across the filtered collection.

Select an evidence basis:

- **Saved play count:** the captured native/XML counter. Its completeness and reset history are unknown. Missing stays unknown rather than becoming zero.
- **Captured history entries:** occurrences in decoded saved sessions. Repeated plays count separately; optional start/end dates restrict sessions. Undated sessions are included only without a date filter. Zero means no occurrence in that captured scope.
- **Distinct captured sessions:** how many captured sessions include the entry, counting repeats inside one session once. This is useful for finding tracks used across gigs, but does not establish each session's purpose.

History dates are session dates, not timestamps for individual plays. Entries outside the captured active collection are reported and excluded from track-based metrics. Legacy/metadata-only inputs without native history cannot use history evidence. Last-use dates later than the snapshot reference are flagged and excluded from “Recently used”; they remain inspectable elsewhere.

Filters include genre family, exact saved tag, saved tonality, track colour, known-zero/low/positive/unknown usage, preparation, title/artist/album text, BPM, duration and personal stars. “Prepared” specifically requires a saved analyzed flag and at least one cue classified as manual. Cue origin is inferred from editable labels. Underplayed thresholds and the rediscovery age are user choices; rediscovery uses a displayed snapshot reference date, not an invented play date.

**Cloud location** narrows DJ insights, bubbles and Tonality & tempo using
recorded or mapped Dropbox/Google Drive paths. It combines with the other
criteria without initiating a filesystem scan, provider request or download.
**No cloud match** and **Not classified** remain separate; neither proves that
audio is available locally. See [cloud path analysis](NATIVE-COLLECTION-VIEWS.md#cloud-path-analysis)
for overlapping provider counts and evidence limits.

Use **Missing artist**, **Missing album** or **Placeholder tag or folder** to
review metadata gaps across the saved collection. Blank saved values and known
placeholder tags count as missing. A placeholder folder can flag an entry even
when its tags contain artist and album names. The MusicBrainz and OneTagger
buttons open the selected snapshot for review.

Uniform random sampling treats each matching entry equally. Genre-balanced sampling selects entries in shuffled rounds across families, giving small families more opportunity. The seed makes a selection reproducible; “Surprise me” changes it. Duplicate recordings can still appear as different library entries.

The genre-balance panel compares shares of entries with known usage to shares of recorded usage in the filtered collection, before the selected perspective. Unknown counters do not lower a group's score. If total recorded plays are zero, the exploration gap is unavailable rather than a fabricated preference score. Top-ten concentration is another descriptive measure, not a judgement about how a set should be played.

## Bubble explorer and Colour cloud

Click a category to narrow the collection. The default path is genre family → saved genre → artist initial → artist → tracks. Choose a different next dimension, including release/addition year, BPM band, personal stars, usage, cue preparation, format, tonality or track colour. Breadcrumbs return to earlier branches.

The collection filter panel uses one aligned responsive grid for all criteria.
Apply filters collapses it only after a successful response, leaving a compact
active-filter summary. Errors or further changes while applying keep it open.
The nested More criteria section remains available in other insight pages.

Branch counters appear before the collection filters, grouping/area controls
and clickable breadcrumb path. The category legend also opens branches:
click a row or activate it with Enter/Space. Hover or focus previews its
evidence. Desktop lists show 15 complete rows before scrolling, with a
contrasting scrollbar; small windows adapt to the available space. Categories
with zero/unknown area remain reachable through the list. Counts and source
metadata are retained when navigating back to the collection.

A completed drill-down focuses its breadcrumb. Repeated activation while loading
and earlier requests superseded by a newer selection do not move keyboard focus.

![Bubble navigation and scrolling legend with invented artist groups](screenshots/bubble-navigation.png)

Library bubbles uses 12 px text. If the browser draws a name beyond the space inside a circle, Workbench tries shorter lines once. When even that layout would clip the name, the circle stays unlabelled. The full name remains in the category list and the circle's accessible name.

Circle **area**, not radius, represents track count, recorded usage from the selected evidence, or the sum of full track durations. Durations are not actual time played. Up to 60 categories are drawn per page to keep large collections responsive; exact totals, paging and the accessible category list remain available. Zero/unknown weights stay in that list even when a circle cannot be drawn. Compare circle areas within one displayed page. Individual tracks can be inspected from bubbles or tables.

Genre families use explicit word/phrase aliases in saved tags, not a new audio classifier. Matching ignores letter case and accents, so “Électro” and “Electro” join the same family; a few common spellings in other languages, such as “Техно” and “テクノ”, are aliases too. Text search ignores accents in the same way. A tag matching multiple families goes into “Mixed families” once. Unmapped tags, blank/unknown genres and generic electronic labels remain visible. The exact saved tags behind a bubble and the grouping rules can be inspected. No genre is rewritten by these views.

**Colour cloud** starts with saved track colours. Assigned, unassigned and uncaptured colours are distinct. Native `ColorID` joins `djmdColor`; its saved `Commnt` supplies the configured label. When `ColorCode` is absent, the standard eight-colour palette is inferred from `SortKey` and labeled as an inference. Unsupported/missing RGB remains neutral. XML uses an explicitly exported `Colour` RGB field; an absent field is unknown, not proof of no assigned colour. Track colours are separate from hot-cue colours.

DJs describe using colours for energy/mood, set position, vocals, favourites and technical preparation reminders. There is no universal mapping. Source labels are preserved, and an optional **local legend** can name a hue “opener”, “banger”, “finale” or anything useful to its owner. Those labels are sidecar preferences, never writes to rekordbox's colour table.

Sources: [official rekordbox XML fields](https://cdn.rekordbox.com/files/20200410160904/xml_format_list.pdf), [official v7 manual](https://cdn.rekordbox.com/files/20251202174516/rekordbox7.2.8_manual_EN.pdf), [DJs' own colour workflows](https://www.reddit.com/r/Rekordbox/comments/tar386), [Pioneer DJ community: configured colour names](https://community.pioneerdj.com/hc/en-us/community/posts/22979656433177-Track-Ratings). Community examples are individual practices, not a statistical claim about all DJs. References reviewed 13 November 2026.

## Tonality and tempo

Tonality & tempo shows saved-key coverage, a clickable 10-BPM histogram, and per-key usage/mean/median BPM tables. Overall BPM mean, median, range, known/unknown counts and mean/median full track length appear alongside the other insight views. Means weight each entry equally. Missing/zero BPM is excluded from BPM statistics; missing track lengths stay unknown.

Keys come from XML `Tonality` or native `djmdKey.ScaleName` through `KeyID`. Choose **Key notation** to display recognized keys alphabetically, in Camelot notation (8A / 8B) or in Open Key notation (1m / 1d). Recognized enharmonic and notation equivalents share one key group: Am, 8A and 1m count together. Changing display format immediately updates group labels, key filters, breadcrumbs, tonality tables, Library intelligence session rows and the read-only key in File view. Source-format counts and original-tag breakdowns retain the evidence. Missing and unrecognized values remain separate; ambiguous tags are not guessed. This is a display projection: captured tags, working edits, CSV source values and native exports remain unchanged. It does not perform audio key detection, guarantee harmonic compatibility or correct half/double-time BPM. Older Workbench snapshots need a new capture to include fields that were not previously retained.

Bold key badges keep the same hue across display notations. Relative keys share
a hue and keep distinct labels, such as 8A and 8B.

Choose **Nearby keys** in **Key matching**, then select a key and optionally
enter minimum and maximum BPM. An 8A search includes 8A, its relative key 8B,
and the adjacent minor keys 7A and 9A. The wheel wraps between 12 and 1. You can
start with a key that has no saved tracks, such as the key of the track playing
on a different deck. The same selection applies to the summary, track list and
CSV export. With either BPM bound set, the results include only tracks with a
captured BPM inside the requested range, including its endpoints.

From a track's **File view**, choose **Find nearby tracks** to start a fresh
search in that track's snapshot. Workbench uses the captured key as the anchor
and fills a range of ±4 BPM around the captured tempo. Edit either bound and
apply the filters again to narrow or widen the search. A recognized key with
no usable BPM opens a key-only search with both bounds blank.

Click a track column header to sort the full matching list, or use the sort
selector for a secondary value such as artist or track ID. Keys sort in Camelot
wheel order regardless of their display notation. Unknown values sort last.

## Track comments and responsible edits

Open an individual **File view** from insight tables, a track bubble, Duplicate review or the Library lab editor. **Comments** opens directly. Save a comment or click a labelled colour in the palette without unlocking other metadata. Colour changes preserve unsaved comment text. The file view lists saved working edits, and the final private export report recaps their application. Comments are not displayed in collection tables, CSV, insight reports or shareable HTML. Existing whitespace/newlines are preserved. The editor accepts up to 4,096 characters and rejects invalid XML/control characters. A blank working value explicitly clears the comment in generated copies; resetting removes the working override and restores the captured value. The palette offers the eight standard colours and clear, displays configured native names, and disables unavailable native mappings with an explanation.

Personal-star cells in the live insight tables are editable directly: choose
one of five stars, clear to Unrated (0), or reset a staged change. The file view
has the same quick star controls. A working-edit indicator and captured-value
tooltip keep the two values separate; unknown remains distinct from unrated.
These actions use the selected collection's private sidecar scope without
creating a new metadata snapshot or accessing audio/cloud files.

Other metadata is behind a collapsed panel and an explicit unlock warning.
Unlocking is for the same snapshot scope; title, artist, album, genre and year
use the existing guarded override workflow. Tonality and BPM are inspection
fields here. No original files or audio tags are changed.

Comments are stored in the retained local sidecar and can participate in XML `Comments` / native `Commnt` copy export from the **same loaded workspace**. Export checks the captured baseline and holds conflicting donor/keeper edits. Source-folder snapshots do not attach edits to an unrelated XML/ZIP workspace. An old snapshot without its original comment can retain a working note, but a matching fresh capture is needed before applying it safely. Rekordbox may include My Tag text in Comments; this utility does not parse, remove or rewrite that text automatically.

Insight charts describe captured values. Staged overrides remain separate; use the existing working HTML/export workflow to review their projection. Native ZIP transformation still requires an untouched-backup acknowledgement and an isolated Windows rekordbox restore test.

## Reports, downloads and packaging

Download the entire matching view as CSV, including its evidence label. Spreadsheet-formula prefixes in text cells are neutralized. Seeded-random CSV exports contain the selected sample. “Keep an insight report” retains counts, filters and the first 200 ranked/sample entries with other local Lab reports; the cap is explicit. Visible bubble maps can be saved as standalone static SVG, including a description of the current branch/metric. SVG is a picture of the displayed page, not an interactive backup.

Reports, decisions, comments, preferences and deliberate downloads survive temporary-input cleanup. Comments remain private to the file-view/working store and prepared library copies. Shareable metadata explorers add tonality and track-colour categories while excluding comments.

Bubble layout uses a bundled, integrity-checked [d3-hierarchy 3.1.2](https://github.com/d3/d3-hierarchy) build under ISC, with license/provenance in `static`. It requires no CDN, JavaScript package installation or internet at runtime. The native packaging checks exercise the insight APIs and bundled chart asset on Windows and both Mac architectures; they do not exercise a licensed rekordbox restoration.

## Starting the colour cloud

Loading XML/ZIP files prepares the review workspace. If no analysis snapshot is selected, choose **Use loaded library** directly inside the graph or expand **Collection snapshot** above the page header. This captures metadata from the existing local analysis copy, without writing to the source files, and the saved snapshot can be reused by the other insight views. Alternatively, select an existing saved snapshot. The empty graph names the loaded library and, when its capture or workspace states it, its track count, so you can see what **Use loaded library** will save before you choose it. The **Prepare library** dialog that follows says whether the snapshot for insight tools is saved and whether the audio files are scanned, and its optional audio scan names the number of tracks it would check.

Grouping choices remain visible before a source is ready. The canvas distinguishes no source, loading, empty results and a failed request. **Colour cloud** starts with track count as area so unplayed tracks still appear; other area metrics can be selected afterward. **Hide unknown** removes uncaptured categories or unknown size-metric values from the map, with an excluded-entry count. It keeps known zero values and explicitly unassigned colours. Branch counters still describe the full matching branch; missing unrelated metadata does not exclude a track. Without this display filter, unknown and unassigned colours remain counted. Each chart page renders at most 60 categories; detailed group statistics are calculated for those visible groups, while collection totals cover the full branch.

Select **Expand map** to use most of the viewport. The fixed category-detail panel stays above the circles and updates on hover or keyboard focus. A part of that panel whose text does not fit scrolls on its own; it is then in the tab order, and the arrow keys scroll it. Category paging remains alongside the map. Stable spacing separates the circles without changing their area ratios.

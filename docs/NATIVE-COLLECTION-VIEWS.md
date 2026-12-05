# Native collection views and saved investigations

Choose `master.db` in Source analysis. The reader copies it and any available
journals into a private working directory before opening the database. A successful
capture becomes the selected collection in the shared header. Opening an older
source report selects that capture too.

The following pages use retained metadata from the selected capture or snapshot:

Playlist membership is a separate capability from playlist ordering. If a native source lacks the required playlist tables, **outside-playlist counts stay unknown** and the Unfiled lens is unavailable; an actual collection with valid playlist tables but zero playlists correctly reports every track as unfiled. Older captures with insufficient schema evidence remain conservatively unknown and can be recaptured.

- **Collection statistics:** length filters, cue categories, ratings, saved play
  counts, playlists, library addition dates, release years and saved genres.
  Hide unknown excludes missing values independently in each histogram. Unknown fields remain unverified.
  Relationship counts cover the whole captured source, regardless of length filters.
  Storage figures follow the active track filters.
  **Quality upgrade candidates** list low-bitrate tracks in frequent use; see
  the section below.
- **Play history:** native history sessions and recorded entry order, including
  repeats and entries absent from the active collection. An additional Library lab
  snapshot is optional for these views. History dates are not individual play times.
- **Duplicate review:** candidate groups by recorded path, normalized artist and
  title, or recorded ISRC, with paginated comparisons and saved review classifications. Version
  labels in titles remain significant. Neither matching metadata nor paths proves
  identical audio. Native review does not merge tracks or change the source database.
- **File references:** searchable current, original and analysis paths, with quick
  filters for changed, shared and empty references, absent recorded analysis paths
  and differing path platforms. Group the filtered results by folder, volume,
  extension, cloud location or platform. Use File Health to check actual availability.

Choose a counted **Quick key filter** in File References or enter a standalone
`key:8A` or `key:Am` in Quick Search. Both select the saved A minor group. You
can then combine that key with text, evidence or provider filters. Key badges use
the selected notation, with text labels for unknown and unrecognized values.

The **Save a snapshot for insight tools** button creates a retained snapshot from
the selected source and selects it in the shared header. This is an explicit action,
not a new snapshot created on every visit. Merging and staging path changes for a
copy export continue to require the XML + ZIP workspace.

## Compare storage evidence

In **Collection statistics**, recorded sizes come from the selected library
records. The distinct-path estimate counts a shared recorded path once and
identifies inconsistent recorded sizes separately. Missing or zero recorded
sizes limit the coverage of both figures.

Run **File health → Scan local files** to populate observed sizes. The report
distinguishes files found at their declared paths, at recorded alternate paths,
and through a mapping. Compare recorded and measured totals for the same observed
records, and use the size mismatch count to decide what to inspect. Reachable
files and placeholders contribute their observed logical sizes. Previously
saved scans may need refreshing to supply the path origin and byte evidence.

Expand **Recorded size by format** to see entry counts and known sizes for the
current statistics filters. **Scan coverage** breaks down the last scan by
status, including entries still unchecked. Choose a linked status to open
that filter in File Health for the full saved source.

Cloud-referenced totals sum the known recorded sizes of tracks with provider
path hints. A record with multiple provider hints counts once in that subtotal.
Online-only placeholders have separate evidence. Streaming references can carry
a recorded size even where the audio has no local file size to measure.

## Find quality upgrade candidates

**Collection statistics** shows **Quality upgrade candidates** for the selected
capture or snapshot, below the four distribution charts. The list names the
files to buy or rip again first: tracks in a lossy format with a low recorded
bitrate that you play often. It reads saved metadata only. No audio file is
opened, and a listed track is not checked for presence on disk.

A track is listed when all three conditions hold:

- Its format is not lossless. FLAC, WAV, AIFF and ALAC records are skipped and
  counted. M4A and MP4 files can hold AAC or Apple Lossless. AAC is not stored
  above 512 kbps, so an M4A or MP4 record above that rate is counted as
  lossless and skipped, whatever the limit. At or below 512 kbps it is judged
  by its recorded bitrate. An Apple Lossless file with an unusually low bitrate
  can therefore appear once **Bitrate maximum** is raised that far.
- Its recorded bitrate is at most **Bitrate maximum**. The default is 256 kbps;
  values from 1 to 2000 are accepted.
- Its saved play count is at least **Minimum plays**. The default is 10; values
  from 0 to 1,000,000 are accepted. A minimum of 0 lists every low-bitrate
  track, including tracks with an unknown play count.

A track without a recorded bitrate, or with a recorded bitrate of zero, cannot
be judged. It is counted and never treated as low quality. An unknown play
count is not counted as use.

Candidates are ranked by plays, then rating, then the number of distinct
playlist names saved with the track. Unknown values rank after known values.
Where the capture recorded no playlist membership, a track without saved
playlist names shows Unknown playlists, not 0, and the CSV cell is empty.
Remaining ties are ordered by title, artist and track ID, so the pages stay the
same between requests. Plays and ratings are the captured values; staged star
edits are not applied. The table shows 50 tracks per page with track, format,
bitrate, plays, rating and playlists. The line above the table gives the number
of tracks considered, the lossless tracks skipped and the tracks without a
recorded bitrate.

The table has a bounded height: the rows of a page scroll inside it and the
column headings stay in view, so the section keeps its size and the paging
controls stay next to the limits. The Track column keeps a minimum width. In a
narrow window the table scrolls sideways to reach the other columns. A table
that scrolls can be focused with the Tab key and scrolled with the arrow keys.
**Update counters** requests the list again; a page that did not change keeps
its scroll position.

The list covers the whole selected collection. The length range, cloud location
and sidecar options of the counters do not change it. It needs a saved capture
or snapshot. While the loaded XML + ZIP workspace is selected, the section is
hidden; choose **Save a snapshot for insight tools** to list its candidates.

**Download tracks CSV** returns every candidate for the applied limits, not only
the visible page. Its columns are `id`, `title`, `artist`, `format`,
`bitrate_kbps`, `play_count`, `rating` and `playlists`. Recorded file paths are
not included. A saved tag that a spreadsheet would read as a formula gets a
leading apostrophe, as in the offline explorer and the DJ insights CSV.

The read route `/api/collection/quality-upgrades` also accepts an optional
`min_rating` from 1 to 5. A track with at least that many stars is then listed
whatever its play count. The page has no control for this limit.

The page requests the list after the statistics of the same collection have
arrived, because both read the whole collection. The server ranks a list once
for a collection and its limits. Every page and the CSV download are cut from
that ranking, which is kept in memory for the two most recent lists and is
ranked again after the capture or snapshot changes or the application
restarts. Pages are not written to the shared collection result cache.
**Clear result and provider caches** also discards the rankings in memory.

## Cloud path analysis

Collection statistics includes **Dropbox paths** and **Google Drive paths**
counters. The **Cloud location** selector also appears in statistics, DJ
insights, Library bubbles, Tonality & tempo and captured duplicate/reference
views. It filters recorded or mapped path evidence, using the existing provider
classification. Opening a page or changing this filter does not scan files,
query a provider or download audio.

The two provider counter boxes describe the currently filtered collection,
including the selected provider. Counts in the selector describe the scope
before that provider choice; the other active criteria still apply. A record with
different references to both providers can count in both, so the boxes are not
parts of a total that must add up. **No cloud match** means no recognized
provider path; it does not establish that the file is local. **Not classified**
retains missing or insufficient path evidence. Use File health and an explicit
provider check for local access and remote presence. These path counts do not
measure account storage, file identity or synchronization completeness.

A provider filter selects a duplicate group when any member matches; all
members remain visible for comparison. Filtered group/track counts are separate
from the retained full-source totals.

## Clean up saved investigations

Open **Saved investigations**, select individual items or entire categories, then
choose **Preview cleanup**. The preview identifies retained reports, lookup batches
or journeys that reference selected items. Select those dependents too, or keep
their source. A native snapshot is self-contained and can remain after archiving
its original analyzer capture.

**Archive selected investigations** moves the selected work out of active menus.
The page retains a **Restore cleanup** action for each operation. Archiving is
reversible and does not reclaim disk space. Original source libraries, audio,
uploaded inputs, staged metadata overrides and completed exports are preserved.
For inactive XML/ZIP workspaces, only their saved state is archived; export files
remain in place. The active workspace and running background jobs block cleanup.

Restore refuses to overwrite an investigation that already exists. Restore with a
matching application version if an archived SQLite schema differs after an upgrade.
After restore, choose the collection you want in the shared header.

## Private regression testing

Real library files can be tested locally without uploading them to GitHub or
configuring Actions secrets. Keep both fixtures and generated captures outside the
checkout. Repository tests and browser fixtures use invented records only. Do not
commit private databases, extracted metadata, download links or personal screenshots.


### Captured duplicate review presets

Choose a preset to compare relative paths across roots, conflicting saved sizes,
same-path entries with a missing artist, or rekordbox USB path evidence. Each
chip counts results in the saved collection under the current review status and
sidecar preference. Choosing a preset clears the other review filters. Path and
size evidence describe saved library records.

**Same artist and title** requires meaningful saved values in both fields.
Blank or placeholder tags leave a record out of this mode. **Review missing
artists in DJ Insights** opens the metadata list for the same collection. If
the capture has no saved snapshot, choose **Save snapshot** in DJ Insights.

### Bookmarked filters

Duplicate review and File references include their evidence mode and supported filters in the URL fragment. Open the bookmark in Workbench with the intended collection selected. Free-text searches, local paths, custom roots and collection identifiers stay in the local workspace or browser tab.

### Audio-byte verification

Open a candidate group for a saved collection and start the optional SHA-256 check. Set the maximum read size before starting. Workbench reports progress, reads locally available audio, and saves the completed comparison with the capture or snapshot. A confirmed group shows byte equality at the time of the check. Compare cues, ratings and playlist memberships before making any cleanup decision.

### File health in duplicate review

The comparison pane includes cached local file evidence: **Playable**, **Missing**, **Inaccessible** and **Unverified**, with a summary and optional filter. Use **Refresh file evidence** when a removable drive has been connected or a path has been repaired. A status is about reachability on this computer, not about whether recordings are equivalent. Inaccessible and unverified records should be investigated rather than discarded; even a file reported missing may still exist elsewhere or on another computer. This feature neither deletes files nor changes the saved keep-separate/candidate review decision.

This is an initial library-health diagnostic rather than an automatic duplicate-removal policy. Future maintenance workflows can combine file evidence with metadata, history, rating, cue, format and storage evidence, with explicit user review before any exported change.

### File health across the full saved collection

Use **Cleanup & migration → File health** for library-wide reachability analysis. Choose a saved snapshot/capture and explicitly start **Scan local files**. The scan runs in a cancellable background job using the local filesystem and stores its results in the private SQLite sidecar. Nothing reads or changes audio bytes; source libraries remain untouched. Results show checked and unchecked counts, Playable/Missing/Inaccessible/Unverified facets, search by artist/title/genre/ID, and stable global sorting across 50-row pages.

**Unchecked** means the track has not been probed in the current scan. **Unverified** means its recorded paths were considered but access could not be established. A missing file under an accessible directory is different from an unavailable volume. A status does not establish duplicate audio identity or authorize deletion. Re-scan explicitly after changing connections or library paths. Paused/cancelled scans can have partial observations; new scans refresh all evidence. Individual playback actions always validate the path again.

Cloud path evidence and single-track playback consent are described in
[Cloud file health](CLOUD-FILE-HEALTH.md). Choose the saved scan source using the
collapsed Collection snapshot control above the header.

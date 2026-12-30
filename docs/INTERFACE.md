# Interface and workflow

Use the language selector for interface labels, short guidance and confirmations. MusicBrainz batch states, provider counters, result sorting, file-health statuses, journal-monitor guidance and offline bubble selectors use the shared translated catalogue. Dynamic labels refresh with language changes while preserving selected bubble dimensions; user-provided tags, paths, identifiers, provider text and technical diagnostics remain unchanged. Library metadata, file paths, cue labels, technical identifiers and raw diagnostics retain their source values. The full project documentation currently uses English. The Documentation page renders the bundled Markdown; it does not download documentation or images from the internet.

The image shows the Workflow map in Japanese at phone width: the buttons wrap their labels, and the first step, 1 入力 (Inputs), follows below the introduction.

![Workflow map in Japanese at phone width: the title ワークフロー図, the introduction card with the 元データ解析ツール and XML と ZIP をインポート buttons and a ドキュメント link, and the first step heading 1 入力](screenshots/workflow-map-japanese-phone.png)

## Import and source analysis

New browser tabs open a clickable **Workflow map** connecting inputs,
transformation, enrichment, checks and outputs. Tool links remain in the
sidebar, and returning tabs retain their selected page. A preparation card and
post-load prompt explain internal snapshots and optional scans. See
[workflow requirements and inventory scope](WORKFLOWS.md).

Create an untouched rekordbox Backup Library backup before preparing transformed files. Preserve audio separately if it is excluded. For XML/ZIP review, create matching exports consecutively without intervening library changes. Uploaded files are temporary local analysis copies. The existing-file option reads originals in place and requires them to stay unchanged.

Source analyzer can instead inspect a database folder or collection XML. Close rekordbox and pause Cloud Library Sync for capture. Windows and Mac suggestions are optional; manual paths also work on Linux for a user-mounted filesystem. Read [migration](MIGRATION.md), [compatibility](COMPATIBILITY.md) and [capture/asset/history procedures](DISCOVERY-ASSETS-HISTORY.md) for details.

File health separates **Local access** from **Cloud presence**. **Yes** under
Local access indicates a successful local file inspection; **No** groups
Missing and Inaccessible. **Unknown** represents Unverified; records never
inspected remain Unchecked and must not be treated as No. **Scan local files**
checks the filesystem, while **Check remote files** on a connected provider
checks cloud metadata for the same saved collection. Cloud presence shows that
saved provider result and check time without making a new cloud request when
the page opens. Remote presence can be known while local access stays Unknown.
Local filtering and sorting run against the complete scanned index before the
50-record page is selected. Dropbox and Google Drive path filters use colored
labels. Cloud-only placeholders and absent cloud paths remain distinct from
confirmed local absence. Playback independently rechecks the path and requires
a fresh one-track confirmation for cloud-managed audio. See [cloud file health
and metadata API findings](CLOUD-FILE-HEALTH.md). These are not decoding or
audio-integrity tests.

**Cloud connections** guides provider selection, account authorization, source
selection and location review. Detected candidates retain their provenance;
selected-file download folders can also sit outside a provider desktop root.
A complete metadata preview must match the selected library before **Attach**
saves the relationship. Dropbox and Google Drive remain separate attachments,
and **Detach** does not remove files or disconnect the other provider. See
[connection guidance](CLOUD-CONNECTIONS.md).

**Dropbox connector** and **Google Drive connector** provide explicit
metadata-only checks for their attached collection. Register the provider
client, authorize in its browser screen, and choose **Check remote files**.
Remote presence and local availability are separate evidence. An individual
download requires its own confirmation; existing placeholders use the
individual Play flow. See [Dropbox setup](DROPBOX-CONNECTOR.md) and
[Google Drive setup](GOOGLE-DRIVE-CONNECTOR.md).

In saved native snapshot **Duplicate review** and **File references**, click a sortable column heading to order the entire filtered collection, not only the visible 50 rows. Click again to reverse direction; changing the column resets to page one, and Previous/Next retain the chosen sort. The arrows indicate direction, while the Review action column is not sortable. Large requests use the shared Loading / Waiting feedback without locking the page. File health independently sorts its full scanned SQLite index before paging.

The **Enrich** sidebar group contains separate **MusicBrainz** and
**OneTagger enrichment** pages. The Workflow map opens OneTagger directly.
Choose the CLI path and a snapshot, scan the current tags, and run batches
of up to 100 tracks. Review the tagged copies and choose which originals to
replace with backups. The page also retains folder mappings, manual handoffs
and report review. [OneTagger setup and workflow](AUDIO-MATCHING-AND-ONETAGGER.md#run-onetagger-in-workbench)

## Compact collection navigation and charts

**Collection context** and **Collection snapshot** share the top toolbar with
the temporary-copy notice, library input buttons, language, saved sessions and
theme. The page title sits below it. The toolbar wraps on smaller screens while
keeping its controls accessible. Both collection groups start collapsed.
Orange and pink outlines identify the two
controls. Their short labels show the current selections. Expand a control to
change its source, inspect capture times or use the existing snapshot actions.
Only one group expands at once; click outside or press Escape to close it.
Snapshot controls follow the active tool, while Collection context remains the
shared source for collection views. Choosing a tool snapshot retains that
tool's existing scope rules; it does not silently change the shared context.

The interface has a light and a dark theme. **Theme** in the toolbar offers
**Dark**, **Light** and **System**; **System** follows the light or dark
setting of the operating system. Workbench starts in Dark, and the browser
remembers your choice where local storage is available. Most screenshots in
this documentation use the light theme.

**Use local library** opens Source analyzer. **Use XML/ZIP backup** opens the
existing import dialog for a matching collection XML and Backup Library ZIP.
Neither entry creates or changes a library merely by opening its dialog. The
temporary-copy notice retains contextual **Details** and help links for pages
that need more explanation.

![Compact workspace toolbar with synthetic data](screenshots/compact-workspace-toolbar.png)

**Collection statistics** opens with counter cards for the selected source.
Set **Source**, the minute range or **Quick range**, then choose **Update
counters**; the cards change together. A card shows **Unverified** when the
captured metadata cannot establish the value. For example, **Missing audio
files** needs a Media inventory.

![Collection statistics for 401 synthetic tracks: the Source, minutes, Quick range and Cloud location filters with Update counters, and counter cards such as Total songs 401, Starred songs 313, Full manual cues 102 and Songs with no cues 299, with several cards reading Unverified](screenshots/collection-statistics-counters.png)

**Collection statistics** also shows addition-year, track-length, release-year and
saved-genre distributions. Release dates contribute their year only when a
valid captured year or ISO release date is available. Genre names retain their
saved spelling. For very many genres, an explicit Other saved genres bucket
collects small categories, retaining the complete known total.

Release years start with **Newest years first**. Use the compact selector to
switch to **Most tracks first** without changing the counts or requesting
another statistics scan. Unknown years remain last when shown; the separate
Hide unknown choice still controls their inclusion and the excluded totals.

The compact **Hide unknown** checkbox is remembered locally and shared with
Bubble and Tonality views. Statistics exclude unknown values independently for
each chart, showing displayed/total counts and the number excluded. A missing
genre does not remove a known release year or duration. Known zero values remain
visible. Unverified scalar counters can be hidden too, without changing the
captured collection or source totals. Key notation is another remembered
display choice; see [key grouping and evidence](DJ-INSIGHTS.md).

**Tonality & tempo** counts tracks with known and unknown tonality and with a
captured track colour. Known BPM values are grouped in 10-BPM bands; click a
band to inspect it. Unknown BPM stays outside the histogram. See [tonality and
tempo](DJ-INSIGHTS.md#tonality-and-tempo).

![Tonality & tempo for 401 synthetic tracks: counters for known and unknown tonality and colour, the mean, median and range of BPM, the BPM distribution from 80–89.99 to 170–179.99, and the top of the Tonality coverage table](screenshots/tonality-tempo.png)

**Library bubbles** draws one circle per category. In the image, **Split this
branch by** is set to **Saved genre tag**. The selected category, Techno, is
summarised above the map, and the legend lists each category with its track
count. Saved tags keep their own spelling and script, such as シティポップ,
طرب and Λαϊκά.

![Library bubbles split by Saved genre tag: the map controls, a summary of the selected Techno category with 35 tracks, twelve genre bubbles including シティポップ, طرب and Λαϊκά, and the legend with a count for each tag](screenshots/library-bubbles-genres.png)

**Hide metadata sidecars** is another shared, remembered display choice and
starts off. It recognizes filename hints for `._*`, `.DS_Store`, `desktop.ini`
and `Thumbs.db` in statistics, DJ insights, bubbles, tonality, captured
duplicate/reference views, File health and Dropbox results. Excluded counts
are shown, and turning the filter off restores the entries. It does not scan
audio, query a provider, delete files or remove library records.

The observed filename or current path takes precedence over XML and original
references: a valid current `contents_ABC123/music/Example.mp3` is not hidden
because an old original reference was `._Earlier.mp3`. A title alone is not
enough to classify a sidecar, and `contents_*` directories contain real audio,
not metadata debris. File health and Dropbox use the evidence saved by explicit
checks; older rows without the filename/classification evidence remain visible.
Hiding duplicate members does not change saved group identities or review
notes. This is a reversible display aid, not a cleanup recommendation.

![Optional metadata-sidecar filter with invented records](screenshots/metadata-sidecar-statistics.png)

See the [compact collection controls](screenshots/compact-bubble-filters.png)
and [four statistics histograms](screenshots/collection-statistics-distributions.png)
using invented metadata. [Screenshot provenance](SCREENSHOTS.md) describes the fixtures.

## Review and evidence

Duplicate decisions, reference changes and metadata overrides are staged locally. Cues inferred as manual or mixed take keeper priority; cue origin is inferred from editable labels. Review unresolved conflicts before export. Snapshot statistics describe captured library entries and can include duplicates. A zero play count does not prove a track was never played.

Routine pages use short technical labels. Expand information boxes or select **Details** for procedures and evidence limits. Small icons supplement visible labels; colour alone does not identify an action. See [Library lab](LIBRARY-LAB.md) and [DJ insights](DJ-INSIGHTS.md).

Personal-rating cells in live track tables show five clickable stars. This
includes duplicate comparisons and recording-group members, DJ insights,
bubble and tonality track lists, Lab tracks and Library intelligence playlist
contents. Click a star to stage 1–5, use the clear button for **Unrated** (0), or
reset a staged edit to its captured value. Unknown captured ratings remain
distinct from zero. A staged indicator and tooltip distinguish working values
from captured evidence. Buttons support keyboard activation, and a rejected or
stale save does not silently apply the requested value.

Single-track **File view** retains its instant star and colour palettes. These
edits use the private sidecar without an advanced-field unlock; original
libraries and audio tags remain unchanged. Aggregate rating histograms,
captured filters and evidence continue to describe the captured collection,
rather than being rewritten by a working edit. Detached offline exports remain
read-only. Comments retain their separate Save action, and copy exports still
require normal review and the matching workspace.

Select a track title in an insight table to open its **File view**. The dialog
shows the captured artist, album, genre, tonality, BPM, duration, track colour
and play count, followed by the **Personal stars** and **Track colour**
palettes. When the key is recognised, **Find nearby tracks** opens Tonality &
tempo with a search around this track's key and BPM.

![File view for Synthetic Title 2: cards for artist, album, saved genre House, tonality Am, BPM 124, duration, track colour Green and saved play count, the Find nearby tracks button, Personal stars with 1 star selected, and the top of the Track colour palette with Green selected](screenshots/track-details-panel.png)

## Export and cleanup

The paired XML/ZIP export uses one frozen decision snapshot. XML retains its input collection scope. A successful consistency check does not prove that rekordbox will restore a native ZIP. Use an isolated library and follow [restore testing](RESTORE-TEST.md).

Quick export generates an offline HTML explorer and minisite ZIP. Both now include an on-demand category bubble chart on the Overview page, grouping only dimensions included in that export. Public summaries use aggregate-only counts and labels; no individual track rows, audio, paths, usage or private ratings are added by the chart. The chart is rendered locally from existing export data, without a network dependency, and presents a readable category legend.  They contain metadata and interface language resources, not audio or a native backup. Changing display language does not rewrite metadata. Use **Stop and clean up** to remove temporary imports, database copies and incomplete exports; completed exports, reports and decisions remain. See [temporary-file handling](TEMPORARY-FILES.md).

## Optional internet queries

MusicBrainz retrieval requires an explicit sample review, enable switch and confirmation. Language selection and documentation browsing make no provider queries. The pilot sends only confirmed identity metadata, not paths or audio. See [community evidence](COMMUNITY-RATINGS.md).

**Enrich current library** defaults to the loaded XML/ZIP workspace. The collection selector can also use a connected Rekordbox desktop source already discovered through Source analyzer. **Use this library** prepares current metadata locally; a source-folder selection takes a fresh private database copy. Users do not need to visit Library lab to create a snapshot first. The snapshot remains the internal, immutable basis of each reviewed batch. If no usable source is connected, new previews and starts are blocked; saved results remain available for review. Switching libraries or changing the unavailable-audio option invalidates the previous preview and confirmation.

New batches include only **playable tracks** unless **Include tracks with unavailable or unverified audio** is checked. Preview checks availability before sampling and reports exclusions. Each new lookup checks again; a file that became unavailable is skipped without a provider request. Here, playable means readable local audio at a recorded path, not a successful decoding or listening test. Earlier batches without this availability policy require a new preview before starting.

Genre, album, year and playlist selectors display **Loading** and stay disabled while their first list is prepared. Later selections reuse the cached lists. Concurrent requests share the first load, failed loads expose **Refresh**, and empty lists show an explicit empty state. The progress notice stays at the top while scrolling and **View results** jumps to the batch progress/results. The saved-batch list shows active jobs in submission order and retains recent completed or interrupted jobs. Dismissal lasts until the active queue changes; reduced-motion preferences disable the entrance animation.

Files & workflow presents compact Rekordbox and Serato cards side by side, stacking on small screens. The Rekordbox card opens source analysis; the Serato card opens the existing experimental export section, not a Serato importer.

## Navigation and long operations

The sidebar groups 28 destinations under Sources, Files, Insights, Enrich, Cleanup, Migration and Help. All groups start open. Click a heading to close or reopen its group. The browser remembers your choices when local storage is available. Following a link or returning to a saved page reveals its group automatically. **Google Drive connector** and **Dropbox connector** remain separate entries under **Cloud connections** in Files.

**Tab** stops at each group heading and once inside each open group. Press **Enter** or **Space** on a heading to toggle it. Within a group, **↑** and **↓** move between destinations, wrapping at the ends. **Home** and **End** jump to the first and last entries. Press **Enter** or **Space** to open the focused page. **Skip to content** takes you straight to the current page heading.

Choose **Compact**, **Standard** or **Wide** to change the sidebar width. Small screens show the groups above the workspace. Opening a page brings its heading into view and moves keyboard focus there. Sidebar text, header notes, small buttons and form captions are at least 12 pixels. Eyebrow labels and the top toolbar controls stay compact so the toolbar fits on one row on wide screens.

The shared header places a compact informational notice between the title and selectors. Its first line explains that source files remain unchanged; on Play history, Collection statistics and Library lab it also presents the relevant page guidance and an expandable Details control. The original translated explanations and their documentation links remain available there, without full-width repeated banners. On smaller screens the note wraps beneath the controls.

Uploads, analysis and transformations show a centred progress dialog above a dimmed workspace. Wait for the current phase to finish or use the available Cancel or **Stop and clean up** action. Escape leaves the active operation in view. Indeterminate transfers show activity until measured progress is available. If the page loses contact with the application while an operation runs, the dialog stays open and shows **Reconnecting…**; it keeps asking for about a minute before it reports a failure, because the operation continues in the application. After you reload the page, it follows again an operation it was showing that is still running. Cancel takes effect at the next safe checkpoint: folder scans check after every thousand or so folder entries, XML reading after every 2 MB and every few thousand tracks, and Library lab checks after every few thousand tracks or saved findings. An operation that finishes after you selected Cancel is reported as cancelled, unless it had already published its result; completed reports and decisions are kept. An operation that stops in its own steps, such as deleting a Library lab report, reports what it completed before it stopped.

When a request fails, the notification includes the error and offers **Details** when diagnostic information is available. It stays until you dismiss it or choose another page; a redirect made by Workbench keeps it. An unexpected application error, in a request or in a background operation, shows a short reference that also appears in the application log with the technical details; the page shows no file path or exception text. **Copy diagnostics** copies the operation area, request method, result category and HTTP status when known. The diagnostic text uses a fixed set of fields so it can be shared independently of the task and its inputs.

Applying filters or refreshing results brings the updated list or summary into view on supported collection pages. The interface preserves focus in an edited field when possible and follows the system's reduced-motion preference. Reloading restores the previous scroll position after results from the same source are ready.

Summary cards balance totals with larger labels and evidence notes. Native ZIP copy and verification progress updates during large members, while unchanged compressed analysis data is streamed through. Completed outputs are published only after validation.

Duplicate review keeps the candidate list and comparison in separate scrolling panes. For a captured library, the candidate list uses the whole workspace until you open a group; **Close** in the comparison returns to that wide list and to the row you opened. A wide list shows whole column headings: a heading that would be cut off, for example in another font or a longer translation, takes the missing width from the Track column while that column keeps at least 220 pixels. Beside an open comparison, the Duration spread column joins the list only when the pane is wider than 820 pixels, so the Track column keeps its width. Captured master.db collections give more desktop width to the candidate list, use compact record cards for comparison, and keep Save review above the records. The explanatory note is available under Details. Candidate counts and duration spread sit in separate columns; narrow lists hide the spread column while each record's duration remains in the comparison. XML/ZIP workspaces give more width to the comparison and keep stage, skip and undo actions in their visible action bar. Clicking a candidate brings the review workspace into view. On narrower screens, Review opens a side drawer; Close or Escape returns to the candidate list and restores keyboard focus. Evidence and conflict options retain native controls with full labels. Keeper selection and staged export rules stay the same.

For a saved capture or snapshot, **Collection statistics → Storage** links the count of current paths with conflicting recorded sizes to the matching Duplicate review groups. The list uses the statistics duration, cloud location and sidecar filters. Open a group to compare saved sizes and each record’s difference from the smallest known size. Saved size differences describe the library records and do not verify file contents.

In captured **Duplicate review**, use the record-count chips to show exactly two records or at least three, five or ten. Their counts follow the active evidence, metadata and review filters. A custom minimum accepts any group size. **Recorded size difference** includes presets and custom limits in bytes or percentages. The percentage uses the smallest known size as its base. Within-tolerance results require size evidence for every member. A known difference above the threshold can still be shown when some sizes are missing.

**Same relative path under different roots** compares the remaining folders and filename after removing the recorded drive, profile, mount, or library prefix. The group detail shows its recorded roots and the prefixes removed. Under **Metadata and media filters**, enter one absolute recorded folder per line and choose **Save roots** to override detection for that saved collection. The longest matching override takes precedence.

Use **Minimum distinct roots** to focus on groups found under at least two or three recorded roots. The Roots column can sort the filtered list. It counts the root for each record’s current path, including logical rekordbox export folders. The entries describe saved paths from the capture.

**rekordbox USB filename matches** compares the names of recorded USB exports with their original candidates. The detail lists the rules that matched. A shortened name needs matching recorded size or positive durations within two seconds to link separate records. An explicit original path on one record is listed separately as a recorded path link.

The **Confidence** column sorts and filters the evidence already saved in the collection. A literal shared current path is strongest. Equivalent normalized paths with complete, equal recorded sizes come next. Matching artist and title with complete durations within two seconds follow. Groups with other hints show limited evidence. Known disagreements in size, duration, or ISRC get the conflicting tier even if the path is shared. Hover over a tier or open the group to see its reason. Confirm the audio and the record’s metadata before consolidating a group.

The Evidence menu loads counts for the saved collection using its sidecar visibility and recorded-root overrides. Workbench starts with **Same recorded path** because it uses a direct captured reference and remembers the last applied evidence mode in the current browser tab.

The advisory keeper score ranks the full group, including records on later pages. A positive captured manual-cue count starts with 100 points and adds up to 10 more, so manual cues always outrank a record with zero or unknown manual cues. Fresh cached **Accessible** evidence adds 20 points. Ratings add four points per star, rounded to a whole point. Plays add one point each up to 20, distinct playlists add two each up to 20, and automatic cues add one each up to 10. Unknown values add zero. Equal positive scores use the saved track ID for a stable recommendation, and a group with no positive evidence leaves the suggestion empty. The comparison shows the saved counts, playlist names, and last available file check.

An **ANLZ** badge identifies captured duplicate groups whose records point to separate saved analysis folders within the group. To see saved sizes and the **Unlinked analysis folders** list, select a Source analyzer capture made with recursive inventory enabled. The estimate sums measured logical bytes for the other records’ folders that have a single known owner in the captured collection. It excludes shared or uncertain folders and shows how many folders have saved sizes. The separate list includes folders with no reference in the captured collection. Other libraries may still reference those folders.

Chart match confirmation/export and Library intelligence report saving appear before their result tables and remain visible while scrolling. Saved-investigation cleanup previews appear next to the preview control, before the selection list. Track metadata editing already uses the File view dialog; row-level MusicBrainz and file-reference actions remain next to their records.

## Keyboard shortcuts in Duplicate review

In an XML/ZIP workspace, Duplicate review can be worked through without the mouse. The keys need no modifier key.

| Key | Action |
| --- | --- |
| **J** | Select the next candidate. |
| **K** | Select the previous candidate. |
| **M** | Stage the merge shown in the comparison, as **Stage merge** does. |
| **S** | Skip the candidate, as **Skip** does. |
| **U** | Undo the decision of the candidate, as **Undo** does. |
| **G** | In **Recording groups** view, stage the group as its plan shows it, as **Stage this recording group** does. |

**J** past the last row of a page opens the next page at its first row. **K** before the first row opens the previous page at its last row. Both count from the rows on screen, also while a page asked for with the page buttons is still loading, and both bring the review workspace and the selected row into view. In **Recording groups** view **J** and **K** move between groups, and **M**, **S** and **U** act on the inspected pair.

A decision key presses its button. It uses the selected keeper and the ticked options, and it acts only while that button is enabled and on screen, so nothing is decided for a comparison that is hidden or scrolled out of sight. When the comparison is out of sight, the first press of a decision key decides nothing and brings the comparison into view: a wide window scrolls to the review workspace, and a narrow window opens the comparison drawer, inside which the keys then work.

A decision is taken only for the comparison that is on screen when it is asked for. **J** and **K** can be typed ahead and run in the order typed. A decision key does nothing while a move or an earlier decision is still loading, or while the list reloads after a change of **Review as**, and neither does a click on a decision button. **J** followed at once by **M** therefore moves and does not stage the candidate that has not been shown yet, and a second **S** pressed before the list has answered does not skip the candidate that takes the place of the first. **G** stages the plan on screen: while the plan of a group is being worked out, its button is disabled and the key does nothing. When the application refuses a decision, the moves typed after it are discarded and the candidate stays selected.

Keyboard focus stays where the work is. Focus on a list row follows the selected candidate, through a move and through a decision that redraws the list; when a decision empties the list, focus goes to the message in its place. Focus on a control of the comparison, such as a review option or a decision button, returns to the same control of the comparison now drawn, or to the heading of the comparison when that control no longer exists. This also holds for focus moved to such a control while a move or a decision is still loading. Focus that was moved anywhere else in the meantime is left alone.

The keys are ignored while Ctrl, Alt, AltGr, Meta or Shift is held, while an input method is composing text, while another dialog is open, on other pages, and while focus is in a text field, a select or another editable element. A checkbox, a slider, a button and a list row do not take letters, so the keys also work after ticking a review option, starting playback or moving the preview slider.

The list shows the position of the selected candidate in the whole filtered result above the page range, for example “Candidate 120 of 3,340”. In **Recording groups** view it counts groups. When a decision removes the candidate from a filtered list, such as **Ready** or **Review**, the candidate now in its place is selected, so the position is kept. When decisions empty the last page of such a list while earlier pages still hold candidates, the last remaining page opens at its last row. The comparison drawer of a narrow window covers the list, so the heading bar of the drawer shows the same position.

The letters were chosen to stay clear of existing shortcuts. Browsers give an unmodified letter no action of their own; the keys that scroll or activate (arrows, Space, Enter, Page Up, Page Down, Home, End, Tab and Escape) and the Firefox quick-find keys (`/` and `'`) keep their meaning. A screen reader in browse mode handles its own single-letter navigation before the page receives the key; in focus mode the letters reach the page. **J** and **K** are the common next and previous keys of web lists, and **M**, **S**, **U** and **G** are the initials of merge, skip, undo and group. On a keyboard layout without Latin letters, such as Greek, Russian, Arabic or Thai, the same physical keys are used, also where such a key types a combining mark rather than a letter. A layout with Latin letters, such as AZERTY or Dvorak, uses its letters wherever they are on the keyboard.

**Use keyboard shortcuts in Duplicate review**, above the review workload, turns the keys off, for example for speech input. The browser remembers the choice where local storage is available; otherwise it lasts until the page is reloaded. **Keyboard shortcuts** beside it lists the keys, and the buttons announce their key to assistive software. The captured-library review has no keyboard shortcuts.

## Result-table sorting and navigation

Column headings in Library lab tracks and reports, saved history, DJ insights, bubble and tonality track lists, Library intelligence, MusicBrainz, File health and native collection tables sort the complete filtered result before pagination. Combined headings also offer a **Sort all results by** selector for individual fields such as artist, year, stars or duration. Duplicate candidate lists, Media inventory and storage groups offer sorting selectors. Original order restores the tool's normal ranking or saved sequence.

Numeric values are compared as numbers; missing values stay last in both directions. Sorting a saved session does not change its recorded sequence or the basis of BPM differences. Library lab sorts effective staged metadata; analytical views continue to describe captured metadata. Report downloads and insight CSV use the requested filters and order. Small, fully rendered summary tables retain the generic local sorter.

File-health ordering uses the last explicit saved local scan. **Unchecked** is
separate from **Unverified**. Live playback probes update the Play button
without moving rows or replacing the saved evidence. Provider results retain
their separate metadata-check time. File health scans run only when explicitly
requested; the SQLite index supports collection-wide filtering and sorting.

Browser Back and Forward restore the selected page. Source and filter choices, and collection sort choices, are retained per tab through navigation and reload. A reload starts at the first result page; an ordinary return to an already loaded view retains its page where supported. Consent, staged editor drafts, local filesystem paths and upload files are not restored from browsing preferences.

## Opt-in journal activity monitoring

Source analyzer can now monitor filesystem metadata for `master.db`, `master.db-wal` and `master.db-journal` from an existing saved modern source capture. Monitoring is **off by default**. When enabled on the Source analyzer page, the application checks for changes every four seconds; after two unchanged samples it can launch a new, independent read-only snapshot. It preserves the earlier report and never rewrites the source. Failed or changing captures are not presented as updated library state; reattempts are throttled. The normal progress dialog appears during a recapture. Metadata requests never overlap; disabling monitoring, leaving the page or selecting another report prevents an older response from replacing the selection.

This feature detects journal/file activity, **not necessarily committed database transactions**. It is not a raw WAL decoder, does not read uncommitted edits, and is not a guarantee of an immediately consistent view of an actively edited SQLCipher database. A WAL checkpoint can produce a stamp change without a logical library change. SQLite WAL transactions need a valid commit frame and snapshot-consistent access (see [SQLite WAL overview](https://www.sqlite.org/wal.html)). For a reliable migration snapshot, the normal recommendation remains to close Rekordbox and pause Cloud Library Sync.

## Audio folders on another operating system

Discovering a database on a mounted Windows volume does not translate its saved audio locations. In **MusicBrainz** or **File health**, expand **Audio folders**. Map the recorded drive or folder (for example `D:/Music`, or a Windows share such as `//NAS/Music`) to the corresponding directory on this computer (for example `/media/music/Music`). Choose **Check example paths**, review the actual mappings, then **Save audio folders**. Multiple drives can have separate mappings. Run File health again or create a new MusicBrainz preview.

Mappings belong to the selected source and are reused by its saved snapshots and freshly prepared MusicBrainz captures. They affect local availability, playback and enrichment eligibility only; original metadata, audio files and export references are unchanged. Windows paths and shares are matched at folder boundaries, including file URIs, Unicode and case differences. A recorded share is a text prefix only: Workbench never opens it, and the folder on this computer cannot be a share. Ambiguous case matches, traversal, unmapped network paths, symlinks and replaced/disconnected mount identities are held rather than guessed. A readable audio-suffixed file is not proof that its media content can be decoded.

## Workspace changes and import recovery

Workspace actions carry the workspace identity and revision that the tab reviewed. If another tab loads a different workspace or changes its working state, stale actions are rejected with a reload message. Use **Reload workspace**, then review the action again. Explicitly selected immutable snapshots remain separate from this active-workspace guard.

Interrupted uploads remove incomplete files and support retrying the same import. While the page stays open and the selected files are unchanged, resubmitting retains completed uploads, including a file whose success response was lost. Selecting different files creates a new import. Disk capacity, permissions, cancellation and interrupted streams produce actionable failures. Duplicate analysis submissions share the existing task. An import is made active only after its initial saved state is successfully published; a failed import keeps the previously active workspace.

Closing the application still removes temporary uploaded copies according to the existing cleanup policy. Saved decisions can be resumed by reattaching the matching original XML/ZIP pair; retries never bypass input-identity checks.

## MusicBrainz recording and release review

The first retrieved recording is a proposal. Expand **Alternative recordings**, select another retrieved candidate, explicitly consent to that retrieval, then choose **Retrieve selected recording**. Provider calls use the existing cache, pacing, cancellation and bounded queue. Finish or cancel queued lookups before changing a candidate. A failed retrieval keeps the previous result. A successful change resets identity approval, release selection and this batch's still-staged suggestions; later manual edits are preserved.

Approve the selected recording before choosing **Album / release**. Review its title, date, country, status, disambiguation and MusicBrainz ID, then choose **Use this release**. The choices are the bounded release list returned with that recording, not a complete discography. **Stage album** uses that explicit edition. **Stage release year** is separate from the existing first-known recording year. Unlock metadata staging for the selected snapshot before staging fields.

Each new MusicBrainz override retains structured provenance: batch, recording, optional release, source URL, field basis, retrieval, approval and staging times. Inspect it in the track editor's staged edits. Identity/release changes and revoked approvals clear only this batch's matching suggestions and record resets in the private override history. Review revisions reject stale selections from other tabs. Personal star ratings are never populated from provider similarity or community ratings.

Provider reference: [MusicBrainz API](https://musicbrainz.org/doc/MusicBrainz_API). The integration retrieves metadata; it does not submit changes to MusicBrainz.

## Exported references and destination platform

**Prepare export → Exported references** shows the target inferred from recorded current/XML paths. Windows drive-letter or UNC paths identify Windows; conventional macOS paths identify macOS. The helper's operating system and Audio folders mappings do not choose the target. For mixed or unknown source paths, choose Windows or macOS explicitly.

Selecting a target does not convert paths. Use **File references** to deliberately stage destination changes, then review them before export. An export is held if surviving references still belong to the other platform. New destination references and saved relocation edits are checked again before XML/ZIP output; Linux access paths and known playback aliases cannot silently enter the exported library. Destination and source-path evidence are included in the export manifest. A destination that another library entry already uses is refused: two entries would share one file, so review them as duplicates instead. An entry owned by another computer is not relocated here, because the new path would reach that computer after the next sync (#256).

In advanced Media inventory, **Exported reference prefix · required for staging** is distinct from the local search folder. For example, search `/media/disk/Music` while exporting under `file://localhost/D:/Music`. A scan without a destination prefix can help investigate matches, but cannot stage them. Supply the prefix and repeat the scan before staging.

Windows libraries remain Windows libraries when inspected from Linux or macOS. Accessing a Windows filesystem from a Mac does not imply a change of library destination.

## Zero metadata flags and DJ preparation filters

Captured duplicate review and DJ insights have colored **Zero-duration** and **Zero-size** quick filters. They select records whose saved duration or size is exactly zero; unknown values are not counted as zero. They do not scan audio or prove that a physical file is empty. Playability is independent, so a flagged record can still play. Duplicate filters count matching groups across the complete collection and keep every member of a matching group for comparison. Playback refreshes also update the comparison's availability badges.

DJ insights adds **Missing BPM or key**, **Played but unprepared**, **Favourites needing cues**, and **Long tracks / mixes**. Their rules are missing BPM/key, positive selected usage with zero manual cues, at least four stars with zero manual cues, and duration of at least ten minutes respectively. These filters describe captured metadata; they do not infer forgotten cues or identify mixes with certainty. The zero flags can be combined with a perspective. Source, perspective and metadata filter choices survive navigation/reload; CSV/report output uses the chosen filters.

## Allowed audio locations

Audio folders are checked against locations selected by the application: your home folder, the application's data folder, and detected mounted/local volumes. The panel lists these allowed locations. The check resolves links and requires a full directory boundary, so a similarly named sibling or a link outside those locations cannot broaden access.

Mounted NTFS audio remains supported. If a custom audio folder is outside all displayed locations, configure it on the helper host before starting the application, using the `LIBRARY_WORKBENCH_AUDIO_ROOTS` environment variable as a JSON list of absolute folders. For example, on Linux: `export LIBRARY_WORKBENCH_AUDIO_ROOTS='["/srv/music"]'`. This is host configuration; a browser request cannot add trusted locations. Use narrow music folders. These access boundaries never change recorded/exported paths.

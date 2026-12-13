# Share and browse an offline summary

**Share & offline summary** saves a standalone HTML file and a ZIP minisite. Both work in a browser after Library Workbench closes. They contain no music, artwork, waveforms, cue timestamps or rekordbox database. These files are summaries, not backups and cannot restore a collection.

You can use the loaded XML/ZIP workspace or a Source analyzer capture. For a lighter workflow, analyze a standalone XML collection export first: a native library ZIP is unnecessary when the XML has the metadata you want to share. Fields absent from that source remain unknown.

![Share & offline summary with invented data: a Read-only snapshot badge, cards 01 Choose captured metadata, 02 Generate the explorer and 03 Open it whenever you like, and the Start with XML only card with a Collection XML file input and a Read XML metadata button](screenshots/offline-summary-steps.png)

Open **Share & offline summary** in the sidebar, or choose **Collection XML** on the Workflow map. Cards 01 to 03 summarise the steps. To start from an XML export alone, choose the file under **Start with XML only**, then choose **Read XML metadata**. The XML copy is removed on exit; your original stays unchanged.

## Choose the audience

| Preset | What is saved | Suitable use |
| --- | --- | --- |
| **Public summary** | Category labels, counts, duration totals and average BPM for genre, artist, album, release year, BPM range, duration range, format, tonality and saved colour | Share the shape of your music collection without a track-by-track inventory |
| **Selected track list** | Title, artist, album, genre, year, BPM, duration and format for the selected playlist or track IDs | Share a selected part of your collection |
| **Private explorer** | Only the metadata fields you check; recorded paths require the separate explicit path choice | Keep a detailed personal reference |

Public summary is the interface default. It excludes individual tracks, track IDs, playlists, dates, play counts, personal ratings, cue information and file paths. Category labels can still reveal musical preferences or personal text in saved tags. It is a sharing preset, not an anonymity guarantee.

The selected list combines the chosen playlist and any entered track IDs, without repeating tracks that match both. Playlist selection does not disclose its name or other playlist memberships in that preset. IDs are used locally to select records, then omitted from the output. A selection must match at least one track.

Private fields are removed from the serialized data when unchecked: hiding a column is insufficient, so the exporter omits its values from both the HTML payload and the ZIP data file. Personal comments are never exported by this feature. Paths can reveal account or folder names and should normally remain excluded.

## Review the preview

The preview lists the number of tracks, included fields, excluded fields and metadata state before generating files. It reads metadata already captured locally. It does not contact an online service or publish anything.

When personal ratings are included, track rows and rating categories display
star symbols. Unknown ratings remain separate from Unrated (0). These detached
files are read-only: their stars show the metadata frozen at generation time,
including working metadata only when that export option was explicitly
selected. To stage a new personal rating, use a live Workbench track row or File
view; offline stars cannot change the private sidecar or original library.

**Captured metadata** is the saved source information. **Working metadata** applies your explicit local metadata overrides, such as reviewed genres or colours. Merge and relocation decisions are not applied to these browsing exports; their XML/ZIP library exports have a separate preparation and validation flow. The selected state is recorded in the generated files and export details.

Public summaries offer category tables and CSV export. Detailed presets retain search, filters, track details and only the category pages for included fields. Unknown values remain visible. Counts include library records; they are not a claim that every audio file exists or every record is a distinct recording.

## Open or share the result

1. Choose **Generate offline explorer**.
2. Download **Standalone HTML** and double-click it to browse. This single file is easiest to share. It carries the interface text the explorer uses, in every supported language, and none of the text of the rest of Workbench. A 40-record export is about 0.2 MB.
3. Alternatively download **Minisite ZIP**, extract the entire archive, and open `index.html`. Keep its files together.
4. Check the generated files before sending them to someone else. Library Workbench does not upload or publish them.

Finished summaries stay in the workspace for later download. Temporary imported library copies are still cleaned according to the normal exit procedure; deliberately exported summaries, reports and decisions remain.

## Explore a large collection XML in the browser

The [rekordbox Library Explorer](https://fantuz.github.io/rekordbox-migration-helper/) is a single web page that reads a UTF-8 rekordbox collection XML export in your browser. Start with the 192-track demo or open your own export. It shows tempo, key, genre and playlist breakdowns and exports filtered results as CSV. The XML stays on your device: nothing is uploaded.

- **Large files:** the page reads the XML in 256 KiB pieces and shows progress, with a **Cancel** button. There is no file-size cap; your browser's free memory limits how many tracks and playlist entries fit. Edge opened a synthetic 108 MiB collection with 160,000 tracks.
- **When to use Library Workbench instead:** for database backups, migration, duplicate review, edits and anything that writes a file for rekordbox.
- **Reporting a problem:** give the browser, the approximate XML size and the track count. Keep your collection export and file paths out of public issues.
- **Publishing:** GitHub Pages serves the page from the `gh-pages` branch (`index.html`). A change to the default branch doesn't update it.


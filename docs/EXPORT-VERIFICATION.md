# Independent export verification

Prepared rekordbox XML and native ZIP files are read independently before the completed export folder becomes available. A writer returning success is insufficient.

Before either writer runs, expectations are frozen from the original XML and encrypted database, the reviewed merge/cue decisions, reference edits and staged metadata. The reader compares the completed files against those expectations. It does not use a snapshot of the generated database as its expected result.

| Output | Comparisons |
| --- | --- |
| XML | Exact surviving IDs, track attributes and references, cue labels/positions/colours, saved tempo/grid entries, collection count, playlist hierarchy and ordered references, including repeated entries |
| Native ZIP | Database schema, active content metadata and references, resolved artist/album/genre/key/colour values, native cue rows and serialized cue summaries, playlist hierarchy and order columns, active content relations and backup contents count |
| Other ZIP members | Member names, original CRC and uncompressed size; existing writer checks also preserve compressed members |

Planned native values are compared in the form SQLite stores them. The reader applies each source column's declared type and default to its expectation. A value planned for a text column is expected as text. A cue restored from the serialized cache is expected with the declared defaults of the columns its cache entry lacks. The written database is not consulted for either.

Native bookkeeping timestamps, synchronization flags and update counters are excluded from semantic equality. Generated lookup IDs are resolved to the reviewed field values. Existing personal metadata is preserved unless covered by the frozen decisions. Native-only tracks required by XML playlists are checked against the original database and saved grids.

The private `report.json` records the verification basis, comparisons and an expectation digest for each format. A mismatch raises an error and removes the pending set, so half a pair or a failed result is not listed in Completed exports. Sources are never edited.

## Cue colours and rebuilt tracks in the XML

When a merge keeper's cues are written again, each `POSITION_MARK` takes its `Red`, `Green`, `Blue` and `Type` from the input XML mark at the same slot (`Num`), start and end. The mark of the track the cue came from is used first, then the keeper's and the donors' in merge order. A native-only keeper therefore keeps the colours its XML donor had at the same slot and time. A `Type` that disagrees with the cue's loop end is replaced by 0 (cue) or 4 (loop). The native `djmdCue.Color` value is never converted to RGB, because its mapping to rekordbox colours is not verified ([#174](https://github.com/fantuz/rekordbox-migration-helper/issues/174)). A cue with a native colour value and no XML colour is written without a colour, and `report.json` counts these marks as `cue_colours_omitted` in the XML validation. The reader builds its expected colours from its own reading of the input XML file, not from the catalog or the writer.

A track that is written from `master.db`, such as a native-only keeper or a native-only track in an XML playlist, also carries `Composer`, `Remixer`, `Label`, `Colour`, `TrackNumber`, `DiscNumber` and `Kind` when the database has them. `Colour` uses the same `djmdColor` reading as the native colour check. `Kind` is written only for the MP3, FLAC, WAV and AIFF file type codes. A value the database lacks is taken from the XML donor the keeper replaces, the first donor in the input order. `Kind` is taken from the donor only when both files have the same extension. The reader has its own table of these columns and checks every one of them.

Read-back validation does not decode audio, authenticate third-party metadata or certify a restore in rekordbox. Unchanged archive CRC/size comparisons are not a fresh SHA-256 audit of every analysis or artwork file. Test generated copies in an isolated library on their selected Windows/macOS target before replacing a working library, with Cloud Library Sync paused as described in the recovery guide.

Regression tests generate encrypted fixtures and deliberately alter playlist order, file references, cue labels, cue colours and types, metadata, the tags of a rebuilt native-only keeper and tempo entries after writer validation. They assert that the independent reader blocks publication. Other tests cover preserved repeated playlist entries, merges and native-only playlist recovery. A second fixture repeats the column types, defaults and index layout of a rekordbox 7 database. It covers a merge, a cue kept only in the serialized cache, later changes to those columns and the query plan of each per-track lookup.

## XML-only cues and duplicate merges

A cue can exist in the collection XML and not in the backup ZIP. Workbench reads such a cue from the XML and marks it as XML-only. It has no native seek fields, so a native ZIP cannot carry it. A staged merge is affected when the merged cue set of its keeper holds an XML-only cue. The cue can come from the keeper or from a donor. A donor cue that repeats a keeper cue at the same position is dropped by the merge and does not count.

While an affected merge is staged, a native ZIP export, including a paired XML and ZIP export, is refused before the export job starts and before anything is written. The message gives the number of affected keeper tracks and up to three titles. A separate XML export includes these merges and their cues.

**Prepare export** shows a notice in the **Matching XML/ZIP export** card when at least one staged merge is affected and the library version supports native export. It gives the number of affected staged merges and up to five keeper titles. **Unstage these merges** removes exactly those merges from the staged decisions in one step. Every merge into an affected keeper is removed, including a merge whose own donor has no XML-only cue, so no partly unstaged group remains. Other staged merges, skipped pairs, reference edits and metadata edits are unchanged. The staged count and the notice update at once, and the activity log records one entry. The notice is absent when no staged merge is affected.

The notice and the refusal are computed from the same merge results, so they agree. The count is read when **Prepare export** opens and after the action. The unstaged pairs return to **Duplicate review** as undecided candidates. **Stage ready pairs** and **Resolve auto cues** can stage them again, so export before staging another batch, or use a separate XML export to keep them.

Two local routes serve the notice. `GET /api/merges/xml-only-cues` returns `count` (affected staged merges), `keepers` (affected keeper tracks) and up to five `titles`. `POST /api/merges/undo` accepts either `{"selection": "xml_only_cues"}` or `{"pairs": [...]}` with pair IDs. It unstages the selected staged merges with one write of the workspace state and returns the workspace summary, `count` and `not_staged`. A listed pair that is unknown, undecided or skipped is counted in `not_staged` and left unchanged. A request with no selection, or with both, is rejected. The route requires the action token and the current workspace revision, like every other staging action. On a synthetic workspace with 14,000 staged merges, unstaging 300 of them took about 0.3 seconds and reading the count took about 0.13 seconds. One single undo request took 0.15 to 0.2 seconds at that size, which is 45 to 60 seconds for 300 of them.

## Hot Cue Banks and duplicate merges

A Hot Cue Bank can refer to a cue by ID, even when the bank entry omits its track ID. Before a native ZIP export, Workbench checks active bank entries and their serialized copies against the staged duplicate merges. A merge can move a donor cue to the keeper, retire a cue, or change the label or colour on a keeper cue.

If a bank relies on an affected track or cue, Workbench identifies the merge by its donor and keeper track IDs. Unstage that merge in **Duplicate review** to export the rest of the selection. To carry the merge forward, review the linked bank in AlphaTheta Rekordbox, then create a fresh matching backup ZIP and collection XML. An unreadable active bank holds the native merge until Workbench can establish which entries it references.

The check applies to the native ZIP, including a paired XML and ZIP export. A separate XML export remains available. Metadata-only exports and merges with unrelated bank entries continue normally. The independent native reader also compares the active serialized bank records when verifying the generated ZIP.

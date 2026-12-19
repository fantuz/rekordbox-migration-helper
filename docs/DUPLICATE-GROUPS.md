# Review more than two copies

Choose **Duplicate review → Review as → Recording groups** to inspect a recording with several candidate copies. One keeper can receive preparation from multiple donors. Pair view remains available for detailed cue comparisons.

The group panel lists **every member**, its title/artist/ID, manual/automatic cue counts, rating, addition date and reference path. Select one keeper, then use the member checkboxes to include or exclude donors. Exclude an alternate mix, edit or remaster that should remain a separate track. Selecting a keeper here applies to the group plan; choosing a card in the pair inspector applies to that individual comparison.

## Narrow candidates by recorded evidence

In an XML/ZIP workspace, combine the existing review filters with evidence from
both records. Compare recorded ISRC, duration (within or beyond two seconds),
size, and file extensions. The filters require evidence from both records for
the chosen comparison. Inspect the keeper and each donor before staging.

In a saved collection, **Same recorded ISRC** builds its own candidate groups.
Use the evidence and review-status filters to find groups worth examining.
Different editions can share an ISRC. Preserve distinct edits with
**Keep separate**, which also protects those references during Collection cleanup.

Select a candidate in a saved collection to compare its records, one above
the other. Each record shows its recorded duration, size, rating, play count,
cues, tonality, **Keeper score**, **Playlist membership** and **Current path**.
The **Suggested keeper** badge marks the record with the highest keeper score.

### Entries owned by another computer, and cloud twins

Each copy in the pair inspector shows its **Owner**: **This computer** or **Another computer**. Workbench tells them apart from the supplied XML, which rekordbox exports only for the computer's own entries. When the two copies have different owners, this computer's copy is suggested as the keeper. Retiring the other computer's copy is held: removing a synced entry removes it on its owner too after the next sync, and this computer's XML cannot reach it. Tick **Retire anyway** to stage it deliberately (#254).

A pair made of a local entry and the cloud entry uploaded from its file is marked **Same file**. On this computer the deck opens the local entry, while an XML import or a removal by path reaches the older of the two, so retire a twin by selecting it in rekordbox (#263).

When the cloud entry was created first, it is the suggested keeper: every computer sees it, and an XML import of the file's path reaches it, so the local twin's cues and rating can move onto it before you retire the local twin by selecting it. When the local twin was created first the usual rules apply, because an import would reach the local twin instead. Creation times come from the backup's `created_at`; without them no twin is preferred.

**Suggest the cloud entry created first as the keeper**, next to **After cues, prefer** in Duplicate review, turns this suggestion on or off. It is on by default and saved with the workspace (`cloud_first_keeper`). While it is off, the usual rules choose the keeper, and the inspector says that the cloud-first suggestion is turned off.

More generally, when both copies answer to one path (a local `FolderPath`, or the path a cloud entry was uploaded from) and the copy to be retired was created first, the inspector says that an XML import of that path reaches the copy to be retired. Retire that copy in rekordbox before importing, or keep it instead (#255, #262). The export route through a native ZIP restore is not affected.
Keeper suggestions are advisory. On screen the comparison panel scrolls when
the records do not fit at once.

![Two records of Synthetic Title 7 by Synthetic Artist 7 with the same duration, size, rating, play count and tonality. The first, under Old downloads, has keeper score 33 and no playlists. The second has the Suggested keeper badge, keeper score 37 and membership of 2 playlists](screenshots/duplicate-pair-comparison.png)

In this example both copies have the same recorded details. The second copy
is in two playlists, which adds 4 points to its keeper score, so it is the
suggested keeper.

## Read the plan before staging

The plan runs the same rules as staging, on a separate decision copy:

- **Ready to stage:** this donor directly matches the keeper and its preparation can join the accumulated result under the selected policies.
- **Held for review:** cue/rating choices conflict, another staged keeper overlaps, or there is no direct supporting match to this keeper. Inspect the relevant pair. A manual cue conflict stays held even if the automatic-cue policy is enabled.
- **Excluded:** this donor will not be included in this new group action.
- **Already staged:** an earlier decision already sends this donor to this keeper. Excluding a donor does not undo an existing decision; use Undo for that.

Example: A is the keeper, B adds hot cue B and C adds hot cue C. Both can merge into A. If D assigns a different manual position to hot cue B, D is held because it conflicts with preparation already added from B. Pairwise checks against the original A alone would miss that conflict. The combined preview catches it before staging.

Compatible cues accumulate across donors. An existing nonzero keeper rating is retained; if it is blank, the first compatible nonzero donor rating can fill it. A conflicting nonzero rating requires an explicit choice. Group members have a stable order, and the preview shows the result for that order. Auto/manual origin is inferred from editable cue labels, not guaranteed provenance.

### Rules for conflicting values

By default a conflict holds the merge for review, as above. Two rules can settle conflicts instead. Both are off unless you tick them, in the pair inspector or in the group panel, and each staged merge keeps the rules it was staged with:

- **Highest rating wins.** When the keeper, or what earlier donors gave it, and the donor have different nonzero ratings, the higher one is kept. It replaces **Keep selected sibling's rating** for that merge; only one of the two can be ticked.
- **When donors disagree, the newest donor wins, by last cue edit or else creation date (cues and beat grid).** Between two donors, a manual cue wins a hot cue slot against an automatic one (`1.1Bars`, `CUE(Auto)`), whichever is newer. Between two manual cues, or two automatic ones, the newer donor wins the slot or the cue label, and its beat grid wins when both bring one (see below). For a slot or a label, the two competing cues decide: when both are manual and both record when they were last edited (`updated_at` of the cue row in the backup), the later edit wins. Otherwise the entry created later (`created_at`) wins. For the beat grid, each donor's latest edit of its manual cues decides, and again the creation time when either donor has none. Automatic cues, cues read from the collection XML and a cue row's own `created_at` are never taken as an edit, and neither is the entry's own `updated_at`, which rekordbox also changes for plays and analysis. A time without its date, clock time and zone counts as unknown. The keeper's own cues are never overruled: a donor cue that conflicts with one of them stays held. When the times compared are unknown or equal, the conflict stays held too, and an export of the staged merge names the two tracks and the held conflict.

  *Limit:* rekordbox may stamp a cue row's `updated_at` without a user edit, for example during an XML import, an analysis or possibly a Cloud Library Sync. That has not been verified, so a recent `updated_at` is evidence of a change, not proof that the user moved the cue.

The pair inspector of a staged merge lists, under **Staged result**, every value a rule settled, with the rule and the track it came from, and the cautions of the staged result. A later decision about the same value replaces the earlier one in the list. The pair detail carries the same list as `staged_result.decided`. Each entry says which time decided it (`time`: `cue_edit` or `created`). The rules came from a real clean-up described in #255, where the most recently edited donor won.

**Stage this recording group** applies only the ready merges. Held and excluded members remain separate. This prepares working-copy decisions; it does not remove original audio or alter the live rekordbox database. **Undo last batch** removes that group action and restores any earlier choices it replaced. Ordinary reports and the export recap retain the applied decisions and held reasons.

In an XML/ZIP workspace the **G** key stages the group as the button does, once the plan of the group is shown, and **J** and **K** select the next and previous group. The other keys and their limits are listed under Keyboard shortcuts in Duplicate review in the [interface guide](INTERFACE.md).

## Groups are candidate relationships

A connected group does not prove every member is the same recording. A↔B and B↔C do not establish A↔C. The tool requires direct keeper/donor evidence and never automatically merges an indirect-only candidate. Metadata, cue agreement and saved waveforms can narrow a review; explicit local file hashes provide stronger file-content evidence where files are available.

Pair counts and track counts describe different work. Four fully connected copies can produce six comparisons but at most three removals; the displayed potential reduction is a bound, not a promise that all copies can be merged. Filters can also narrow the visible group. Group staging is bounded to 100 known members; oversized or malformed requests are rejected rather than partly applied.

In an XML+ZIP workspace, candidates come from identical saved preview fingerprints, and also from same-titled tracks whose saved waveforms agree within a tolerance: a mean difference of at most 2.5 of 31 per column, both tracks at least 30 seconds long and within 2 seconds of each other, and tempos that agree or are half or double. Such a pair shows **Saved waveforms agree within the tolerance**; it is evidence for review, not proof. A track used by a Sampler slot is kept rather than merged away ([Sampler slots](EXPORT-VERIFICATION.md#sampler-slots-and-duplicate-merges)).

### When the saved beat grids differ

A merge keeps the keeper's beat grid and copies the other copy's cues by time. When the two copies' saved grids differ, the import compares them beat by beat where both have beats, for constant and Dynamic grids alike. Each beat includes its sub-millisecond part when the EXT's table matches the grid, so two grids equal to the millisecond can still be **within 1 ms** rather than agreeing. The pair says how they differ, and each case is also an evidence filter:

| Filter | What the inspector says | Before merging |
| --- | --- | --- |
| **Saved beat grids differ by at most 1 ms** | Every beat lies within 1 ms. One copy may be longer, or nudged by 1 ms. | Either grid will do. |
| **Saved beat grids number the bars from another beat** | Every beat is at the same time, but bar 1 starts on another beat. Phrase and bar counters differ. | Keep the copy whose bar 1 falls on the musical downbeat. |
| **Saved beat grids are offset by a constant time** | The size of the offset in milliseconds and as a share of a beat. 50% means the grids sit on each other's off-beats. Every beat may differ from the average offset by 2 ms. | Check both on a deck; the wrong one mixes on the off-beat. Different formats of one recording can also start their audio at slightly different times. |
| **Saved beat grids are at half or double tempo** | One grid runs at half or double the other's tempo. | Keep the tempo you mix at. |
| **An MP3's start delay may explain the grid offset** | Only the MP3 copy's grid is later, by 10 to 71 ms. rekordbox times an MP3 from its first frame, so the encoder delay and any header frame come before the music. | Listen: the two copies may line up once played. |

Grids that differ in other ways, such as two Dynamic analyses whose tempo curves disagree, or unrelated tempos, show only **Saved beat grids differ**. A workspace saved by an older version shows these filters only after a fresh import.

**Cues set on the other grid.** When the copy to be retired gives the keeper cues, and the grids differ by more than 1 ms, the inspector says so: each cue keeps its time, so on the keeper's grid it may fall off the beat, for example half a beat away in the twin pair of #263. The merge is not held, and the cues are not moved. Check them on a deck after the import, or keep the copy whose grid the cues were set on. The pair detail carries the number of such cues for each choice of keeper (`cues_on_other_grid`), and a staged merge records it among its `warnings` (#255, #263).

**The other grid comes with the cues when the files are byte-identical.** Re-encoding shifts audio by a few milliseconds, but two byte-identical files have the same audio, so the grid the cues were set on fits the keeper too. When **Verify local file bytes** has proved that the two entries hold the same audio, a merge that gives the keeper cues also gives it the retired copy's beat grid and BPM. The proof is a SHA-256 of each entry's own local file, never a guess from size, name or length. Each entry's file must have been found by its recorded path, through a mapped folder: a file found only by its name and size may not be that entry's file, so it proves nothing, even when its bytes match. Two such files with the same SHA-256 are a proof of kind `identical_bytes`; one file that both entries' recorded paths lead to, such as a cloud twin and its local file, is a proof of kind `same_file`. This is on by default, as #255 proposed and applied: untick **Bring the beat grid of the copy to be retired with its cues** in the inspector, or the matching box in the group panel, to keep the keeper's grid. The grid stays the keeper's when:

- the files are not proven identical, a later comparison of the pair found different bytes, or a new media scan has cleared the comparisons;
- the keeper has manual cues of its own that the donor doesn't share, since they were set on the keeper's grid. Automatic cues of the keeper (`1.1Bars`, `CUE(Auto)`) don't keep its grid: when the grid comes, each gives way to the retired copy's cue of the same kind, which belongs to its grid, even one that **Keep selected sibling's cue when the other cue has an automatic label** would have retired. An automatic cue of the keeper where the retired copy has no cue of that kind stays, with a caution that it may not sit on the beats, so a merge never empties a hot cue slot. The inspector and the staged result list each automatic cue that gives way by hot cue or memory cue, name and time (`auto_cues_dropped`), because a cue moved by hand but still named `1.1Bars` is treated as automatic by its name, as the automatic-cue rule always has;
- an earlier donor's cues in the same merge sit on another grid, unless **newest donor wins** is ticked and this donor is newer.

Then the warning above still shows. The inspector says which grid the keeper will use and why (`grid_choice` for each choice of keeper), and a staged merge records it in `grid` (`track`, `reason`). The proof is stored with the staged decision (`file_proof`) and follows the pair's latest comparison: verifying a pair after staging it adds the proof to its staged merge, and a comparison that finds different bytes, or a new media scan, removes it. Each such change is a logged change of the staged decisions. A merge whose grid box was unticked keeps the keeper's grid whatever a later comparison finds. The export uses a stored proof only while it is still the pair's current proof, so the inspector, the staged result and the export always name the same grid. A merge staged by an earlier version has no proof and keeps the keeper's grid.

The XML export writes the donor's own `TEMPO` list and `AverageBpm` from the input XML, as rekordbox wrote them. A donor without `TEMPO` entries in the XML gives the grid of its analysis file and its native BPM, as a rebuilt track does. **Import To Collection** then replaces the keeper's grid and BPM with these values. The native ZIP doesn't write analysis files, so it refuses a staged merge that carries a grid and names the keepers. **Prepare export** shows these merges in the **Matching XML/ZIP export** card, and **Keep the keepers' own grids** sets all of them to keep the keeper's grid in one step; or export the XML alone ([export verification](EXPORT-VERIFICATION.md)).

In a library that uses Cloud Library Sync, two more cautions apply. rekordbox renames uploaded files, so a `(2)` in a cloud path doesn't mark a copy. Sampler slots use ordinary collection entries, and an upload creates a cloud copy of each sampler sound. Both are described, with measured waveform thresholds, in [rekordbox library internals](REKORDBOX-LIBRARY-INTERNALS.md#duplicates-grouping-proof-and-holds).

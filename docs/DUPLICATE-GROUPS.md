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

In a library that uses Cloud Library Sync, two more cautions apply. rekordbox renames uploaded files, so a `(2)` in a cloud path doesn't mark a copy. Sampler slots use ordinary collection entries, and an upload creates a cloud copy of each sampler sound. Both are described, with measured waveform thresholds, in [rekordbox library internals](REKORDBOX-LIBRARY-INTERNALS.md#duplicates-grouping-proof-and-holds).

# Audio access, matching evidence and OneTagger

## Mounted music folders

In **Audio folders**, map a recorded folder such as `D:/Music` to the connected local folder containing that music. The original Windows or macOS references remain unchanged. Local aliases support listening, File health, MusicBrainz eligibility and the OneTagger handoff.

Windows references can resolve differences in filename case and Unicode composition. Bounded directory indexes are reused until the directory changes. Ambiguous names, symlink escapes and replaced volumes remain unresolved. Reconnect a volume and review its mapping before rescanning; the application does not guess another destination.

**Accessible** means a nonempty, readable regular file with a supported audio extension. It does not certify decoding or successful playback. Empty files are Unverified and cannot be launched. Missing, Inaccessible, Unverified and Unchecked retain their separate meanings. Existing API consumers continue to receive the historical `playable` status key.

## MusicBrainz evidence

The original artist and title remain captured metadata. Search-only cleanup records every changed step, including spacing and dash normalization, leading articles, original-version suffixes, release attributes and featured artists. Queries try the exact tags first, then applicable cleaned tags, a base title and a title-only fallback, with at most four search requests. ISRC searches retain their dedicated strategy.

Open **Search and match evidence** to inspect original tags, cleanup, each attempted query and its candidate IDs. Failed provider requests retain their attempt history too. Candidate evidence records title, artist, version, duration and unconfirmed-identifier disagreements. Version differences are flagged whether the source or the candidate has the extra version qualifier. Cleanup never becomes a title edit or automatic identity approval.

The approach takes inspiration from [OneTagger MatchingUtils](https://github.com/fantuz/onetagger/blob/master/crates/onetagger-tagger/src/lib.rs). It is a bounded tag-search workflow, without acoustic fingerprinting or audio uploads.

## Run OneTagger in Workbench

Open **Enrich → OneTagger enrichment**. Choose the absolute path of a trusted
CLI executable on the computer running Workbench and save the path. You can
also choose its containing folder or a OneTagger desktop install that includes
the companion CLI. Download the matching CLI from [OneTagger v2.6.0](https://github.com/fantuz/onetagger/releases/tag/v2.6.0).
On Windows the release binary is `OneTagger-windows-cli.exe`. Workbench can
also discover `onetagger-cli` on its `PATH` or use the
`LIBRARY_WORKBENCH_ONETAGGER_CLI` environment variable.

1. Choose a saved snapshot and create a selection of up to 100 accessible tracks for a run. Use **Scan current tags** to inspect the source tags. A run can copy up to 16 GiB of audio. Use **Audio folders** if the recorded paths refer to another computer.
2. Choose MusicBrainz, iTunes or Deezer. Review the provider notice, then choose **Run OneTagger**. The provider receives metadata used to match the selected files. Workbench runs AutoTagger on local copies with the chosen provider. The default policy fills missing tags. You can allow replacement on the copies before running again.
3. Workbench checks the written tags against the OneTagger report and shows the changed fields. Select and confirm the files you want to replace with their complete tagged copies. Workbench rechecks the originals, backs them up, and replaces each file in place. The result lists the backup location and any files that could not be replaced. If Workbench stops during a file write, for example when it is closed or the computer loses power, the next start removes the hidden partial copy (`.workbench-onetagger-….tmp`) that it left beside the original and shows the write as interrupted. Files marked interrupted may have been replaced, and their backups are kept. Originals that are not listed were not replaced. Run OneTagger again to write the remaining files.
4. You can also download tagged copies or stage individual fields in the working library. Tagged copies are temporary. Download them before another successful run or before closing Workbench. Backups have an `original-paths.json` file that maps each backup to its original path.

If Workbench cannot verify an audio file immediately after replacement,
it marks that file **interrupted** and keeps its original backup. This can
happen even while Workbench stays open. Use the backup map to find the
original, compare it with the current file and review the tags before
deciding whether to restore it or run OneTagger again.

The CLI run targets album, genre, label and release year. The review remains
available as metadata evidence after a temporary copy expires. Staging library
fields uses its own edit revision, including when audio files have been written.
Provider catalog coverage determines which fields the CLI can fill.

## OneTagger handoff

1. Open **Enrich → OneTagger enrichment** in the sidebar, or choose OneTagger on the Workflow map. Expand **Collection snapshot** above the header to select a saved snapshot. Use **Audio folders** when its recorded paths belong to another computer.
2. Search and select up to 500 accessible tracks. Selections persist across result pages. Click **Create OneTagger selection**.
3. Download the JSON selection manifest. In a OneTagger build with results support, load it under **Auto tag → Input & Tags → Helper selection manifest (optional)**. For this manual handoff, OneTagger edits the selected source files and saves a results JSON. Review providers and tag settings, disable file moves, and start tagging.
4. Keep the files at their selected locations. Return to the saved selection and use **Import OneTagger results JSON**. The Helper checks the selection identity and independently compares current files and tags with the report before preparing review. Alternatively, drop the exported M3U into OneTagger's playlist area and use **Rescan tags after OneTagger** afterward. Read failures and invalid tags remain visible. Missing tags do not clear captured library values.
5. Review changes to title, artist, album, genre and year. Select only the fields you want, unlock metadata edits and confirm **I reviewed the selected tag changes.**, then **Stage selected fields**. Fields are unchecked initially. Personal stars, cues, grids and references are excluded.

The UTF-8 M3U uses the bridge machine's resolved local paths. The manifest stores these separately from each track ID and its original references. For current OneTagger (including v2.6.7), the default download preserves spaces, percent signs and Unicode literally. Re-download playlists made by older Workbench releases if you plan to use them with current OneTagger. This handoff must run on the same computer as OneTagger; it is not a transferable Windows/macOS export path conversion.

Selections and reviews survive application restarts. A different mapping, newer rescan, changed tag file or intervening metadata edit invalidates old approval. Staging is atomic and keeps per-field provenance. Snapshot-only edits remain sidecar edits; only a matching loaded XML/ZIP workspace can apply them to its prepared export.

Supported handoff/read-back formats are MP3, FLAC, AIF/AIFF, M4A, WAV, OGG and Opus. Files that OneTagger renames or moves require a new selection. The bridge does not infer replacement files by name.

See [results JSON instructions and contract](ONETAGGER-RESULTS.md) for limits, statuses and provider evidence. OneTagger v1.7.2 supports the M3U/rescan workflow but percent-decodes every entry. For that legacy build only, copy the playlist download URL and append `?format=legacy-percent` to get the distinctly named compatibility file. Do not feed that legacy file to current OneTagger. JSON report exchange requires builds containing the linked integration changes.

The M3U behavior follows [OneTagger's playlist reader](https://github.com/fantuz/onetagger/blob/master/crates/onetagger-playlist/src/lib.rs). Synthetic tests cover the handoff and the browser-driven copy and review workflow. Live provider availability varies by catalog.

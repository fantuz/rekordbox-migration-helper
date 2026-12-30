# OneTagger results exchange, versions 1 and 2

This is a local, same-computer workflow. Workbench can use the installed OneTagger CLI to tag temporary copies and verify the resulting report. The manual handoff exchanges a selection manifest and results JSON with OneTagger. [Run OneTagger in Workbench](AUDIO-MATCHING-AND-ONETAGGER.md#run-onetagger-in-workbench)

The original five-field workflow uses [OneTagger #47](https://github.com/fantuz/onetagger/pull/47) and the merged Helper #67/#68 changes. Label/composer support is paired in [OneTagger #48](https://github.com/fantuz/onetagger/pull/48) and [Helper #70](https://github.com/fantuz/rekordbox-migration-helper/pull/70). Development builds can retain the same application version; check the build commit and negotiated report version. Workbench acceptance does not certify an installed OneTagger application.

## Manually exchange a selection and report

1. Open **Enrich → OneTagger** in Workbench. Choose a source using **Collection snapshot** above the header, then create a selection of 1–500 accessible tracks and download its JSON manifest.
2. In OneTagger, open **Auto tag → Input & Tags → Helper selection manifest (optional)** and choose that file. The manifest supplies the entire input selection and enables **Save tagging results JSON**. Review providers and tags, and disable both success and failure file moves.
3. Start tagging. The completion panel shows the results JSON path and an **Open results JSON** button. Reports are saved in the application's data directory under `runs/tagging-results-<run_id>.json`.
4. Return to the same saved Helper selection and use **Import OneTagger results JSON**. The Helper independently reads the selected audio and compares it with the report.
5. Review title, artist, album, genre and year, plus label and composer when supplied by version 2. Select fields, unlock metadata edits, confirm the review and stage the selected fields. Import alone does not stage changes.

The review shows independently verified, unverified and not-written counts. A cancelled run can contain completed writes; only independently verified written rows offer fields. Provider scores retain their reported scale and are not treated as probabilities. Failed/skipped/unprocessed rows retain their evidence without proposed fields.

Use **Download review JSON** to retain the private review and its provenance. Saved selections and their latest reviews survive application restart. Staged metadata changes make an earlier review outdated: import or rescan again before selecting additional fields. Report evidence remains available for inspection.

![OneTagger report verification, provider evidence and explicit field review using invented metadata](screenshots/onetagger-results.png)

The existing M3U handoff and **Rescan tags after OneTagger** remain available when a report is unavailable or stale. Rescanning makes a new review of current tags; it does not retain the imported report's provider evidence.

### CLI

Use a saved AutoTagger configuration, with file moves disabled:

```sh
onetagger-cli autotagger --path . --config config.json --selection-manifest onetagger-selection.json
```

The CLI still requires `--path`, but the manifest replaces that input with its exact selection. For a normal folder run, add `--report` to save results without a Helper identity. Generic reports cannot be imported into a saved Helper selection.

The OneTagger page retains its direct `#onetagger` link. Navigation
back from MusicBrainz retains an unfinished selection; reloading restores the
selected snapshot. **Audio folders** is available on the bridge itself. Saved
handoffs and reports remain available through **Saved selections**.

![OneTagger bridge as a standalone enrichment page](screenshots/onetagger-page.png)

## Report contract

Reports identify their format with `schema: "onetagger.tagging-results"` and `version: 1` or `version: 2`. They contain a unique 32-character hexadecimal run ID, application version/commit, creation/completion timestamps and an optional selection identity. The identity preserves `id`, `snapshot`, `snapshot_digest`, `scope_key` and `mapping_revision` without reinterpretation.

Each track records its Helper track ID (when present), original local path, final path, before/after tag snapshots, final file state, read errors and provider attempts. Several library IDs can reference the same file: OneTagger tags it once and reports every selected ID.

| Field | Meaning |
| --- | --- |
| `before`, `after` | Disk-read objects with nullable `title`, `artist`, `album`, `genre` strings and nullable integer `year`; null object on read failure |
| `file_state` | Final byte `size` and decimal-string `modified_ns`; timestamps use strings to preserve nanosecond precision in browsers |
| `status` | `written`, `failed`, `skipped` or `unprocessed` |
| `attempts` | Provider ID, optional provider track/release IDs, outcome, optional score/reason and Shazam-use flag |
| `before_error`, `after_error` | Optional read-failure explanation |
| `cancelled` | Whether the run observed cancellation; unprocessed selected rows remain present |

Successful fallback writes take precedence over earlier failed attempts, whose evidence is retained. Scores are provider evidence, not calibrated probabilities. Configuration, credentials, tokens and provider response bodies are excluded. Reports include local filenames and music metadata.

Snapshots describe stored scalar values, not proposed provider values. Vorbis uses the primary value; ID3/MP4 reconstruct their stored text separators. The Helper uses its own tag reader and blocks review eligibility when the readers disagree. Missing values never imply permission to erase library values. Final read-back happens before any configured post-command; a later change makes that report stale.

Selection manifests are limited to 2 MiB in UTF-8. If the annotated version exceeds this limit, Workbench downloads a compact version with the same selection identity, schema, results version, track IDs and local paths. Original references and tags remain in the saved selection. If even the compact version is too large, select fewer tracks. Workbench accepts uploads up to 8 MiB with at most 100 attempts per track. A larger report remains available on disk, but requires a smaller selection or a tag rescan for review.

Newer OneTagger reports can describe a written result as partially written or a skipped one as deferred. Expand the report for each track to see provider warnings and any suggested retry delay. A later successful attempt can supersede an earlier deferral. Workbench retains the attempts when staging reviewed changes. It never retries a provider automatically. Deferred files have no proposed edits, and partially written files still require independent tag verification and explicit field approval.

### Workbench upload and verification

`POST /api/onetagger/<selection-id>/import-results` accepts the producer's raw UTF-8 JSON file with the local action token. The original draft envelope `{"report": ...}` is also accepted within the same request limit. The browser sends file bytes directly, preserving nanosecond strings and duplicate-key detection. `digest` is SHA-256 of the uploaded JSON bytes; for an enveloped API request it includes that envelope.

Ambiguous duplicate keys, nonfinite numbers, invalid encoding, excessive size/depth, unsupported versions, foreign selections and incorrect membership/path mappings are rejected before audio read-back. Application/timestamp/provider fields are bounded; timestamps require timezone information. Configuration and raw provider-response fields are not retained. Scores must be finite, but no common provider scale is assumed.

Written rows need successful write evidence, final read-back and file state. Workbench checks file size and exact nanosecond mtime, then compares its independently validated tag values. Missing/invalid read-back, stale state, reader disagreements and unavailable files cannot offer edits. Valid stored release dates such as `2020-12-31` supply their year component. ID3 text values and repeated MP4 text atoms are joined with the producer's comma-space separator. The scalar Vorbis fields continue to use the primary value.

These checks establish consistency with current selected-file metadata, not cryptographic audio identity or provider authenticity. Reported before-tags do not replace captured library baselines. Only independently read fields supported by the report version can be staged. File state is checked again before the transaction commits; a detected change rolls back values, history and revisions together.

See the shared [example fixture](fixtures/onetagger-results-v1.json).

## Review boundary

The Helper requires the supported report version and an exact saved selection identity, membership and path mapping. It opens files through its saved selection, never through paths supplied by a report. Current file state and tags must agree with reported read-back before any field becomes eligible for review. Failed/skipped/unprocessed rows remain evidence without proposed edits.

Import prepares a review only. Explicit field selection, edit unlock, revision checks, current-file revalidation and atomic staging remain required. Changed mappings, snapshots, files, reviews or staged metadata invalidate stale approval. Personal stars, cues, beat grids, play counts and playlist membership are outside this first contract. Library export continues through the Helper's existing XML/native ZIP writers.

Move/rename operations are excluded from Helper-bound tagging runs. Create a new selection after moving files. Generic reports can record final paths but do not authorize the Helper to relocate a library.

For in-app CLI runs, Workbench supplies temporary paths in the manifest and
checks report membership and file state against those copies. Only values that
changed on a verified copy are eligible for a new field proposal. Confirming
file writes applies the entire tagged copy to each selected original after a
fresh file check and backup. Staging individual library fields uses its own
edit revision. Download links for tagged copies expire when those copies are
cleaned up.

## Validation and limits

GitHub Actions covers actual tag read-back, fallback outcomes, cancellation, malformed reports, duplicate IDs, Unicode/percent filenames, changed files/mappings and preservation of unselected library fields. Both repositories check the same JSON contract fixture. Workbench browser acceptance uses real HTTP, SQLite and generated ID3/WAV metadata: selection across pages, raw report upload, cancelled/mixed outcomes, fallback evidence, duplicate JSON rejection, stale reports/reviews, explicit staging, downloads, 13 languages, mobile controls and saved reports through a server restart. The results workflow runs with the existing Chromium/Firefox/WebKit checks; the server-restart check runs in the Chromium workflow-integrity job.

Provider requests are synthetic/offline in these tests. The tests do not certify a live provider match or import into an installed rekordbox application. BPM/key editing remains outside this bridge. Version-2 label/composer support and the measured read-reuse behavior are described below.


## Version 2 and compatibility

Version 2 adds optional nullable `label` and `composer` strings to the before/after snapshots. The original five keys remain required. Missing metadata never authorizes clearing library fields. See the [version-2 fixture](fixtures/onetagger-results-v2.json).

New Helper manifests request `results_version: 2`; manifests without this key receive version 1. New Helper builds continue to accept version 1 and restrict those reviews to its original five fields, even if additional tags exist on disk. Older producers ignore the manifest extension and remain usable. Generic folder reports now use version 2.

Label uses OneTagger's publisher tag mapping: ID3 TPUB, Vorbis PUBLISHER and MP4 com.apple.iTunes:LABEL. Composer is read from existing ID3 TCOM, Vorbis COMPOSER or MP4 ©wrt metadata; this change does not add composer lookup to providers. Reader disagreement remains ineligible. Approved values export to XML Label/Composer and native LabelID/ComposerID lookup rows. BPM, musical key, beat grids, cues and personal stars are unchanged.

## Automated round trip and performance

The paired follow-up is [OneTagger #48](https://github.com/fantuz/onetagger/pull/48) and [Helper #70](https://github.com/fantuz/rekordbox-migration-helper/pull/70). Both GitHub workflows pin the sibling's source commit. CI exports a real Helper selection, runs the production Rust batch with an offline provider, imports its actual JSON through Helper's API routes and verifies explicit SQLite staging. MP3/M4A, duplicate IDs, provider fallback, legacy negotiation, cancellation and stale-file rejection are covered. The test provider is compiled only in a Rust integration test and is absent from application binaries.

The round-trip runner uses Flask's test client and a synchronous job adapter; existing browser tests separately cover HTTP and browser interactions. It does not certify live provider matching or import into an installed rekordbox application. JSON CI artifacts record both source commits, elapsed times and file-read counts.

OneTagger filters successful files once per provider batch instead of scanning the list for every result. Helper reads each unique file once per import or staging operation, validating file state on reuse and again before committing edits. No file cache survives the operation. A 500-reference regression checks that repeated references share one metadata read and that a changed file invalidates reuse.

## Finding the current collection

OneTagger opens the saved snapshot that matches the current collection. Use **Collection snapshot** to choose another. If the current source still needs a snapshot, use **Save a snapshot for insight tools** from OneTagger. Select one accessible track and click **Create OneTagger selection** to see the batch under **Saved selections**.

## Beatport track and release IDs

Open a track in **Track Details → Catalog IDs**. Workbench shows a numeric Beatport-style filename prefix as a lookup suggestion. Enter the track and release IDs you verified, or use **Look up Beatport track** with OneTagger CLI 2.6.1 or newer and authorized Beatport API access configured for the app. Review the returned artist and exact mix. A release ID refers to the store's specific edition.

**Stage catalog IDs** saves the pair in the local Workbench database for that library row. **Review MP3 tags** reads the current tags from an accessible local MP3. After checking the preview, confirm **Save IDs to MP3** to write the OneTagger-compatible `BEATPORT_TRACK_ID` and `BEATPORT_RELEASE_ID` ID3 fields. Workbench verifies a tagged copy and keeps an original backup before replacement. Files with no local MP3 can still have catalog IDs staged in Workbench.

Use `library-id:<id>` in the collection searches that offer Library ID lookup. A shared Beatport track ID identifies a catalog duplicate candidate. Check paths and local file evidence before making cleanup decisions.

Choose **Browse executable** to select your OneTagger companion CLI in the desktop file dialog. Workbench uses the Windows and macOS dialogs directly. On Linux, the dialog is available in graphical sessions with Zenity or KDialog. Downloaded Windows copies such as `OneTagger-windows-cli (2).exe` are accepted. The selection fills the path field. Choose **Save CLI path** to keep it, or enter the path manually if the desktop dialog is unavailable.

Workbench checks saved paths against your home, application, or Workbench data folders before use. For a portable installation elsewhere, add its folder to `PATH` or set `LIBRARY_WORKBENCH_ONETAGGER_CLI` to its full executable path before starting Workbench.

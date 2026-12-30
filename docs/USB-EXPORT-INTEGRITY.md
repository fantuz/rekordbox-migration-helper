# Check a USB export with prolink

Open **Exports → USB export integrity** in Library Workbench. You can also
jump straight there from **Workflow map → Verification** or
**Library Lab → Checks**. The check runs the same standalone `doctor` command used by Recordbox. Select the root of a
stable local USB export (the folder containing `PIONEER`), not your desktop
`master.db` or a backup ZIP. No Workbench session or imported library is
required. Leave files unchanged while checking. The tool does not rewrite
media or connect to CDJs and has no automatic launch or install.

## Set up the optional helper

Use a trusted [fantuz/prolink CLI ZIP](https://github.com/fantuz/prolink/releases/latest)
for your OS and CPU that supports `doctor --json` schema version 1. Choose the
CLI ZIP, not the Prolink Desktop installer. Verify it against `SHA256SUMS`
from the same release and extract it to a directory you control **outside**
the export. Use `bin/prolink-offline.exe` on Windows or `bin/prolink` on
macOS/Linux. No Prolink GUI, packet capture driver or administrator rights
are needed for this offline check.

Configure the absolute path to the extracted executable and the SHA-256 of
that **executable**, not its ZIP. Keep the executable and its directory under
your control; don't run a helper obtained from an untrusted device. Start
Workbench from the same terminal so it inherits both settings:

```sh
export LIBRARY_WORKBENCH_PROLINK="/absolute/path/to/extracted-prolink/bin/prolink"
# Set this from the executable after verifying its trusted source.
export LIBRARY_WORKBENCH_PROLINK_SHA256="paste-the-64-character-executable-digest"
```

On Linux use `sha256sum "$LIBRARY_WORKBENCH_PROLINK"` to obtain the binary
digest after verifying the source; on macOS use
`shasum -a 256 "$LIBRARY_WORKBENCH_PROLINK"`.

From that terminal, run the command that matches your Workbench:

- Source checkout: `./start.sh` from the checkout.
- Linux portable: `./"Library Workbench"` from inside the extracted application folder, with `_internal` beside the binary.
- macOS app in Applications: `"/Applications/Library Workbench.app/Contents/MacOS/Library Workbench"`.

Windows PowerShell example, after verifying the ZIP:

```powershell
$env:LIBRARY_WORKBENCH_PROLINK = 'C:\Tools\prolink\bin\prolink-offline.exe'
$env:LIBRARY_WORKBENCH_PROLINK_SHA256 = (Get-FileHash -Algorithm SHA256 -LiteralPath $env:LIBRARY_WORKBENCH_PROLINK).Hash
# From inside the extracted Workbench portable application folder:
& '.\Library Workbench.exe'
```

For Windows Setup, substitute the full path to the installed executable (use
the Start shortcut's **Target** property). Start the executable directly from
the terminal that set the variables; launching from Finder, Start or an
already running Workbench session won't inherit those terminal settings.
Stop and restart Workbench after changing helpers or hashes. The browser can
provide only the USB path and the
optional ANLZ flag, never the executable or its arguments.

## Read the results

- Missing audio, an unreadable classic catalog, and other blockers appear as
  errors. Broken playlist references and missing analysis can be warnings. The
  result separates a local check with errors from one that reported none; a
  readable, non-empty track may still be unplayable on a deck.
- For a missing track, compare the exact catalog path with the actual export,
  including case and composed/decomposed Unicode spellings. Local filesystems
  do not all resolve those names the same way. Workbench neither guesses which
  near-match to use nor renames files. If multiple files could match, check the
  intended track in the source library and re-export rather than guessing.
- **Deck format compatibility** matches these exact model names to the catalog
  they require, based on [AlphaTheta’s equipment notice](https://alphatheta.com/en/information/important-notice-rekordbox-ver-7-3-0-automatically-sync-the-libraries-on-your-usb-storage-devices/)
  and [OneLibrary FAQ](https://rekordbox.com/en/support/faq/onelibrary-7/).
  Pioneer DJ confirms that the [original XDJ-1000](https://www.pioneerdj.com/en/product/dj-players-turntables/xdj-1000/)
  loads tracks from a rekordbox USB drive. Its classic classification follows
  the [2014 launch description](https://www.pioneerdj.com/en/news/2014/xdj-1000/).
  Of the two models, the later equipment notice names only the XDJ-1000MK2.

  The CDJ-3000 row reflects [firmware 3.22](https://www.pioneerdj.com/en/news/2026/cdj-3000-firmware-update-322/),
  which reads classic Device Library. Units still running the
  [withdrawn 3.30 firmware](https://www.pioneerdj.com/en/news/2026/cdj-3000-firmware-ver330-important-notice/)
  [prioritize OneLibrary](https://alphatheta.com/en/information/important-notice-for-customers-using-usb-devices-with-our-dj-equipment/).
  The CDJ-3000X has its own OneLibrary row. Workbench cannot detect the
  player's firmware, qualify unlisted models or verify physical playback,
  USB formatting or audio decoding. A catalog filename alone cannot
  establish that its contents are readable.

  Recordbox keeps the same two lists. `test_fixtures/usb-deck-compatibility.json`
  records each model with its catalog and source, and the SHA-256 of
  Recordbox's lists at a recorded commit; `test_usb_deck_fixture.py` checks
  Workbench's lists and report against it offline. To compare the lists
  with another Recordbox checkout, run
  `LIBRARY_WORKBENCH_RECORDBOX_CHECKOUT=/path/to/recordbox python -m unittest test_usb_deck_fixture -v`.
  For the offline comparison of both implementations, see below.
- Optional **Validate ANLZ file framing** checks referenced classic analysis
  containers using the helper's budget. Workbench also looks for recognized
  cue entries in standard ANLZ files under `PIONEER/USBANLZ` on the same USB
  volume, using its existing read-only analysis reader. The scan skips links
  and other volumes and has separate directory, time, and read caps (20,000
  entries, a 10-second budget checked between entries, and 64 MiB total;
  2 MiB per file). Cue-sidecar counts refer to files, not unique cues or catalog tracks.
  A verified sidecar may have no link to a track in either catalog.
  A missing sidecar or an incomplete scan cannot rule out cues.
  An empty catalog cue table can coexist with cues in analysis files.
  Recordbox can inspect sidecars linked to classic tracks. Workbench
  counts files independently, so its count cannot identify a track's cues.
  When a folder holds both a DAT and its EXT, Workbench also checks the EXT's
  sub-millisecond beat table (`PQT2`, revisions `0x01000002` and `0x02000002`)
  against the DAT's raw beat records: count, first and last records, checksum
  and any bar start stored in bytes 48–51 (rekordbox leaves them at zero). The
  report counts tables that match, tables that rekordbox cleared after a grid
  edit, and tables that disagree. A table that
  disagrees no longer describes its grid. Only files read within the scan's
  budget are paired.
- **OneLibrary** has its own inspection status. Older helpers and builds
  without the optional `onelibrary` feature identify `exportLibrary.db` by
  filename only. A helper built with that feature also tries to open the
  catalog read-only. A successful inspection shows separate track and
  playlist totals. Check the warnings for empty catalogs, missing track
  files and rejected paths. An inaccessible file or failed read is shown
  as a failed inspection. No check compares the two catalogs or verifies
  playback. A OneLibrary-only export can pass this inspection while the
  classic check reports a missing catalog.
- Download the versioned JSON when useful. It retains prolink schema 1 and adds
  Workbench’s `deck_compatibility` and `file_evidence` keys. An older helper does
  not need an update to use them. `tracks` and `playlists` count classic
  records. The optional `one_library_tracks` and `one_library_playlists`
  counts are meaningful only when `one_library_inspected` is true.
  Workbench keeps `one_library_unsafe_path` warnings and discards any
  rejected path included by older helpers. Other findings may still
  include export-relative track filenames. Review before sharing.
  Workbench doesn't persist the report as a library or modify existing exports.

## Compare Workbench and Recordbox offline

The Workbench Linux unit job checks out five Recordbox source files at
the fixture's pinned revision. To repeat its comparison with a local
checkout, set the following variables in a development environment
with a Rust compiler.

```sh
export LIBRARY_WORKBENCH_RECORDBOX_CHECKOUT=/path/to/recordbox
export LIBRARY_WORKBENCH_RECORDBOX_RUSTC=rustc
python -m unittest test_usb_deck_fixture -v
```

The test verifies each source file's SHA-256 after normalizing line
endings. It stages Recordbox's `Readiness::check`, its cue checks and
the relevant path and ANLZ functions in a temporary directory.
`test_fixtures/recordbox_readiness.rs` supplies decoded classic tracks,
optional OneLibrary reader results, ASCII path comparison and error
adapters. It reports fields directly without serialization. No Cargo
download or running installation of Recordbox is needed.

Both implementations check the same model rows and catalog scenarios.
Separate synthetic files test linked, missing, empty, mismatched and
damaged cue evidence. In particular a file pointing to a different
track can contain real cue entries while the selected track's cues
remain unknown. The test covers the readiness decisions at the pinned
revision. It does not exercise DeviceSQL decoding, the optional database
reader, Unicode normalization, or physical decks.

When the Recordbox lists change, the comparison prints the new lists
and digest. Review the model sources, update the fixture rows and
`usb_export_evidence.py`, and keep the guide current. Review any changed
Rust functions before updating `source_sha256_lf`, the pinned commit
in the fixture and the matching checkout in
`.github/workflows/check-and-package.yml`. Update the model digest
only if the model lists change (#246).

## Check on the target deck before a set

Use the export format supported by the deck. Start with a known-good stereo
PCM WAV (16-bit, 44.1 kHz). On the deck, verify it appears in the playlist,
then load, play, and seek it. Repeat with representative tracks from the set
and record the player model, firmware, and first failing step. A file extension
alone does not identify the codec (for example, `.m4a` can contain AAC or ALAC).
Consult the player's [format and error guide](https://downloads.support.alphatheta.com/manuals/dj-players/CDJ-3000X/html/en/000_CDJ-3000X_IM_01_EN_DRI1956-A_en/Additional_information/Additional_information.htm);
the linked CDJ-3000X guide is a model-specific example. Workbench does not
confirm deck browsing, loading, playback, or seeking.

prolink remains a separate GPL-3.0-only program. Workbench does not distribute
or link it; the integration consumes its public, local CLI report.

# Check a USB export with prolink

Open **Exports → USB export integrity** in Library Workbench. You can also
jump straight there from **Workflow map → Verification** or
**Library Lab → Checks**. The check runs the same standalone `doctor` command used by Recordbox. Select the root of a
stable local USB export (the folder containing `PIONEER`), not your desktop
`master.db` or a backup ZIP. No Workbench session or imported library is
required. Leave files unchanged while checking. The tool does not rewrite
media or connect to CDJs and has no automatic launch or install.

## Set up the optional helper

Obtain a trusted [fantuz/prolink](https://github.com/fantuz/prolink) build
supporting `doctor --json` schema version 1. When using a release ZIP, verify
that ZIP using the release's checksum. Extract the binary to a directory you
control **outside** the export. Windows normally uses `prolink-offline.exe`;
macOS/Linux use `prolink`. Older builds without `doctor` won't work.

Configure the absolute path to the extracted executable and the SHA-256 of
that **executable**, not its ZIP. Keep the executable and its directory under
your control; don't run a helper obtained from an untrusted device. Start
Workbench from the same terminal so it inherits both settings:

```sh
export LIBRARY_WORKBENCH_PROLINK="/absolute/path/to/prolink"
# Set this from the executable after verifying its trusted source.
export LIBRARY_WORKBENCH_PROLINK_SHA256="paste-the-64-character-executable-digest"
./start.sh
```

On Linux use `sha256sum "$LIBRARY_WORKBENCH_PROLINK"` to obtain the binary
digest after verifying the source; on macOS use
`shasum -a 256 "$LIBRARY_WORKBENCH_PROLINK"`.

Windows PowerShell example, after verifying the source:

```powershell
$env:LIBRARY_WORKBENCH_PROLINK = 'C:\Tools\prolink-offline.exe'
$env:LIBRARY_WORKBENCH_PROLINK_SHA256 = (Get-FileHash -Algorithm SHA256 -LiteralPath $env:LIBRARY_WORKBENCH_PROLINK).Hash
# Launch your installed Library Workbench executable from this same PowerShell window.
```

For a packaged application, start its executable directly from that terminal;
an existing graphical session won't pick up updated variables. Restart after
changing helpers or hashes. The browser can provide only the USB path and the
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
  The classic CDJ-3000 is not the CDJ-3000X. Unlisted devices or firmware
  revisions are not qualified. An unreadable classic catalog is not reported
  as ready just because its name exists. Neither check tests USB formatting,
  audio decoding, player firmware, or physical playback.
- Optional **Validate ANLZ file framing** checks referenced classic analysis
  containers using the helper's budget. Workbench also looks for recognized
  cue entries in standard ANLZ files under `PIONEER/USBANLZ` on the same USB
  volume, using its existing read-only analysis reader. The scan skips links
  and other volumes and has separate directory, time, and read caps (20,000
  entries, a 10-second budget checked between entries, and 64 MiB total;
  2 MiB per file). Cue-sidecar counts refer to files, not unique cues or catalog tracks.
  A verified sidecar may not be linked to a track in either catalog; no
  entries found or an incomplete scan is not proof that the set has no cues.
- **OneLibrary detected** means `exportLibrary.db` was found by filename. It
  wasn't opened or compared with classic data, and a valid classic report is
  not proof the OneLibrary playlists match.
- Download the versioned JSON when useful. It retains prolink schema 1 and adds
  Workbench’s `deck_compatibility` and `file_evidence` keys. An older helper does
  not need an update to use them. The report can include export-relative
  track filenames; review before sharing. Workbench doesn't persist the report
  as a library or modify existing exports.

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

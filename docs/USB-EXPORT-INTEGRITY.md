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
- Optional **Validate ANLZ file framing** checks analysis containers using the
  helper's read budget. Neither mode tests audio decoding or player firmware.
- **OneLibrary detected** means `exportLibrary.db` was found by filename. It
  wasn't opened or compared with classic data, and a valid classic report is
  not proof the OneLibrary playlists match.
- Download the versioned JSON when useful. It can include export-relative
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

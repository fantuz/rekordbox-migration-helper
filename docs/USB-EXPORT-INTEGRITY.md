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
  errors. Broken playlist references and missing analysis can be warnings.
- Optional **Validate ANLZ file framing** checks analysis containers using the
  helper's read budget. Neither mode tests audio decoding or player firmware.
- **OneLibrary detected** means `exportLibrary.db` was found by filename. It
  wasn't opened or compared with classic data, and a valid classic report is
  not proof the OneLibrary playlists match.
- Download the versioned JSON when useful. It can include export-relative
  track filenames; review before sharing. Workbench doesn't persist the report
  as a library or modify existing exports.

prolink remains a separate GPL-3.0-only program. Workbench does not distribute
or link it; the integration consumes its public, local CLI report.

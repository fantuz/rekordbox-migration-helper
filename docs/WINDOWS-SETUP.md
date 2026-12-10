# Windows setup and upgrades

Download **Windows x64 installer** from the [GitHub release](https://github.com/fantuz/rekordbox-migration-helper/releases/latest), when available. Run Setup, then open **Library Workbench** from Start. Setup installs for the current Windows account. Python and dependencies are bundled. The setup executable and portable launcher are unsigned. Use the official validated download and follow your organization's software approval process if Windows blocks it.

## Verify before running

Download `SHA256SUMS` from the **same release** as the installer or portable ZIP. In PowerShell, from your download folder, set `$file` to the exact filename and compare the printed hash to the entry for that file:

```powershell
$file = 'REPLACE_WITH_EXACT_DOWNLOADED_FILENAME'
Get-FileHash -Algorithm SHA256 -LiteralPath $file
Select-String -LiteralPath .\SHA256SUMS -SimpleMatch -Pattern ('  ' + $file)
```

The 64 hexadecimal digits must match; their case does not matter. If the file is not listed or the digest differs, do not run or extract it. This checks the download against the release, not the publisher's Windows signature.

## Carry your work forward

1. In the running app, choose **Stop and clean up** before installing the update.
2. Install the new version. When Workbench starts with its existing data folder, its saved snapshots, reports and staged changes are available.
3. Open **Workflow map → Continue after an update** for **Saved sessions** and **Saved investigations**. Use the latter to review the effect of archiving entries or starting fresh. An archive in Workbench can be restored from the same workspace.

Setup does not move the workspace. Windows stores it under `%LOCALAPPDATA%\LibraryWorkbench` by default. If you use a custom location, launch with the same `LIBRARY_WORKBENCH_DATA_DIR` setting. A session that used temporary uploads may ask for the matching XML and ZIP again. If you need an independent backup, stop Workbench and copy its entire data folder. The copy can be restored to another disk, folder or account: start Workbench with `LIBRARY_WORKBENCH_DATA_DIR` set to it, and its saved sessions resume with their decisions. Sessions from linked originals still need those originals at their recorded locations, or **Reattach originals**. A release older than the one that last used the data folder may refuse it at start-up if the stored format has changed since; the message names the release that wrote it. Browser preferences and credentials have separate storage. See [workspace maintenance](WORKSPACE-MAINTENANCE.md) and [temporary files](TEMPORARY-FILES.md).

Remove the installed application in **Settings → Apps → Installed apps**. Uninstall keeps your Workbench data. Use Saved investigations to opt into cleanup. Portable copies you previously extracted are independent of Setup.

## Build and validation

GitHub compiles Setup with Inno Setup from the same native-tested Windows payload used for the portable ZIP. Setup puts each release's binaries in its own version folder so a new runtime never mixes with old files. Previous installed program files are retained until uninstall. The shortcut opens the version installed most recently.

The Windows runner qualifies the installer with disposable data. The release workflow checks the executable against its validation report and the portable archive checksum and includes it in `SHA256SUMS`. Installer sources live under `packaging/installers`. The shared artifact checks can accept other platforms' installers when their builders and tests are added.

# Compatibility and evidence

The [format-source catalogue](FORMAT-SOURCES.md) distinguishes the official shared XML reference, official migration guidance and community native-schema documentation. There is no separately claimed official v6/v7 native format specification. See also [migration preparation](MIGRATION.md) and [discovery, STEMS evidence and saved history](DISCOVERY-ASSETS-HISTORY.md).

The analyzer selects its reader using the file format and required schema columns. It does not guess an exact application release from a `master.db` filename. Optional user-supplied version information is labeled as such. Unsupported or incomplete schemas produce explicit messages and unavailable counters.

Rekordbox v5 used a legacy `.edb` desktop database. Version 6 introduced SQLCipher-encrypted SQLite `master.db`; version 7 retains this format family. Source analyzer detects native `.edb` and USB/device databases and reports their footprint; their track counts are unavailable. Library lab separately adds bounded classic device-catalog header checks and player-settings CRC checks. No native old-version record decoder or downgrade conversion is claimed.

For global statistics without converting a v5 library, select its standalone collection XML in Source analyzer. The adapter reads exported track counts, title, artist, BPM, duration, album, genre, year, format, playlists and any other supported tags that are present. Unknown/unexported values remain unknown. Quick export provides offline category tables. This is metadata-export support, not native `.edb` decoding. Authentic v5 samples remain needed for broader real-world validation. The fields follow the [official rekordbox XML specification](https://cdn.rekordbox.com/files/20200410160904/xml_format_list.pdf).

- [AlphaTheta: conversion from v5 to v6](https://rekordbox.com/en/support/faq/library-6/#faq-q60001)
- [AlphaTheta: v6 to v7 does not require conversion](https://rekordbox.com/en/support/faq/library-7/#faq-70923)
- [pyrekordbox: desktop database format](https://pyrekordbox.readthedocs.io/en/latest/formats/db6.html)
- [Official Cloud Library Sync guide](https://cdn.rekordbox.com/files/20251202174725/rekordbox7.2.8_cloud_library_sync_operation_guide_EN.pdf)

Real-world validation uses v7.2.19 backup data on Linux. The maintainer also reports a successful restore on Windows 11, recalling the rekordbox version approximately as 7.2.19. The restore route (native ZIP or XML) and detailed feature checklist were not specified, so this is user-reported evidence, not a certified compatibility result. Earlier-version behavior and changes across newer versions need genuine sample fixtures. Synthetic SQLCipher/WAL fixtures establish implementation properties, not historical-format compatibility. CI runtime checks establish packaged startup and analyzer behavior on their runners; they do not run the licensed rekordbox application or test cloud reconciliation.

Source analysis opens original database files only as byte streams for a private snapshot. Database queries and journal recovery operate on that copy. Source database/journal timestamps, sizes and identities must remain stable across capture and inspection. Automated tests compare source hashes as well. Folder scans inspect metadata without reading audio contents. Analysis-folder absence is scoped to the selected source folder and is not proof of missing music.

The [audio grid check](AUDIO-GRID-CHECK.md) compares heard beats with grids saved by rekordbox 6 and 7 in a desktop backup ZIP (PQTZ in the DAT, with the EXT's sub-millisecond table when it matches). It decodes any format FFmpeg can read through Workbench's player decoder. FFmpeg skips an MP3's encoder delay and header frame, which rekordbox counts, so a correct MP3 grid can read as 10 to 81 ms later; the result names that case. A grid outside the tracker's 70 to 180 BPM is compared at double or half its tempo. Its accuracy has been checked on generated click tracks only, not against rekordbox grids of real music.

The preparation workflow writes new copies. Native ZIP generation remains experimental, is gated to v7 inputs and requires an untouched-backup acknowledgement. It is not an in-place source-folder editor.

Native package CI currently exercises Ubuntu 22.04 (Linux portable), Windows x64, macOS 15 Intel and macOS 15 Apple Silicon (macOS 26 as the Apple Silicon retry runner). Source checks also run on Linux, Windows and both Mac architectures. The alternate Apple Silicon runner helps when the initial deployment cannot get a runner; all architecture and runtime gates remain required. Build manifests record the actual runner/runtime. These checks do not certify every older operating-system version.

The Mac apps need macOS 11 Big Sur or later on Apple silicon (arm64) and macOS 10.13 High Sierra or later on Intel (x86_64). The Homebrew cask asks for macOS 11 Big Sur or later on both. The build installs the NumPy wheels made for those versions instead of the newer ones pip would choose on the build runner, which need macOS 14. It writes the minimum to the app's `Info.plist` (`LSMinimumSystemVersion`), so Finder refuses to open the app on an older macOS rather than letting it quit. The build also reads the minimum macOS version recorded in every bundled binary and fails if any of them needs a newer macOS than the declared minimum. `BUILD-MANIFEST.json` records the declared minimum and the highest binary minimum. CI runs the apps only on the newer macOS versions above, so the minimum comes from the binaries, not from a test on those versions.

`packaging/python-runtimes.json` pins the exact CPython of each package. Windows, Mac Apple Silicon and Mac Intel bundle [CPython 3.13.17](https://www.python.org/downloads/release/python-31317/), the last 3.13 release with a Windows embeddable zip and a macOS installer. Linux builds 3.13.18 from source. The build scripts and the macOS `setup-python` rows read or are tested against that file, and a release refuses a package whose app measured another CPython (#216). Python's later 3.13 security releases are source-only, so Windows and macOS cannot get them while the app stays on 3.13; one version on every platform needs a move to 3.14.

Each package's smoke test reports, from inside the package, the CPython, OpenSSL and SQLite it loaded and the SQLCipher, SQLite and OpenSSL built into sqlcipher3, and `BUILD-MANIFEST.json` keeps them under `runtime_versions` (#217). A release checks them:

- Windows and both Mac packages must bundle OpenSSL 3.5.9 or a newer patch in the 3.5 LTS line. The Intel build also checks this before it bundles.
- The Linux package carries the build image's vendor-patched OpenSSL 1.1.1k (AlmaLinux 8). It is recorded and not held to the 3.5 line.
- SQLite may not fall below 3.50.4 and the SQLite inside SQLCipher below 3.51.1, the versions 1.9.0 shipped. These floors stop a regression; they do not mean those versions are free of known issues. SQLite 3.54.0 fixed ten CVEs, and sqlcipher3-wheels 0.5.7, the newest on PyPI, still bundles SQLite 3.51.1 and OpenSSL 3.6.0.

## Browser guidance

Use a currently maintained desktop browser: Chrome or Edge, Firefox (including
a supported ESR), or Safari on a supported macOS release. Older browsers may
open the workspace but are not qualified; the layout and audio controls may
depend on features those browsers lack. The packaged macOS application's
launch requirement above is not a guarantee about the browser available on
that macOS version.

**Minimum browser versions:** Chrome or Edge 105, Firefox 110 and Safari 16.0. The layout uses CSS container queries, which those versions introduced; the remaining script features (`AbortSignal.timeout`, ES2020 syntax) are older. Earlier versions are not supported, even if a page opens. (#215)

The browser matrix exercises Chromium, Firefox and Playwright WebKit on Linux.
[Playwright WebKit is not branded Safari](https://playwright.dev/docs/browsers#webkit),
and browser codec support depends on the operating system. This matrix
does not certify Safari, AVFoundation, autoplay rules or every media codec. No
macOS job runs a browser suite, so the player is not checked with Apple's media
stack. Each engine runs the interface and language suite (which includes the
audition, audition formats, waveform and playback hint checks), Dropbox, cloud
connections, USB integrity, issue fixes, track editor exit and Library history.
Only Chromium runs `packaging/check_workflow_integrity.py`, which launches
Chromium itself: saved edits against a stale second tab, restarts, Quick export
ZIP integrity, and the migration readiness, format insights, STEMS workflows
and grid nudge checks, including the only blob ZIP download. Firefox and WebKit
do not run those. (#215) See [Track playback](TRACK-PLAYBACK.md) for decoder
fallbacks and when to use an external player.

## Device-format roadmap

Classic USB Device Library uses `export.pdb`. OneLibrary is the new name for Device Library Plus; AlphaTheta documents full compatibility between them. It is a device-export family separate from the desktop `datafile.edb` → `master.db` transition. Current detection does not imply record decoding or conversion. A future device reader/comparator needs genuine fixtures for both classic and OneLibrary exports, including USBs containing both formats.

The [Formats & STEMS inspector](FORMATS-AND-STEMS.md) recognizes classic catalog headers, checks known settings CRCs and reports OneLibrary filename evidence separately. Recordbox cache structure and ANLZ grids/cues have their own bounded checks. These results do not establish native STEMS preparedness, database record compatibility or physical playback.

- [AlphaTheta: relationship between OneLibrary and Device Library Plus](https://support.alphatheta.com/en-US/articles/51301232380185)
- [Official USB export guide](https://cdn.rekordbox.com/files/20251021171528/USB_export_guide_en_251007.pdf)

## More explicit legacy inspection

Discovery recognizes actual database filename casing and accepts a directly selected `master.db`, `datafile.edb` or `ExtData.edb`. If a case-sensitive folder has more than one differently cased master database, select the intended file explicitly. Automatic discovery avoids linked directories and bounds directory-name inspection. Legacy inspection reports companion-file presence and metadata; absence of the primary `datafile.edb` is explicit rather than a fabricated empty library.

The v5 XML reader accepts the documented discrete rating encodings (0, 51, 102, 153, 204, 255) and documented playlist key types. Invalid ratings remain unknown and unsupported key types remain unresolved. Source changes during the two XML passes abort the capture.

For native v5 conversion, use rekordbox's **File → Library → Import your library from ver.5 (or earlier)** workflow in a supported newer installation. After conversion the older and newer databases are independent; later edits do not synchronize between them. The helper does not manufacture that conversion. Real v5 and v6 fixtures are still needed; the shared v6/v7 format family is not an assertion of universal compatibility.

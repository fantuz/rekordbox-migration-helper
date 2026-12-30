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

The Mac apps need macOS 11 Big Sur or later on Apple silicon (arm64) and macOS 10.15 Catalina or later on Intel (x86_64). The Homebrew cask asks for macOS 11 Big Sur or later on both. The build installs the NumPy wheels made for those versions instead of the newer ones pip would choose on the build runner, which need macOS 14. It writes the minimum to the app's `Info.plist` (`LSMinimumSystemVersion`), so Finder refuses to open the app on an older macOS rather than letting it quit. The build also reads the minimum macOS version recorded in every bundled binary and fails if any of them needs a newer macOS than the declared minimum. `BUILD-MANIFEST.json` records the declared minimum and the highest binary minimum. CI runs the apps only on the newer macOS versions above, so the minimum comes from the binaries, not from a test on those versions.

The 1.12 build pins [CPython 3.14.11](https://www.python.org/downloads/release/python-31411/) for Windows, Mac Apple Silicon, Mac Intel and Linux. The four entries in `packaging/python-runtimes.json` must agree down to the patch release. The builders verify the Windows embeddable ZIP and Linux source archive against the published SHA-256 values. Tests check the Mac setup rows. A release is refused when any packaged app measures a different runtime (#216). Local source installations can still use Python 3.13. The interpreter and SQLCipher use separate libraries. Check their recorded versions independently.

Each package's smoke test reports, from inside the package, the CPython, OpenSSL and SQLite it loaded and the SQLCipher, SQLite and OpenSSL built into sqlcipher3, and `BUILD-MANIFEST.json` keeps them under `runtime_versions` (#217). A release checks them:

- Both CPython and SQLCipher must report OpenSSL 3.5.9 or a later patch in the [3.5 LTS series](https://openssl-library.org/roadmap/) on every platform. Missing measurements and older series block release. The Linux builder links the Python extensions against [OpenSSL 3.5.10](https://github.com/openssl/openssl/releases/tag/openssl-3.5.10) from verified source.
- The four native builds use [sqlcipher3 0.7.0](https://pypi.org/project/sqlcipher3/0.7.0/) for the same DB-API imports. The SQLite minimum is 3.55.0 for the encrypted database and 3.50.4 for the separate CPython sqlite3 module. The version checks do not establish that a dependency is free of known issues.
- Source installs still follow pyrekordbox 0.5.0’s declared dependency on sqlcipher3-wheels. That distribution includes OpenSSL 3.6.0. Use the native packages for the updated provider once their smoke tests pass. Never install both SQLCipher distributions in one Python environment.

The weekly published-package audit also checks the [Python.org release feed](https://www.python.org/api/v2/downloads/release/?is_published=true) for a newer stable patch in the pinned series. It reports a missing Windows embeddable ZIP or Linux source archive. This check never changes the pin. A runtime update still needs the new digests and a build on each platform.

## Browser guidance

Use a currently maintained desktop browser: Chrome or Edge, Firefox (including
a supported ESR), or Safari on a supported macOS release. Older browsers may
open the workspace but are not qualified; the layout and audio controls may
depend on features those browsers lack. The packaged macOS application's
launch requirement above is not a guarantee about the browser available on
that macOS version.

**Minimum browser versions** are Chrome or Edge 105, Firefox 110 and Safari 16.0. The interface uses CSS container queries. Earlier versions are unsupported even if a page opens. OneTagger uses an AbortController and a timer for timeouts. Its browser check disables `AbortSignal.timeout` before the page loads.

The browser matrix exercises Chromium, Firefox and Playwright WebKit on Linux.
Each runs the language, playback, Dropbox, cloud connections, USB integrity, track editor exit and Library history checks. All three also run `packaging/check_workflow_integrity.py` for stale tabs, restarts, Quick export ZIP integrity, migration readiness, format insights, STEMS workflows, OneTagger results and grid nudges.

After bundling, the existing Apple Silicon packaging job runs the audition, format, waveform and playback hint checks with Playwright WebKit on macOS. Its report is saved with the source-validation artifacts. This exercises the Mac port and does not certify Safari, every codec or every autoplay policy. See [Playwright’s WebKit guidance](https://playwright.dev/docs/browsers#webkit) and [Track playback](TRACK-PLAYBACK.md) for fallback options. (#215)

## Device-format roadmap

Classic USB Device Library uses `export.pdb`. OneLibrary is the new name for Device Library Plus; AlphaTheta documents full compatibility between them. It is a device-export family separate from the desktop `datafile.edb` → `master.db` transition. Current detection does not imply record decoding or conversion. A future device reader/comparator needs genuine fixtures for both classic and OneLibrary exports, including USBs containing both formats.

The [Formats & STEMS inspector](FORMATS-AND-STEMS.md) recognizes classic catalog headers, checks known settings CRCs and reports OneLibrary filename evidence separately. Recordbox cache structure and ANLZ grids/cues have their own bounded checks. These results do not establish native STEMS preparedness, database record compatibility or physical playback.

- [AlphaTheta: relationship between OneLibrary and Device Library Plus](https://support.alphatheta.com/en-US/articles/51301232380185)
- [Official USB export guide](https://cdn.rekordbox.com/files/20251021171528/USB_export_guide_en_251007.pdf)

## More explicit legacy inspection

Discovery recognizes actual database filename casing and accepts a directly selected `master.db`, `datafile.edb` or `ExtData.edb`. If a case-sensitive folder has more than one differently cased master database, select the intended file explicitly. Automatic discovery avoids linked directories and bounds directory-name inspection. Legacy inspection reports companion-file presence and metadata; absence of the primary `datafile.edb` is explicit rather than a fabricated empty library.

The v5 XML reader accepts the documented discrete rating encodings (0, 51, 102, 153, 204, 255) and documented playlist key types. Invalid ratings remain unknown and unsupported key types remain unresolved. Source changes during the two XML passes abort the capture.

For native v5 conversion, use rekordbox's **File → Library → Import your library from ver.5 (or earlier)** workflow in a supported newer installation. After conversion the older and newer databases are independent; later edits do not synchronize between them. The helper does not manufacture that conversion. Real v5 and v6 fixtures are still needed; the shared v6/v7 format family is not an assertion of universal compatibility.

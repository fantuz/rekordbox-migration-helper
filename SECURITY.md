# Security policy

Library Workbench is a local library-preparation utility. The maintained release line receives security fixes through reviewed updates; use the newest published release and retain your original backups. Older snapshots are not maintained indefinitely. Native rekordbox restoration compatibility is still experimental.

## Supported versions

| Version | Security maintenance |
| --- | --- |
| 1.12.x (latest release) / main | Maintained release line |
| Earlier release lines | Upgrade to the latest release for dependency fixes |

## Report a vulnerability privately

Use [GitHub private vulnerability reporting](https://github.com/fantuz/rekordbox-migration-helper/security/advisories/new). Private reporting is enabled for this repository. Do not post vulnerabilities, tokens, personal library databases, cloud account details or music files in public issues.

Include the affected version or commit, operating system, a clear description, expected impact and minimal reproduction steps. Use a small synthetic XML/ZIP example where possible. Describe any required real-world fixture before sharing it. This is a volunteer project; no guaranteed response or remediation deadline is promised.

Ordinary feature requests and non-sensitive bugs can use public issues. If you are unsure whether a report is sensitive, use the private channel first.

## Scope and trust boundaries

- The local server binds to loopback and uses an action token for state-changing requests. Do not expose it through a reverse proxy or public network.
- Every response forbids display inside a frame on another page (`frame-ancestors 'none'`, `X-Frame-Options: DENY`), forbids content-type sniffing and sends no referrer.
- Every response carries a strict Content-Security-Policy: pages run only the app's own script files (`script-src 'self'`), so an inline script or event handler hidden in a library value is refused, and plugins (`object-src 'none'`), other origins and a changed `<base>` are blocked. Images and media may also come from `data:` and `blob:` addresses that the page creates. The browser checks fail on any policy violation. The offline explorer export is a separate file with its own policy.
- On Linux and macOS the workspace folder is readable by your account only. A folder that already existed with wider permissions is narrowed at start-up; the files inside are not changed.
- Imported databases and XML/ZIP files are untrusted inputs. The source analyzer queries a private snapshot. Transformations write new copies, never the running rekordbox library.
- rekordbox stores a Cloud Library Sync credential in `agentRegistry`. The source analyzer and the health check read only the sync progress rows of that table by name, so the credential is never read into a report, snapshot or log. The private snapshot is a copy of the whole database file and still contains it; that copy lives in Workbench's marked temporary folders ([cleanup behavior](docs/TEMPORARY-FILES.md)).
- Offline HTML contains the selected metadata and, only when explicitly requested, recorded paths. It includes no credentials or native database. Check what you share; an HTML explorer is not encrypted.
- The explorer uses embedded/local assets and blocks network connections. Exported tag values are serialized as data and rendered as text.
- The optional check of audio against beat grids reaches the network only when you confirm the download of its model after reading the licence: three pinned files from raw.githubusercontent.com (CPJKU/madmom_models at a fixed revision). Each file must have its pinned size and SHA-256 before it is read, the model pickles are read with an allowlist of the class names they contain, redirects are refused, and only converted NumPy arrays are kept. Stored files are checked against their manifest before each use. The check reads verified local audio through FFmpeg as the player does, never opens online-only cloud files, and sends no audio or library data anywhere. Set `LIBRARY_WORKBENCH_BEAT_MODEL_DOWNLOAD=0` to turn the download off. See [Check audio against its beat grid](docs/AUDIO-GRID-CHECK.md).
- The experimental MusicBrainz pilot is disabled by default. Enabling it and confirming a sample sends selected public artist/title or ISRC queries to MusicBrainz. It sends no audio, file paths or credentials. Community scores remain separate from personal stars. Set `LIBRARY_WORKBENCH_MUSICBRAINZ=0` to force retrieval off; existing reports remain usable.
- The player bar can decode audio with an FFmpeg installed on the computer; Workbench does not bundle it. FFmpeg runs locally without a shell, on the file the preview verified (on Windows, by its path, checked again once FFmpeg has read it; see the guide for the remaining gap), with the demuxer forced by the file type and only the input protocol allowed, so a crafted file cannot make it open playlists, URLs or other files. It is looked for only in `WORKBENCH_FFMPEG`, in absolute `PATH` folders other than the folder Workbench was started from, and in the usual install folders. Its run time and the number of processes are bounded, and nothing is written to disk. Bugs in FFmpeg's own decoders are outside Workbench: keep FFmpeg updated, or point `WORKBENCH_FFMPEG` at an empty folder to turn decoding off. See [Decoding with FFmpeg](docs/TRACK-PLAYBACK.md#decoding-with-ffmpeg).
- Library lab snapshots, edit history and provider cache live in a separate local SQLite sidecar. Editing starts locked after application startup. Unlocked field changes affect generated copies only; they never write the source database or audio tags.
- Uploaded inputs and extracted native databases use marked per-run temporary directories. Acknowledged shutdown cancels workers before deleting those copies; reports, decisions and completed exports stay. Recovery cleans only marked, unlocked stale directories. Original paths and unmarked pre-existing data are excluded. See [cleanup behavior](docs/TEMPORARY-FILES.md).
- Source control, CI and release packaging exclude personal library inputs, music, snapshots and review state. Public CI uses synthetic fixtures.

## Build and release security

Project GitHub Actions are pinned by commit. Dependency audits, GitHub's existing default CodeQL setup and review checks supplement the regression and native package tests; they do not establish that software has no vulnerabilities. Build jobs use read permissions; only the final release job receives repository content write access. There is no `pull_request_target` workflow or automatic merge.

Manual releases validate the default-branch commit and every package before creating a release. Existing version tags and assets are never intentionally overwritten. `SHA256SUMS` helps detect download corruption. Windows releases lack an Authenticode signature.

Mac packages for 1.12.0 and ordinary development builds use ad-hoc signatures. For [Developer ID releases](docs/APPLE-SIGNING.md), only the approved signing jobs use Apple credentials in the protected `apple-signing` environment. When signing is enabled, publication requires both architectures to pass signing, Apple notarization, ticket validation and Gatekeeper assessment. [Check the signature](docs/MACOS-FIRST-LAUNCH.md) for your version before opening it. If an advertised notarized app fails verification, stop and report it privately.

See [repository protection guidance](docs/REPOSITORY-SECURITY.md) for recommended rulesets and settings.

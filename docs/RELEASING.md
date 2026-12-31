# Builds and releases from GitHub

## Native database provider

Build the Mac and Linux apps in fresh environments with `python packaging/native_dependencies.py`. The Windows cross-build applies the same selection after resolving Windows-specific dependency markers. The resolver downloads the complete dependency graph. Only pyrekordbox 0.5.0 may request the older sqlcipher3-wheels distribution, and the builder fails if that contract changes. The final wheel set replaces it with the checksum-pinned upstream sqlcipher3 0.7.0 wheel. Both provide the same import name.

The builder installs the selected wheel files together with dependency resolution disabled for this final local step. No upstream metadata is rewritten. As a result, a generic `pip check` in this build environment still reports the original pyrekordbox distribution requirement. The manifest records the override and actual package versions. Source installations keep their declared dependencies. To change the provider, review the imports, pinned hashes, notices and the native smoke results together.

Check the encrypted write and read on each platform, then compare both OpenSSL measurements in the archive manifests with the current support policy. The Linux toolchain cache also checks the newly built interpreter on restore. Run the release validator on all five archives before publication.

## Automatic development builds

Every pull request and push to `main` runs source tests and exercises the portable applications on Linux, Windows, Mac Intel and Mac Apple Silicon. Open the run under **Actions → Check and package** and scroll to **Artifacts**, or follow the download link in the final check summary.

Platforms run independently. On macOS, each architecture uses one runner for the native build, packaged startup, source suite and source startup check. The source diagnostics and validated portable app remain separate downloads. Each browser worker installs Playwright once and runs the language suite alongside its connector and workflow checks, with separate logs in the language validation artifact. The final required check verifies the five archives and Windows installer after every source, browser and native package check passes. The primary native Mac runners use macOS 15 for Apple Silicon and Intel. The second attempt uses macOS 26 for Apple Silicon. Each job logs the actual OS and architecture, and the package records the tested OS.

| Download | Artifact |
| --- | --- |
| Windows x64 portable | `windows-x64-portable` |
| Windows x64 Setup | `windows-x64-installer` |
| Mac Apple Silicon | `macos-arm64-portable` |
| Mac Intel | `macos-x86_64-portable` |
| Linux x86-64 portable | `linux-x86_64-portable` |
| Linux source | `linux-source` |

GitHub wraps each artifact in an outer ZIP; extract it to find the actual application archive. The intermediate `windows-portable-assembly` has not passed the native Windows executable check; use `windows-x64-portable`. Development artifacts expire after 14 days. GitHub release assets are retained separately. **Check and package → Run workflow** also builds a selected ref without publishing.

Archive filenames contain the version and architecture without a `-preview` suffix, for example `Library-Workbench-0.4.6-windows-x64.zip` and `Library-Workbench-0.4.6-macos-arm64.zip`. The release channel is separate: alpha/beta/rc versions still publish as prereleases.

The README download buttons always open the latest stable release's **Downloads** table. That table is generated for each release with links to its versioned downloads, so no README version edit is needed. Existing published releases keep their original names.

## macOS bundle and Homebrew

The native build installs the NumPy wheel for the oldest supported macOS, then fails if any bundled binary needs a newer macOS than the declared minimum (11.0 for Apple Silicon, 10.15 for Intel). It checks the app, writes the final bundle resources and the minimum in `Info.plist`, then seals the app with an ad-hoc signature. GitHub verifies the extracted bundle and opens the app through macOS Launch Services. It checks that Workbench serves its local page, stops it, then verifies the seal again. Each native job also installs its exact built ZIP through Homebrew in a temporary app directory. It starts the installed executable, checks its external workspace and local page, stops it cleanly, and checks the seal again. macOS applies its own first-launch policy when Finder opens a downloaded app. Each ZIP includes `MACOS-BUNDLE-IDENTITY.json` alongside the app. The release combines the CDHash and SHA-256 of each signed executable, the archive hash, and the macOS build version in `MACOS-CODE-SIGNATURES.json`.

For [Developer ID signing and notarization](APPLE-SIGNING.md), first run the protected pilot on both architectures. Enable the repository variable `WORKBENCH_MACOS_DEVELOPER_ID` only after verifying that pilot. The release workflow then requires approval for `apple-signing` and checks both signed apps before publication. Ordinary development packages keep their ad-hoc signatures. The 1.12.0 release remains unchanged.

macOS may still ask users to approve the app after a browser download. For Finder installation, signature verification and macOS alerts, see the [macOS first-launch guide](MACOS-FIRST-LAUNCH.md).

The repository also serves as a Homebrew tap. Use the fully qualified cask name.

```bash
brew tap fantuz/library-workbench https://github.com/fantuz/rekordbox-migration-helper.git
brew install --cask fantuz/library-workbench/library-workbench
```

Homebrew selects the Apple Silicon or Intel archive and verifies its pinned SHA-256. The cask starts at the published 1.3.16 release. Each subsequent release carries a generated `library-workbench.rb` with the version and both validated ZIP digests. For Developer ID releases, compare those hashes with the final ZIPs containing the stapled apps. After reviewing that release, update `Casks/library-workbench.rb` from the generated asset and verify the published downloads on both architectures. Users can then run `brew update` and `brew upgrade --cask fantuz/library-workbench/library-workbench`. Uninstalling the cask leaves the saved Workbench workspace in Application Support.

## Release from a reviewed version bump

Treat each release as a reviewed source milestone, not merely a version override.

1. Confirm the previous stable tag, the intended `main` commit, and that the target release and tag do not already exist. A single PR can include the features and the version bump.
2. In the release PR, set the root `VERSION` file to the target version. Move completed entries under **Unreleased** into one nonempty `## <version> — YYYY-MM-DD` section in `CHANGELOG.md`. Explain what users can do, where to find it and any relevant compatibility or evidence limits. Preserve `Unreleased` for new development and keep previously released features in their historical sections. The release renderer supplies the download table, installation and compatibility notes, source link, checksums and full commit history.
3. **Check and package** validates the dated notes alongside the source, browser and native-package tests. For an optional local notes check, run `python packaging/prepare_release.py --check-notes`. Merge after these checks and the security checks pass.
4. After merging, **Release merged version** automatically follows the successful main-push **Check and package** run. It requires an increasing `VERSION` change against the merge's first parent, a dated non-empty changelog section, all validated artifacts, and successful **Security checks** and CodeQL analysis for the same source commit.
5. Keep `main` at that commit until the release run starts from it. The trigger starts **Create release** with the version and expected source SHA. The workflow reuses the exact validated main build. When Developer ID is enabled, review the release commit and approve the signing deployment. The workflow repeats the dependency audit and verifies all final archives before creating the tag and release. Stable versions publish as latest and alpha/beta/rc versions remain prereleases.
6. Verify that `v<version>` points to the validated commit, that the release is the latest stable, and that all five archives, the Windows installer, `SHA256SUMS`, `COMMIT-LOG.txt`, the macOS identities, the Homebrew cask and release notes are present. Do not consider a release published merely because a development run passed.

An explicit release version override is for exceptional releases and requires its own reviewed changelog section on `main`. The usual release starts with a change to `VERSION` on `main`. The release workflow generates the GitHub release body from the changelog and protects existing tags.

## Automatic trigger and recovery

The trigger runs only after a successful **push to main** package build in this repository. Pull requests, forks, manual development builds, failed/cancelled builds, ordinary commits without a version change, and initial commits do not publish. It uses the repository's short-lived `GITHUB_TOKEN` with `actions: write` only in the dispatcher job; no personal access token or additional secret is needed. GitHub permits [workflow dispatches made with GITHUB_TOKEN](https://docs.github.com/en/actions/how-tos/write-workflows/choose-when-workflows-run/trigger-a-workflow) to start the release workflow.

The source SHA is checked before dispatch and when the release run starts. If `main` advances before either check, automatic publication stops. After the release run starts on the intended SHA, its build and publication stay pinned to that SHA. Automatic publication requires already validated artifacts and cannot silently fall back to an unvalidated build. The dispatcher waits up to about ten minutes for the same commit's security and CodeQL runs; failed or missing validation stops publication. The current native CodeQL setup is identified by its `dynamic/github-code-scanning/codeql` workflow path; update the trigger if that setup is replaced.

Existing releases or tags are never overwritten. Serialized trigger runs and an active-release check avoid duplicate dispatches; tag creation remains atomic if a manual release races automation. Rerun a failed trigger after transient/API errors or delayed security checks are resolved. If the branch moved or artifacts expired, inspect the new main commit and use the manual workflow below. If publication stopped after creating the tag and before creating a release, rerun the failed **Create release** job. It verifies that the existing tag still points to the checked commit before using it. A release draft already created by a previous attempt requires review in **Releases**.

## Manual release and recovery without a shell

Open **Actions → Create release → Run workflow**. Select **main**, enter a version such as `0.4.5` or `0.4.6-rc.1` (blank uses `VERSION`), and choose (leave **Expected source SHA** blank and **Require already validated packages** unchecked for the usual manual path):

- **Publish when complete:** leave unchecked for a draft, or check to publish after every check passes.
- **Preview / prerelease:** check to publish an optional preview. Plain versions publish as stable/latest by default. Versions containing `-alpha`, `-beta` or `-rc` are always prereleases.

Click **Run workflow**. The workflow audits dependencies and looks for a successful **Check and package** main-push run for the exact source commit and package version. When every required artifact is still available, it reuses that already validated set. Otherwise it builds the selected default-branch commit, runs the complete source checks and exercises the actual Windows/Mac/Linux packaged applications. Developer ID releases require [protected signing approval](APPLE-SIGNING.md) for both paths, including draft releases. The form needs no signing values, local tag, push or personal access token.

The workflow attaches five archives, the Windows installer, `SHA256SUMS`, `COMMIT-LOG.txt`, `MACOS-CODE-SIGNATURES.json` and `library-workbench.rb`. The download table links directly to the release files and gives a short start instruction for each platform. The matching section of [CHANGELOG.md](../CHANGELOG.md), installation instructions, compatibility limits and source commit populate the release notes. A collapsed list links commits in order, oldest first. When the release body approaches GitHub’s size limit, it lists only the most recent commits that fit. The text attachment always preserves all reachable commits, including merged branches, with authors, dates and complete messages. A comparison link shows changes since the previous stable release. A complete history checkout is required, so a shallow checkout stops publication instead of producing a partial log.

For draft mode, open **Releases**, inspect the completed draft and click **Publish release**. The workflow summary links to it. Use this Actions form when creating a new release from the website; a hand-written release entry does not run the packaging workflow.

The entered version is embedded in package manifests and the source archive's `VERSION`; the form does not change `VERSION` on `main`. Update `VERSION` and the changelog in a reviewed PR for the next development baseline. Existing tags or releases are rejected before rebuilding, and never overwritten. A draft is used internally until all uploads finish, so incomplete uploads are not advertised as a complete public release. A failed publication can leave a draft/tag for inspection; use a new version or clean up that failed draft through GitHub before retrying.

## Automatic version-tag releases

Like entropy-service, pushing a canonical tag such as `v0.4.6` or `v0.4.6-rc.1` automatically runs the complete release chain and publishes after it passes. Plain versions become the latest stable release; `-alpha`, `-beta` and `-rc` versions remain previews. Both lightweight and annotated tags work. The tag determines the package version and must resolve to the checked commit, already merged into the default branch. An unrelated branch, moved/deleted tag, duplicate release or API validation failure stops publication.

Tag builds reuse the triggering tag; web releases create a new tag atomically after validation. A tag created by the web workflow's `GITHUB_TOKEN` does not trigger a second build: that same run has already built and validated the packages. See [GitHub token event behavior](https://docs.github.com/en/actions/concepts/security/github_token).

Development runs can cancel superseded development work; a newer push does not cancel release packaging. Different version releases have separate concurrency groups. The checked source commit is fixed for the run, even if `main` advances. Packages come from the current build or one fully successful main-push run with the exact source commit and matching `VERSION`. Pull-request builds, forks, other branches, incomplete runs, expired artifacts and version overrides cannot supply reused release assets. Publication always repeats the checks for matching versions, source commits, native runtime evidence and source/archive hashes. The runtime evidence includes the CPython each package ran, which must equal its pin in `packaging/python-runtimes.json`, and the OpenSSL, SQLite and SQLCipher versions the package measured, which must meet the floors in [Compatibility](COMPATIBILITY.md) (#216, #217). Each package must also carry the licence texts its `licenses/INDEX.json` lists, including SQLCipher's and OpenSSL's, and on Linux and macOS a text for every distribution its manifest records (#218). Reuse never skips the fresh dependency audit. A missing artifact during download stops publication; rerun after its expiry to select a fresh build.

Do not copy entropy-service's tag-creation restrictions unchanged: those can block `GITHUB_TOKEN` from creating a web release tag. The recommended [tag ruleset](version-tags-ruleset.json) protects existing tags against deletion/rewriting while allowing new tags.

No release is published by a pull request. Source and package tests use synthetic fixtures; private libraries, audio and working databases are excluded. Native rekordbox Restore Library compatibility still requires a real-instance check.

## Pinned Linux runtime cache

Linux native builds can restore the shared CPython runtime before assembling the application. The cache key includes the build script and the actual inputs used in the pinned manylinux image, including the Python source checksum, compiler, architecture and installed development-package versions. A change to a build dependency therefore selects a new cache entry. Each restore checks the archive digest and build context, then starts the interpreter and imports its compression, TLS, SQLite and shared-library modules. A failed check triggers a build from the pinned source. Only successful trusted `main` builds can save runtime checkpoints. Pull requests can read them.

The job installs application dependencies after runtime validation and checks the Linux application inside the container and on the host. Release publication reuses the validated packages from the `main` build for the exact release commit and version.

Performance measurements and duplicate-query cache rules are documented in [PERFORMANCE.md](PERFORMANCE.md).

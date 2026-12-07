# Open Library Workbench on macOS

The ZIP contains the app and its Python runtime. Library Workbench opens in your default browser and saves work under `~/Library/Application Support/LibraryWorkbench`. The bundle has an ad-hoc signature and ships without Apple notarization.

## Download and open

1. In **Apple menu → About This Mac**, check whether your Mac has an Apple silicon chip or an Intel processor. Choose **arm64** for Apple silicon or **x86_64** for Intel. The arm64 app needs macOS 11 Big Sur or later and the x86_64 app needs macOS 10.13 High Sierra or later. Download the ZIP and `SHA256SUMS` from the [same Workbench release](https://github.com/fantuz/rekordbox-migration-helper/releases).
2. In Terminal, type `shasum -a 256` followed by a space. Drag the ZIP from Finder into Terminal and press Return. Compare the result with the hash next to that exact ZIP filename in `SHA256SUMS`. If they differ, download a fresh copy before opening the app.
3. Double-click the verified ZIP in Finder, move **Library Workbench.app** to **Applications**, and open it. The app opens a local page in your default browser.

## If the app does not start

On a macOS version older than the minimum, Finder says that the app needs a newer version of macOS and does not open it. If the app opens but cannot start, an alert shows the reason and the data folder. The details are usually in `application.log` in that folder. Include the alert text when you report the problem.

## If macOS cannot verify the developer

If macOS says it cannot verify the developer or check the app for malicious software, close the alert. If you trust the verified download, go to **System Settings → Privacy & Security**. Select **Open Anyway** for Library Workbench if macOS offers it, then confirm. On a managed Mac, your administrator may control app approval. [Apple’s first-launch instructions](https://support.apple.com/en-us/102445)

## If macOS says the app is damaged

Check the ZIP hash, then extract a fresh copy in Finder. Move the app to **Applications** and run this check in Terminal.

```sh
/usr/bin/codesign --verify --deep --strict --verbose=2 "/Applications/Library Workbench.app"
```

A successful check verifies the bundle seal. macOS applies its launch policy separately. If the app starts once and fails later, stop Workbench from the browser footer if it is running, then check the seal again.

If the signature check fails or a freshly extracted, verified copy still reports damage, stop and report the problem. Include the Workbench version, macOS version, ZIP filename, extraction tool, exact alert and signature check output. Remove any personal paths from the output. [Open a Workbench issue](https://github.com/fantuz/rekordbox-migration-helper/issues/new)

If macOS says the app **will damage your computer**, stop and follow the alert. [Apple’s explanation of the alerts](https://support.apple.com/en-us/102445)

## Install with Homebrew

Homebrew downloads the same prebuilt app and checks its ZIP against the cask’s pinned hash. For the tap and upgrade commands, see the [Workbench Homebrew instructions](RELEASING.md#macos-bundle-and-homebrew).

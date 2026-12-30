# Open Library Workbench on macOS

The ZIP contains the app and its Python runtime. Library Workbench opens in your default browser and saves work under `~/Library/Application Support/LibraryWorkbench`.

Look at the release notes for your version. Packages with a **Developer ID Application** signature include Apple's notarization ticket in the app. The published 1.12.0 ZIPs and ordinary development builds have an ad-hoc signature without notarization. A browser download can still prompt you to confirm the first launch of a notarized app.

## Download and open

1. In **Apple menu → About This Mac**, check whether your Mac has an Apple silicon chip or an Intel processor. Choose **arm64** for Apple silicon or **x86_64** for Intel. The arm64 app needs macOS 11 Big Sur or later and the x86_64 app needs macOS 10.15 Catalina or later. Download the ZIP and `SHA256SUMS` from the [same Workbench release](https://github.com/fantuz/rekordbox-migration-helper/releases).
2. In Terminal, type `shasum -a 256` followed by a space. Drag the ZIP from Finder into Terminal and press Return. Compare the result with the hash next to that exact ZIP filename in `SHA256SUMS`. If they differ, download a fresh copy before opening the app.
3. Double-click the verified ZIP in Finder and move **Library Workbench.app** to **Applications**. Check the signature as described below, then open the app. It serves a local page in your default browser.

## Verify a Developer ID release

Run these commands in Terminal for a release advertised as notarized.

```sh
app="/Applications/Library Workbench.app"
/usr/bin/codesign --verify --deep --strict --verbose=2 "$app"
/usr/bin/codesign --display --verbose=4 "$app"
/usr/sbin/spctl --assess --type execute --verbose=4 "$app"
```

Look for a valid signature, `Identifier=org.fantuz.rekordbox-migration-helper`, `TeamIdentifier=Z5RR42UDV5` and a Gatekeeper result of `accepted` from `Notarized Developer ID`. Compare the `CDHash` with the entry for your architecture in the same release's `MACOS-CODE-SIGNATURES.json`. If you have Apple's developer tools, you can also check the attached ticket with `xcrun stapler validate "/Applications/Library Workbench.app"`.

If any of these checks fails for a notarized release, stop. Verify your download and contact the maintainer through [private reporting](../SECURITY.md). Leave macOS protections enabled.

## If the app does not start

On a macOS version older than the minimum, Finder says that the app needs a newer version of macOS and does not open it. If the app opens but cannot start, an alert shows the reason and the data folder. The details are usually in `application.log` in that folder. Include the alert text when you report the problem.

## If macOS cannot verify the developer

Close the alert and check whether a newer notarized release is available. For a **verified ad-hoc build only**, if you trust its source, follow [Apple’s first-launch instructions](https://support.apple.com/en-us/102445). On a managed Mac, your administrator may control app approval.

## If macOS says the app is damaged

Check the ZIP hash, then extract a fresh copy in Finder. Move the app to **Applications** and run this check in Terminal.

```sh
/usr/bin/codesign --verify --deep --strict --verbose=2 "/Applications/Library Workbench.app"
```

A successful check verifies the bundle seal. macOS applies its launch policy separately. If the app starts once and fails later, stop Workbench from the browser footer if it is running, then check the seal again.

If the signature check fails or a freshly extracted, verified copy still reports damage, stop and [report the problem privately](../SECURITY.md). Include the Workbench version, macOS version, ZIP filename, extraction tool, exact alert and signature check output. Remove any personal paths from the output.

If macOS says the app **will damage your computer**, stop and follow the alert. [Apple’s explanation of the alerts](https://support.apple.com/en-us/102445)

## Install with Homebrew

Homebrew downloads the same prebuilt app and checks its ZIP against the cask’s pinned hash. For the tap and upgrade commands, see the [Workbench Homebrew instructions](RELEASING.md#macos-bundle-and-homebrew).

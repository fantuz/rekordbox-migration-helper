# Sign and notarize Library Workbench for macOS

This guide is for release maintainers. To check an app you downloaded, use
[Open Library Workbench on macOS](MACOS-FIRST-LAUNCH.md).

The first step is a **pilot**. It signs the two Mac builds, submits them to
Apple and checks the results without publishing a release. GitHub's ordinary
pull-request and development builds keep their ad-hoc signatures and need no
Apple credentials. The existing 1.12.0 ZIPs and Homebrew checksums stay intact.

## Confirm the identity

Workbench uses the **Developer ID Application** certificate shared with
[Recordbox](https://github.com/fantuz/recordbox/blob/main/docs/APPLE-SIGNING.md)
and [ProLink](https://github.com/fantuz/prolink/blob/main/packaging/README.md).
Its own bundle identifier stays `org.fantuz.rekordbox-migration-helper`.

| Public certificate detail | Expected value |
| --- | --- |
| Team | `Z5RR42UDV5` |
| SHA-1 identity selector | `3E52B9AE43EB0D5294E29DB4118694FB7D99CB8B` |
| SHA-256 certificate fingerprint | `63416FCDCF2FA177AA346A85DDF8E0CA7B1090569EEE332D472C4EC0E5DFD633` |
| Expiry | 23 January 2028 |

Reuse the owner's matching password-protected export. Check the fingerprint
before uploading anything. The certificate signs the executable. A separate
[App Store Connect team key](https://developer.apple.com/help/app-store-connect/get-started/app-store-connect-api/)
authenticates the notarization request. Prefer a dedicated **Library Workbench
Notarization** key with the **Developer** role so it can be rotated independently.
Team keys can reach other apps on the team within their role. Keep the original
download in secure storage.

## Configure GitHub

1. In [Settings → Environments](https://github.com/fantuz/rekordbox-migration-helper/settings/environments),
   create or inspect `apple-signing`. Preserve existing entries. Set `fantuz` as
   a required reviewer. If **Prevent self-review** is on, arrange a different
   authorized reviewer for owner-dispatched runs. See
   [GitHub's environment controls](https://docs.github.com/en/actions/how-tos/deploy/configure-and-manage-deployments/manage-environments).
2. Choose **Selected branches and tags**. Add `main` as a branch and `v*` as
   a tag. For the initial pilot only, also allow the exact branch
   `codex/workbench-developer-id`. Check the rule types and remove any unintended
   broad access before populating the environment.
3. Add the seven **environment secrets** below privately. Check the names in
   GitHub. Keep private files, passwords and encoded values out of source,
   workflow inputs, logs, screenshots, chat and support reports.
4. Leave the repository variable `WORKBENCH_MACOS_DEVELOPER_ID` unset during
   the first pilot.

| Environment secret | Value |
| --- | --- |
| `APPLE_CERTIFICATE_P12` | Base64 of the binary `.p12` export containing the certificate and its private key |
| `APPLE_CERTIFICATE_PASSWORD` | ASCII export password for that file |
| `APPLE_SIGN_ID` | The 40-character SHA-1 selector above |
| `APPLE_TEAM_ID` | The 10-character team identifier above |
| `APPLE_API_ISSUER` | App Store Connect team issuer UUID |
| `APPLE_API_KEY_ID` | 10-character key ID for the selected team key |
| `APPLE_API_KEY_P8` | Matching downloaded `.p8` private key in PEM or Base64 |

The signing job imports the team key through a short-lived, owner-only
AES-256 encrypted disk image. It detaches the image after import and removes
the temporary keychain before running the packaged app. Ordinary macOS CI
checks this import with a throwaway key and Apple's offline validation option.

## Run the pilot

1. Review the branch diff, including every script that can access credentials.
   Record the approved commit SHA. Open [Check and package](https://github.com/fantuz/rekordbox-migration-helper/actions/workflows/check-and-package.yml),
   choose **Run workflow**, select `codex/workbench-developer-id`, leave the
   version blank and enable `macos_developer_id`. An authenticated CLI can
   dispatch the same test.

   ```sh
   gh workflow run check-and-package.yml --repo fantuz/rekordbox-migration-helper \
     --ref codex/workbench-developer-id -f macos_developer_id=true
   ```

2. Verify the run belongs to `fantuz/rekordbox-migration-helper`, was manually
   dispatched and has the reviewed SHA. In **Review deployments**, approve
   `apple-signing` for the intended run only. Check the revision again on retries.
3. Require success on **both** Apple Silicon and Intel. For each architecture,
   check the signed ZIP, Apple's `Accepted` status and submission ID, ticket
   stapling, Gatekeeper assessment and native launch. See Apple's
   [notarization guide](https://developer.apple.com/documentation/security/notarizing-macos-software-before-distribution).
4. Record the run URL, SHA, architectures and results in the PR. The apps in
   the original portable artifacts still have ad-hoc signatures. Use the signed
   outputs for any [manual checks](MACOS-FIRST-LAUNCH.md). If the head changes,
   repeat the pilot against the new revision.

## Enable release signing

After both native jobs and the remaining checks pass on the reviewed head,
remove the temporary branch policy. Confirm the `main` branch and `v*` tag
rules, reviewer and seven secrets remain in place. In
[Settings → Secrets and variables → Actions → Variables](https://github.com/fantuz/rekordbox-migration-helper/settings/variables/actions),
set the **repository variable** `WORKBENCH_MACOS_DEVELOPER_ID` to `true` and
read it back. The release workflow uses it before entering the environment.

Follow the [release process](RELEASING.md) with a fresh version. Each release
requires its own deployment review. Confirm the release source SHA and version
before approving. For each architecture, the signing job seals nested native
code and the app with the hardened runtime and secure timestamps, submits the
app for notarization, staples the ticket to the app and repackages it. Both
final ZIPs must pass verification before publication. Compare their digests
against `SHA256SUMS`, `MACOS-CODE-SIGNATURES.json` and the generated
`library-workbench.rb` before updating the tap.

## Resolve a failed run

Keep publication paused if an approval, matching certificate, Apple acceptance,
stapled ticket or native verification is missing. Inspect the failing job and
Apple's submission record privately. Retry a transient failure on the same
reviewed commit. For a code fix or certificate rotation, review the changed
pins and rerun a signed pilot. Keep the signing requirement in force while
investigating. Preserve existing tags, release assets and the last verified
tap, and [report any credential exposure privately](../SECURITY.md).

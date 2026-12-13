# Dropbox connector

The Dropbox connector checks saved library references against an authorized
Dropbox account. Checking existence is a metadata operation: it does not open
audio, request content downloads, change selective-sync settings or start a
folder resynchronization. [Google Drive](GOOGLE-DRIVE-CONNECTOR.md) has its own
connection and folder evidence; both can coexist through
[Cloud connections](CLOUD-CONNECTIONS.md).

## Connect an account

Open **Dropbox connector**, enter the public Dropbox **app key** and follow
**Connect Dropbox**. The page shows the callback URL that must be registered
for this installation. Workbench and the browser completing authorization must
run on the same computer; use the exact loopback address and port shown there.

Dropbox handles the sign-in, password, MFA or SSO and permission screen in the
browser. Workbench uses OAuth 2.0 Authorization Code with PKCE. It does not ask
for a Dropbox password or an app secret, and a running Dropbox desktop client
does not automatically authorize Workbench's API access.

Access tokens expire and are renewed through a refresh token. If a supported
operating-system credential store is available, **Remember connection** keeps
that refresh token there. Otherwise use a session-only connection and authorize
again after restarting Workbench. Tokens are not written to the library
sidecar, exported reports, source snapshots or application logs. Disconnect
removes the locally held authorization and requests its revocation at Dropbox.

### Register an app key

The project maintainer can register an app in the
[Dropbox developer console](https://www.dropbox.com/developers/apps). An
installation using its own developer app can supply that app's public key.

1. Create a scoped Dropbox API app with **Full Dropbox** access. App Folder
   access covers only a new application-owned folder and cannot inspect an
   existing DJ library elsewhere in the account.
2. Enable `account_info.read`, `files.metadata.read` and `files.content.read`.
   These permit identifying the account, checking metadata and reading an
   individually requested file. No cloud-write or deletion permission is
   requested. Content-read permission alone does not start downloads.
3. Register the exact callback URL displayed by Workbench, including its port
   and `/api/dropbox/callback` path. Enable public-client/PKCE authorization as
   required by Dropbox's console.
4. Copy the **app key**, not the app secret, into Workbench. Each user then
   authorizes their own account through Dropbox's browser screen.

Dropbox's development/production access rules still apply when distributing an
app to other users. See the [OAuth guide](https://developers.dropbox.com/oauth-guide)
and [developer guide](https://www.dropbox.com/developers/reference/developer-guide).

### Fix an invalid redirect URI

Before choosing **Connect Dropbox**, copy the callback URL displayed by
Workbench. Add that exact string to the app's **OAuth 2 / Redirect URIs** in
the Dropbox developer console and save the console setting. Workbench cannot
inspect that developer-console list or register the value on your behalf.

Match the complete address: `127.0.0.1` and `localhost` are different hosts;
the current Workbench port and `/api/dropbox/callback` path must match; an
extra trailing slash changes the URI. Recopy the value if Workbench starts on
another port, and make sure its app key belongs to the console app you edited.
Then start **Connect Dropbox** again. Do not substitute the Google callback
or a public cloud-preview address.

This console-registration step is specific to Dropbox's configured redirect
list. Google's Desktop OAuth loopback procedure is described in its separate
[setup guide](GOOGLE-DRIVE-CONNECTOR.md).

## Map the library folder

Use **Cloud connections** to select the saved collection, account arrangement
and Rekordbox synchronization method. Keep detected desktop roots as
candidates. In selected-file mode you can instead review an ordinary existing
download destination outside those roots, including when Dropbox desktop is
not installed. All-files mode retains the verified Dropbox desktop-root
requirement.

For a team account, review **Member home folder** and **Team root folder** in
the namespace choices. These use the signed-in account's reported home and
root identities. The first starts in the member's personal area; the second
starts at the team-space root. Choose the base containing the remote music
folder and verify the resulting relative paths in the preview. Some accounts
report the same identity for both choices, so they are not necessarily two
different locations. Choosing a namespace does not change team membership,
app access settings, callback registration or cloud permissions, and it does
not attach a folder automatically.

Choose the corresponding remote folder and preview complete relative-path
matches before attaching. If the captured paths use an old prefix, an explicit
recorded root can propose a source-scoped Audio folders mapping without
rewriting the snapshot or replacing a conflicting mapping. The remote path is
relative to the authorized account's selected namespace; team folders may use
a team root namespace rather than a member's home namespace. A team/customer
folder name or matching suffix alone does not establish that it is the same
folder.

Use the narrow folder that contains the selected music. Workbench checks the
current library path first, then uses XML or original-path evidence as a
fallback, with source-scoped audio-folder mappings when configured. An updated
current path takes precedence over a stale original path after relocation.
Invalid or ambiguous audio-folder mappings are held for review. References
outside the selected root remain unmapped. Workbench does not rewrite paths in
the captured library or infer an arbitrary cloud location from a filename.

### Match a member folder to the correct namespace

A team account's local member folder and the remote team root are different
bases. For example, these invented settings map the same music folder:

| Local folder on this computer | Namespace | Dropbox folder in the account |
| --- | --- | --- |
| `C:\Users\demo\Dropbox (Example team)\Alex Example` | Member home folder | Leave blank for that member's root |
| `C:\Users\demo\Dropbox (Example team)\Alex Example` | Team root folder | `/Alex Example`, if that is the account-reported member-home location |
| `C:\Users\demo\Dropbox (Example team)\Alex Example\rekordbox` | Member home folder | `/rekordbox` |

Use the location reported by the connected account rather than guessing from
the Windows username or team label. If the local folder is the member home
but the selected remote base is **Team root /**, a relative reference such as
`rekordbox/Example.mp3` can incorrectly target the team's root instead of the
member's area. The namespace hint offers **Use member home folder** where this
mismatch is recognized; it does not silently replace the mapping. Alternatively,
retain Team root and include the account-reported member-home path in the
remote folder.

After changing the namespace or either folder, choose **Verify folder mapping**
and then **Check remote files** again. Verification establishes the selected
folder's availability; the subsequent check evaluates the library's mapped file
paths. A verified broad root alone does not prove those paths are correct.

## Check existence without downloading

Choose a saved collection and start the explicit metadata check. Results apply
to the entire checked collection before filtering and pagination.

| Result | Meaning |
| --- | --- |
| Reachable | Dropbox returned file metadata at the mapped path in the authorized namespace. This does not establish audio identity or local access. |
| Not found | Dropbox did not find that mapped path in the checked namespace; this alone is not proof of deletion. |
| Unmapped | No verified selected-folder mapping applies to the recorded reference. |
| Unverified | A bounded metadata listing ended before this mapped path could be conclusively checked. |

### Separate mapping, remote presence and local checks

**Unmapped** means Workbench cannot construct a Dropbox path from the captured
reference and current mapping. It does not mean Dropbox denied a request for
that file. Expand **Path mapping details** in the row to compare the captured
current, original and XML paths, when available, with the recorded root, local
folder, remote folder and selected namespace. The values are selectable for
copying; unusually long paths are marked as shortened, and sensitive URI
details are omitted.

If a captured path still begins with an old drive or folder prefix, use that
evidence to configure the explicit recorded-root/Audio folders mapping to the
current local music folder. Verify the resulting relative path, save the folder
mapping and run **Check remote files** again. Do not infer a matching file from
its filename alone. A namespace mismatch is one possible mapping problem, not
an explanation for every unmapped reference.

**Unverified** is different: a mapped path was not conclusively covered by an
incomplete metadata listing. Narrow the checked folder and retry as described
below. A name Workbench can't read, such as a macOS `Icon\r` file, doesn't make
the listing incomplete, because it can't be one of the collection's paths; the
coverage names up to five of them ([Attach deliberately](CLOUD-CONNECTIONS.md#attach-deliberately)). **Unchecked** under local access means no local file inspection has
been performed; the remote check does not perform that scan. A captured
**Library size** can therefore be known while cloud size/presence is Unknown
and local access remains Unchecked. None of these combinations alone proves
access denial or lost audio.

New private snapshots retain an XML path when the source supplies it; older
captures may need a fresh matching capture to recover previously absent XML
evidence. Native-only libraries may have no independent XML reference. This
field is diagnostic evidence, not an extra path included in shared explorers.

For a changed Windows username or a mix of cloud-relative and older absolute
paths, use the explicit [recorded-prefix and Audio folders workflow](CLOUD-CONNECTIONS.md#old-windows-profiles-and-cloud-relative-references).
`contents_*` folders may hold the music itself. Do not discard them or assume a
fixed physical location from their name. The optional **Hide metadata sidecars**
display filter recognizes separate filename hints and leaves real contents
directories visible; see [display-filter limits](INTERFACE.md#compact-collection-navigation-and-charts).

The account, mapping and checked path determine the result. A wrong account,
renamed file or different team namespace can produce an unavailable path even
when another copy exists. Recheck after reconnecting, changing mappings or
moving cloud files. The API retains its `present` status for compatibility;
the interface calls this **Reachable**. Local access is checked separately.

Where the selected library captured a positive file size (native `FileSize`
or XML `Size`), results compare it with Dropbox's remote byte count. **Size
matches** is useful supporting evidence, while **Size differs** needs review.
Equal sizes do not establish identical contents. A missing or invalid captured
size stays **Size unknown**; Workbench does not open the audio to fill that gap.
These comparisons describe the saved metadata check, so recheck after a cloud
file changes. The account and selected collection remain part of its scope.

A failed authorization, permission or network request reports a failed check
and preserves earlier evidence with its original timestamp. It does not turn
unchecked paths into missing files.

An unsupported captured path is left unmapped without stopping the other
tracks. If a remote listing contains names that cannot be mapped safely, the
check keeps positive matches and leaves unseen paths unverified. Its summary
explains the partial result; selecting a narrower music folder can help.
Changing any folder-mapping input holds further checks and downloads until
the new mapping is verified. Restoring the verified values restores access to
the saved results.

The summary reports how many files and metadata pages were listed. A listing
can stop at a bounded entry/page limit. Positive path matches remain
**Reachable**, while paths not covered by that incomplete listing remain
**Unverified**, and the notification after **Check remote files** says the
check was partial and why. This is not an access-denied result
or evidence that those files were deleted. Verify a narrower folder containing
the Rekordbox music, then check again. Download remains unavailable for a row
whose remote metadata has not been confirmed.

The existing `files.metadata.read` permission already includes file paths and
byte sizes; checking a size needs no extra scope or content download.
`files.content.read` permits an individually approved download. Neither
permission proves a particular mapping or listing is complete, and enabling
cloud-write access would not resolve those issues.

## Download one file deliberately

Remote validation never calls the content-download endpoint. To fetch a file,
choose its individual download action and review the filename, destination and
size in the confirmation. Cancel or Escape leaves the file untouched. Approval
applies to that one current file and does not enable a download queue, bulk
hydration or a remembered blanket consent.

The connector writes an absent file only into the explicitly attached local
destination. Selected-file destinations can be outside the normal Dropbox
desktop folder. It does not replace an existing local file, write through a symbolic
link or turn an arbitrary filename into a destination. Failed or incomplete
transfers do not publish a partial final file. A changed mapping or remote
revision requires a new confirmation.

Parent folders must already exist locally as ordinary directories. Transfers
are limited to 8 GiB per file and need sufficient free space. A private staging
folder outside Dropbox must be on the same filesystem as the destination;
the filesystem must support atomic hard links. If these checks fail, use the
Dropbox client to make that one file available instead. Workbench verifies
both the advertised byte count and Dropbox content hash before publishing the
complete file, so interrupted transfers never appear in the sync folder.

Once Workbench verifies that the track is readable on disk, the cloud download
action becomes the normal Play button. The Dropbox badge in the location
column is provenance, not an indication that another download is needed.
Playback in a managed folder still uses the default media player under the
existing per-track consent rules. Returning after opening an online-only
placeholder rechecks that track for local availability.


If the filesystem already contains an online-only placeholder, use the
existing individual **Play** flow so the provider can hydrate that one file.
The connector does not overwrite a placeholder with a separate API transfer.
Dropbox itself controls how its desktop client handles newly local files;
Workbench does not change sync policy or promise that the client will perform
no additional metadata reconciliation.

After a successful download, Workbench refreshes that track's local File health
evidence and playback controls. Play becomes available when a fresh filesystem
check finds the ordinary local file; a completed transfer alone does not prove
that a sync client has kept it resident. The **Download this track** action
does not open a player. Native library references remain unchanged.

### Play a reachable track

File health and the Dropbox results offer **Play** for a remotely reachable,
downloadable track even when its local copy is absent. Choose Play and review
the **Download and play** confirmation, including destination and size evidence.
Approval covers only that track's download and subsequent opening in the
computer's default audio player. Cancel or Escape starts neither operation.

Workbench waits for the complete, size- and hash-verified file to be published
at the attached location, then rechecks the source, mapping and resident file
before opening it. Play also streams that one approved local file through the
Dropbox content-hash check again: metadata timestamps alone can miss rapid
same-size changes, especially on Windows. This extra local read applies only
to the approved download-and-play action; scans and browsing stay metadata-only.
The hash confirms the downloaded Dropbox revision, not the identity of the
original recording expected by the captured library. Changed or unavailable destinations prevent playback. A
player-launch failure leaves the completed download available for a retry.
This confirmation does not authorize a queue or another recording. Already
local files and online-only placeholders retain their existing individual
cloud-play confirmation flow.

![Single-track download and play confirmation using invented metadata](screenshots/dropbox-play-confirmation.png)

No additional Dropbox permission is needed for this workflow: the existing
`files.metadata.read` scope supplies path and size information, and
`files.content.read` permits the one approved transfer. Saving the result on
this computer uses local filesystem permissions, not a cloud-write scope.

## Validation limits

Automated checks use invented library records, synthetic provider responses and
temporary files. They check path boundaries, scope isolation, metadata-only
validation, single-file consent and transfer failure handling. They do not use
personal credentials, contact a live account or demonstrate the behavior of an
installed Windows/macOS Dropbox client. Live account, team-namespace and
selective-sync validation is still required before claiming those layouts are
fully verified.

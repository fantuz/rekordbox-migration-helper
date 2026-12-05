# Listen while reviewing

A small play button accompanies local track titles in DJ insight tables and their bubble/tonality drill-downs, the track editor, Library lab, MusicBrainz local matches, play history, playlist contents, collection lenses, session progression, duplicate sibling cards and media inventory. Chart candidate selections also have a local play button. Aggregate headings and remote recordings without a library match are not playable.

Select Play beside an accessible local track to audition it in Workbench. The player stays at the bottom as you navigate. It shows the title, artist, elapsed time, seek and volume controls. The transport icon switches between Play and Pause. The seek bar marks saved cue positions when the selected capture contains them. Older captures that saved only cue counts can be captured again to show positions. Starting another track replaces the current one. The bar stays visible while paused and closes when the track finishes or you close it.

The player shows loading until audio starts, and buffering if playback
needs more data. Workbench starts the waveform after playback begins. It
samples compatible PCM WAV and uncompressed AIFF files and can decode small, supported files in the
browser. Retry an expired preview from the bar. An unsupported format can be
opened in the default media player. The seek control is available when a waveform is unavailable. Only the active track is read for playback or its waveform.

### Formats in the player

What plays in the bar depends on the browser's own decoders. Workbench does not decode compressed audio itself.

| Format | Chrome and Edge | Firefox | Safari |
| --- | --- | --- | --- |
| MP3, AAC (.m4a), WAV, FLAC | plays | plays | plays |
| Uncompressed AIFF and AIFF-C | plays, sent as WAV | plays, sent as WAV (16-bit stereo checked) | plays, sent as WAV (16-bit stereo checked) |
| Apple Lossless (ALAC) in .m4a | named at once | named at once | plays |
| WMA | named at once | named at once | named at once |

Chrome, Edge and Firefox cannot decode AIFF. For an uncompressed AIFF or AIFF-C file (`NONE`, `twos`, `sowt` or `fl32`, 1 to 8 channels, up to 32 bits), Workbench sends the same samples to the browser as a WAV file, converting them while they are read. Seeking works as for a WAV file, and the waveform is sampled the same way. Chromium was checked with 8-, 16-, 24- and 32-bit integer, 32-bit float and six-channel files. The automated browser checks play a 16-bit stereo file in Chromium, Firefox and WebKit; other sample formats in Firefox and Safari are not checked. The file on disk is not changed and no converted copy is kept. Compressed AIFF-C, such as IMA ADPCM or µ-law, is sent unchanged: Safari may play it, and other browsers show the decode-failure message.

When you play an `.m4a` or `.wma` file, Workbench reads its container headers to find the codec. If the browser has no decoder for Apple Lossless or WMA, the bar says so before any audio is requested and keeps **Open in default media player** available. Any other file the browser cannot decode shows the general message after the browser tries it. Decoding such files in Workbench, for example with FFmpeg, is not part of this version.

Use **Open in player** to keep listening in your preferred external app or to open a format your browser cannot play. Windows uses the file's default association, macOS uses its desktop opener, and Linux uses `xdg-open`. Cloud-managed audio keeps its existing confirmation flow.

Visible buttons with recent evidence update as soon as they render. Workbench checks the other visible buttons in batches as they enter view. If files have moved or a disk was disconnected, reconnect it and run a File health scan or refresh file evidence. Availability is checked again on every click. Paths from a different computer must first be made accessible. Remote URLs, UNC paths, executables and relative paths are not launched; a mounted music volume can be used instead. Browsing from a remote computer cannot launch the server's media player.

Auditioning streams the verified file over the local Workbench connection and leaves library tags and audio files untouched. Workbench checks the selected local file again when opening it. Shared HTML and offline exports continue to work as metadata views.

## Cached local file evidence

The application saves bounded, path-digest-keyed observations in its **private** `workbench-sidecar.sqlite3`, never in Rekordbox's database. These observations are shared by play-button availability, File health,
captured duplicate review, and MusicBrainz previews. File References shows
observed size, check time, and basic file attributes alongside recorded
metadata. A recently resolved path is kept in application memory and shown
when you expand the observed size. Use **Check local file** to verify it again. No audio bytes are read or cached, and original paths are not stored in the evidence table. Multiple records referring to the same recorded paths reuse one observation. The status expires after 60 minutes for a readable file, 90 seconds for missing/inaccessible files, and five minutes for unverified evidence; the oldest observations are evicted after 100,000 entries. This lets a 40,000-track collection retain recent evidence across successive passes.

Four advisory states distinguish **Playable** (readable file with a supported audio extension; this does *not* verify successful decoding), **Missing** (file absent in an accessible parent directory), **Inaccessible** (present but denied or permission error), and **Unverified** (no usable local path, unmounted folder, foreign-platform path, unsupported type or inconclusive evidence). A readable recorded alternative takes precedence over an unavailable current path. A potentially disconnected drive is never classified as a confirmed missing recording.

In **Captured file references**, choose **Check local file** beside a track to refresh its status and update the shared cache. **Unverified** means Workbench could not confirm access. If the source drive is disconnected, reconnect it. If the folder moved, map the recorded location under **Audio folders** in File health, then check again. For collection-wide results, open **File health** and choose **Scan local files**.

The duplicate inspector shows per-record status, summary counts, a status filter and **Refresh file evidence** for reconnecting storage devices. Filtering only changes the view: it does not change review classifications or mark a track for removal. Playback launch **always revalidates** the path rather than trusting a cached observation. The availability API reports boolean `tracks`, `statuses`, `cached` hits, and the remaining browser reuse time in `fresh_for_ms`. The browser reuses a result for up to 60 seconds and never past the expiry of its SQLite observation. Returning focus to the application retains recent results. A File health scan replaces the browser result with the scan's new evidence, and saving audio folder mappings invalidates cached results. The explicit **Refresh file evidence** button always bypasses the cache. Remote browsers cannot invoke these local filesystem checks.


Tables containing a local playback control can show a sortable File status column from the same availability checks used for each play button. Header clicks sort the displayed rows. Open File health for collection-wide filtering and sorting. Playable means Workbench found a readable candidate. The browser or external player still needs to decode it.

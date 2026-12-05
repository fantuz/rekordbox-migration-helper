# Listen while reviewing

A small play button accompanies local track titles in DJ insight tables and their bubble/tonality drill-downs, the track editor, Library lab, MusicBrainz local matches, play history, playlist contents, collection lenses, session progression, duplicate sibling cards and media inventory. Chart candidate selections also have a local play button. Aggregate headings and remote recordings without a library match are not playable.

Select Play beside an accessible local track to audition it in Workbench. The player stays at the bottom as you navigate. It shows the title, artist, elapsed time, seek and volume controls. The transport icon switches between Play and Pause. Cue points are drawn on the waveform when the selected library contains their positions; see [Cue points on the waveform](#cue-points-on-the-waveform). Older captures that saved only cue counts can be captured again to show positions. Starting another track replaces the current one. The bar stays visible while paused and closes when the track finishes or you close it.

The player shows loading until audio starts, and buffering if playback
needs more data. Workbench starts the waveform after playback begins; see [Which files show a waveform](#which-files-show-a-waveform). Retry an expired preview from the bar. An unsupported format can be
opened in the default media player. The seek control is available when a waveform is unavailable. Only the active track is read for playback or its waveform.

### Which files show a waveform

| File | Waveform |
| --- | --- |
| Integer PCM WAV, uncompressed AIFF and AIFF-C | measured by Workbench, at any size |
| MP3 | at any size and length: decoded whole up to 12 MiB (12,582,912 bytes) and 10 minutes, sampled above that |
| FLAC, AAC (.m4a), Ogg, Opus, 32-bit float WAV and other formats the browser plays | up to 12 MiB and 10 minutes, decoded whole in the browser |
| Larger or longer files in those formats | none in this version |

Most FLAC files are larger than 12 MiB, so most FLAC tracks show no waveform.

A large or long MP3 is sampled. Workbench reads 120 short pieces of the file, 24 KiB each, spread evenly over the time of the track. It first reads 4 KiB at the start of the file. If the file starts with an ID3v2 tag, which can hold megabytes of artwork, Workbench skips it using the size written in the tag's first 10 bytes and reads 4 KiB at the first audio frame. Encoders write a table in that frame, the Xing, Info or VBRI header, that says where each part of the track lies in the file. A variable-bitrate MP3 spends few bytes on quiet passages, such as an intro or a breakdown, so Workbench uses the table to read each piece at its time and to place its level at that time; the waveform then lines up with the cues and the playhead. The table also gives the end of the audio, so tags after it are not read as audio. When the first frame has no table, Workbench takes the bytes to be spread evenly over the time, as in a constant-bitrate file, and reads the last 160 bytes of the file to leave out an APEv2 or ID3v1 tag at the end.

Each piece is decoded on its own and gives the level at its time; the bars between two pieces take the levels between them. The waveform therefore reads at most 2,957,472 bytes (2.8 MiB), whatever the size of the file: the 120 pieces, two reads of 4 KiB at the start and 160 bytes at the end, in at most 123 requests with at most three at a time. This comes on top of the audio the player streams. A piece holds about 0.6 seconds of a 320 kbps track and 3 seconds of a 64 kbps one, so the waveform shows the shape of the track, not every short break. A piece that cannot be decoded is left out and its neighbours fill the gap. Starting another track stops the reads at once.

On a 4-core test machine in Chromium, the waveform appeared 0.6 to 0.8 seconds after Play was pressed for a synthetic 5.5-minute 320 kbps MP3 of 12.6 MB, and 0.9 to 1.3 seconds for an 11-minute 64 kbps MP3 of 5.3 MB and for an 11-minute variable-bitrate MP3, over three runs, one of them while other tests used the processors. Each of these files has an ID3v2 tag and read 2,957,312 bytes for the waveform. The automated browser checks play the same files in Firefox and WebKit as well. They require a rising waveform, the same byte limit, and for the variable-bitrate file and a constant-bitrate file with 2 MiB of tags at its end, a waveform whose level steps up at half the width, where the level of the audio steps up. A FLAC file larger than 12 MiB must make no reads for the waveform and show the note below; a browser that cannot play FLAC skips that part.

When Workbench knows that a track has no waveform, the waveform row says **No waveform for this file**. If the track has cues, they sit on a dashed line across the middle of the row: a time scale, not a silent waveform. While the waveform is still being measured, the dashed line shows without the note.

### Formats in the player

What plays in the bar depends on the browser's own decoders. Workbench does not decode compressed audio itself.

| Format | Chrome and Edge | Firefox | Safari |
| --- | --- | --- | --- |
| MP3, AAC (.m4a), WAV, FLAC | plays | plays | plays |
| Uncompressed AIFF and AIFF-C | plays, sent as WAV | plays, sent as WAV | plays, sent as WAV |
| Apple Lossless (ALAC) in .m4a | named at once | named at once | plays |
| Other AIFF-C encodings (IMA ADPCM, µ-law…) | named at once | named at once | may play |
| WMA | named at once | named at once | named at once |

Chrome, Edge and Firefox cannot decode AIFF. For an uncompressed AIFF or AIFF-C file (`NONE`, `twos`, `sowt` or `fl32`, 1 to 8 channels, up to 32 bits), Workbench sends the same samples to the browser as a WAV file, converting them while they are read. Seeking works as for a WAV file, and the waveform is sampled the same way. The automated browser checks play, seek and draw the waveform of 8-, 16-, 24- and 32-bit integer, 32-bit float and six-channel files in Chromium, Firefox and WebKit, the engine of Safari. A six-channel file is sent as `WAVE_FORMAT_EXTENSIBLE` WAV, and the browser mixes it down to your speakers. The file on disk is not changed and no converted copy is kept. Other AIFF-C encodings, such as IMA ADPCM or µ-law, are not converted. Safari may play them. In a browser without an AIFF decoder, the bar says at once that this AIFF-C encoding cannot be played, without waiting for the browser to fail; WebKit on Linux, for one, neither plays such a file nor reports an error.

When you play an `.m4a`, `.wma` or AIFF file, Workbench reads its container headers to find the codec. If the browser has no decoder for Apple Lossless, WMA or AIFF (for an AIFF-C encoding that is not converted), the bar says so before any audio is requested and keeps **Open in default media player** available. Any other file the browser cannot decode shows the general message after the browser tries it. Decoding such files in Workbench, for example with FFmpeg, is not part of this version.

## Cue points on the waveform

The waveform above the seek bar shows the track's saved cues at their positions. For a track with cues, the waveform is 48 pixels tall, with hot cue flags in its top half and triangles in its bottom half; a track without cues keeps the smaller waveform of earlier versions. The waveform and the cues line up with the handle of the seek bar. Browsers draw their own seek handles in different sizes (16 pixels wide in Chromium, 20 in Firefox and in WebKit on Linux), so Workbench draws the handle itself, 16 pixels wide in every browser. The browser checks measure the handle on screen in Chromium, Firefox and WebKit: at each cue's time, the cue is within 1.5 pixels of the handle's centre, in the light and dark themes, right to left and in the narrow layout.

- A **hot cue** is a line across the waveform with its letter, A to H (or up to P for a library with 16 hot cues), on a flag at the top.
- A **memory cue** is a filled triangle on the bottom edge. A cue of a kind Workbench does not recognize is an outlined triangle.
- A **loop** is a shaded span from its start to its end, with its start marked as a hot or memory cue.

Hover over a cue to see its kind, letter, time, loop end and name in a tooltip. Screen readers announce the same details when a cue has keyboard focus; the tooltip does not appear on focus or touch. Click a cue to jump to it; playback keeps its current state. The cues form one stop in the Tab order: the arrow keys, **Home** and **End** move between them and **Enter** or **Space** jumps. While focus is anywhere in the player, **[** jumps to the previous cue and **]** to the next one. During playback, **[** pressed within a moment of passing a cue goes to the cue before it. The keys are ignored while you type in a text field, and on keyboard layouts that type another character on those keys the same physical keys work. Screen readers hear the cue times and hot cue letters with the seek bar.

Cue colours come from the `Red`, `Green` and `Blue` values of a collection XML. Cues read from a native library or an XML + ZIP workspace are drawn in the theme colour. Their stored colour value has not yet been checked against rekordbox, so Workbench does not show it; its XML export reads the same value as a packed red, green and blue number. Every cue has a black or white outline so it stays visible on the light and dark themes and over the waveform; the letter and shape tell cues apart, not the colour. With Windows contrast themes and other forced colours, every cue uses the system colours. Names are cut to 40 characters, with control and text-direction characters removed. Up to 64 cues per track are drawn.

Cues closer together than 24 pixels on the waveform are moved apart, so that each has its own place to click. A hot cue line stays at the cue's time and its flag moves to the side, joined to the line by a short bar. A memory cue or outlined triangle moves along the bottom edge, joined by a bar to a short tick at the cue's time. Hot cue flags and triangles are spread separately: each has its own half of the waveform, so a flag that moves never covers a triangle's place to click, even when a hot cue and a memory cue are at the same time. Flags move no further than they need to, keep their time order and stay inside the waveform: two hot cues half a second apart in a 10-minute track sit side by side, each with a whole 24 by 24 pixel target, even at phone width. The player bar leaves 16 pixels at each side of the window, so the target of a cue at the start or end of a track is not under a scrollbar drawn over the page, as Firefox draws it. When many cues are bunched together on a narrow player, there is not room for 24 pixels each: the flags are packed closer and can overlap in part, but each keeps a narrower part you can click, and the arrow keys, **[** and **]** reach every cue. Hovering over a cue does not bring it to the front, so the pointer can move on to a close neighbour.

A collection XML analysed by an earlier version stored only cue times and kinds: analyse the XML again to see letters, colours, names and loops. Without a waveform, the cues are drawn along a dashed line in the same place. The time scale runs left to right in every language.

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

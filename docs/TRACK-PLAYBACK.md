# Listen while reviewing

A small play button accompanies local track titles in DJ insight tables and their bubble/tonality drill-downs, the track editor, Library lab, MusicBrainz local matches, play history, playlist contents, collection lenses, session progression, duplicate sibling cards and media inventory. Chart candidate selections also have a local play button. Aggregate headings and remote recordings without a library match are not playable.

Select Play beside an accessible local track to audition it in Workbench. The player stays at the bottom as you navigate. It shows the title, artist, elapsed time, seek and volume controls. The transport icon switches between Play and Pause. Cue points are drawn on the waveform when the selected library contains their positions; see [Cue points on the waveform](#cue-points-on-the-waveform). Older captures that saved only cue counts can be captured again to show positions. Starting another track replaces the current one. The bar stays visible while paused and closes when the track finishes or you close it.

The player shows loading until audio starts, and buffering if playback
needs more data. Workbench starts the waveform after playback begins. It
samples compatible PCM WAV and uncompressed AIFF files and can decode small, supported files in the
browser. With FFmpeg installed, every file FFmpeg can read shows a waveform; see [Decoding with FFmpeg](#decoding-with-ffmpeg). Retry an expired preview from the bar. An unsupported format can be
opened in the default media player. The seek control is available when a waveform is unavailable. Only the active track is read for playback or its waveform.

### Formats in the player

What plays in the bar depends on the browser's own decoders and, when it is installed on the computer, on FFmpeg. Workbench does not bundle FFmpeg and does not decode compressed audio itself.

| Format | Chrome and Edge | Firefox | Safari | With FFmpeg installed |
| --- | --- | --- | --- | --- |
| MP3, AAC (.m4a), WAV, FLAC | plays | plays | plays | as without; a file the browser fails to decode is decoded by FFmpeg |
| Uncompressed AIFF and AIFF-C | plays, sent as WAV | plays, sent as WAV (16-bit stereo checked) | plays, sent as WAV (16-bit stereo checked) | as without |
| Apple Lossless (ALAC) in .m4a | named at once | named at once | plays | plays in every browser |
| Other AIFF-C encodings (IMA ADPCM, µ-law…) | named at once | named at once | may play | plays in every browser |
| WMA | named at once | named at once | named at once | plays in every browser |

Chrome, Edge and Firefox cannot decode AIFF. For an uncompressed AIFF or AIFF-C file (`NONE`, `twos`, `sowt` or `fl32`, 1 to 8 channels, up to 32 bits), Workbench sends the same samples to the browser as a WAV file, converting them while they are read. Seeking works as for a WAV file, and the waveform is sampled the same way. Chromium was checked with 8-, 16-, 24- and 32-bit integer, 32-bit float and six-channel files. The automated browser checks play a 16-bit stereo file in Chromium, Firefox and WebKit; other sample formats in Firefox and Safari are not checked. The file on disk is not changed and no converted copy is kept. Other AIFF-C encodings, such as IMA ADPCM or µ-law, are not converted by Workbench. Safari may play them. In a browser without an AIFF decoder and on a computer without FFmpeg, the bar says at once that this AIFF-C encoding cannot be played, without waiting for the browser to fail; WebKit on Linux, for one, neither plays such a file nor reports an error.

When you play an `.m4a`, `.wma` or AIFF file, Workbench reads its container headers to find the codec. If the browser has no decoder for Apple Lossless, WMA or AIFF (for an AIFF-C encoding that is not converted) and FFmpeg is not installed, the bar says so before any audio is requested and keeps **Open in default media player** available. Any other file the browser cannot decode shows the general message after the browser tries it.

### Decoding with FFmpeg

With [FFmpeg](https://ffmpeg.org/) installed on the computer, the player bar also plays Apple Lossless, WMA and compressed AIFF-C in browsers that cannot decode them:

- **At once** for Apple Lossless, WMA and an AIFF-C encoding that Workbench does not convert, when the browser has no decoder for it. Workbench asks FFmpeg's `ffprobe` about the file when you press Play; if FFmpeg cannot read it, the bar names the format as it does without FFmpeg.
- **As a retry** for any other file the browser fails to decode, for example AAC in a Firefox on Linux without the system's FFmpeg libraries, or a WAV file in an encoding the browser does not know. The browser is given the file first; after its decode error, the bar tries once more with FFmpeg's output and shows the general message only if that fails too.

FFmpeg decodes the file to 16-bit PCM and Workbench streams it to the browser as WAV: at the file's own sample rate from 8 to 96 kHz (a lower rate is raised to 8 kHz; a higher rate, or a file too long for one WAV file at its rate, is sent at 48 kHz) and with at most two channels (more channels are mixed down to stereo). The length comes from `ffprobe`, so the bar shows the duration and the seek bar works from the start. Each seek starts FFmpeg again at that time. Hot cues and loops are drawn as for any other file.

**Waveform.** With FFmpeg installed, every file FFmpeg can read shows a waveform, including the files the browser plays itself. Workbench measures WAV and uncompressed AIFF itself; for any other file the page asks FFmpeg before it tries to decode the file in the browser, which it does only for files up to 12 MB and 10 minutes. So a large MP3 or FLAC file, or a long mix, gets its waveform from FFmpeg. FFmpeg decodes a mono signal at 4 kHz:

- A file up to 10 minutes long is decoded in order and drawn as 180 bars. A 10-minute 320 kbps MP3 took about 3 seconds on the 4-core Linux machine used for the checks.
- A longer file is sampled: FFmpeg decodes a one-second window at each of 60 evenly spaced times, one process after another, and each window gives one bar at its exact time. This takes about 4 seconds whatever the length: in repeated runs, 3.7 to 4.5 seconds for a one-hour FLAC file, 320 kbps MP3 files of one, four and almost six hours, 30-minute variable bit rate MP3 files with and without a Xing header, and a one-hour `.aac` (ADTS) file. Decoding the one-hour MP3 in order took 16 seconds. FFmpeg finds an exact time in an MP3 or ADTS file only by reading the file from the start; reading a four-hour MP3 up to each of the 60 windows took 15 seconds, past the limit below. So Workbench uses the packets that `ffprobe` lists when it counts the length of such a file (see **Limits** below): FFmpeg starts reading each window at the byte position of a packet half a second or more before it, and that lead is dropped. In the checks, each window started within a quarter of a millisecond of its time, also in variable bit rate MP3 files with and without a Xing header; decoded at the file's own rate, a window held the same samples as a decode of the whole file.
- A waveform that takes FFmpeg more than 15 seconds, or a window that gives no audio, is given up. The page then decodes the file itself if it is small enough, and otherwise shows no waveform.

Measuring a waveform uses one of the three FFmpeg processes described below, and asks `ffprobe` about the file first as playback does. When you close the player or play another track, FFmpeg stops measuring the earlier track's waveform within about half a second, so skipping through long mixes does not keep the processes from the track you play. Workbench keeps the levels of the last 32 files while it runs and measures a file again when it changes.

**Install FFmpeg.** Both `ffmpeg` and `ffprobe` are needed; the usual packages contain both.

- macOS: `brew install ffmpeg` with [Homebrew](https://brew.sh/). MacPorts (`sudo port install ffmpeg`) also works.
- Windows: `winget install Gyan.FFmpeg`. Chocolatey (`choco install ffmpeg`) and Scoop (`scoop install ffmpeg`) also work.
- Linux: your distribution's package manager, for example `sudo apt install ffmpeg` on Debian and Ubuntu.

You do not need to restart Workbench: a newly installed FFmpeg is found within a minute. Workbench looks in this order:

1. The `WORKBENCH_FFMPEG` environment variable, when it is set: a folder that holds `ffmpeg` and `ffprobe` (`ffmpeg.exe` and `ffprobe.exe` on Windows), or the path of the `ffmpeg` program with `ffprobe` beside it. Nothing else is searched, so pointing it at an empty folder turns decoding off.
2. The folders on `PATH`, except empty or relative entries and the folder Workbench was started from, so a program left in that folder (for example in Downloads) is never run.
3. The usual install folders, for an app started without your shell's `PATH`: `/opt/homebrew/bin`, `/usr/local/bin` and `/opt/local/bin` on macOS; WinGet's `Links` folder (`%LOCALAPPDATA%\Microsoft\WinGet\Links`), `%ProgramData%\chocolatey\bin` and `%USERPROFILE%\scoop\shims` on Windows.

A program found there is used only if `ffmpeg -version` and `ffprobe -version` answer within five seconds. The [scheduled health check](HEALTH-CHECK.md) reports whether FFmpeg was found.

**Privacy and safety.**

- Decoding runs on this computer. Nothing is uploaded, and no temporary file or decoded copy is written: FFmpeg's output goes straight to the browser.
- FFmpeg reads the file the preview checked. On macOS and Linux it reads the file Workbench already opened and verified. Windows cannot pass an open file to FFmpeg, so FFmpeg opens the verified path. Once `ffprobe` has answered and once FFmpeg has written its first audio, Workbench checks again that the path still names the verified file, and otherwise sends no audio and stops FFmpeg. A file that is replaced and put back before that check is not detected; the macOS and Linux route does not have this gap.
- The file's type decides how FFmpeg reads it (for example as MP4 for `.m4a` and as ASF for `.wma`), and FFmpeg may open only that one input. A file cannot make FFmpeg open playlists, web addresses or other files. FFmpeg runs without a shell and without input, and its messages are discarded.
- Cloud placeholders are never opened, with or without FFmpeg.
- At most three FFmpeg processes stream or sample audio at a time. When all three are busy, a seek in the track you are playing stops that track's earlier stream and takes its place; any other request is refused, and the bar shows **Audio preview unavailable** with **Retry**. FFmpeg stops when its response ends, on every seek and when you close the player or play another track; pausing alone does not stop it. A decode that writes nothing for 20 seconds is stopped. Asking `ffprobe` about a file takes at most 10 seconds.
- FFmpeg decodes files from your library like any media player does. Keep it up to date with your package manager.

**Limits.**

- If FFmpeg's output ends before the length `ffprobe` gave, the rest plays as silence; longer output is cut at that length. Lossy formats such as WMA can end a few milliseconds early.
- For MP3 and `.aac` (ADTS) files, which FFmpeg decodes only after the browser fails on them or for their waveform, `ffprobe` may estimate the length from the bit rate. Workbench counts it from the file's audio packets instead, less the encoder delay and padding that a gapless (LAME or Xing) header marks, so a variable bit rate file is neither cut short nor padded with silence; a file whose packets cannot be counted within those 10 seconds is not decoded. Counting takes longer the longer the file is: for 320 kbps MP3 files, about 1 second for one hour, 3 to 3.5 seconds for four hours and 4.5 to 5.5 seconds for almost six hours. A six-hour file on a slower or busy computer can pass the 10 seconds.
- WMA timestamps are too coarse for an exact seek, so every seek in a WMA file decodes it from the start and drops the audio before that point. Seeking far into a long WMA file therefore takes a moment, about a second or two for a ten-minute file. Seeks in the other formats start FFmpeg at that time. In an MP3 file up to about a quarter of a second after a seek can be silent or quieter, because the decoder starts without the frames before that point; after that the audio is the same as when the file is decoded from the start. In the checks, AAC differed for less than 10 milliseconds after a seek, and FLAC, Apple Lossless and Ogg Vorbis did not differ.
- Files longer than six hours are not decoded.
- FFmpeg 6.0 or later reads the open file directly. On macOS and Linux an older FFmpeg reads it through `/dev/fd`.
- The automated browser checks decode synthetic Apple Lossless, WMA and IMA ADPCM AIFF-C files with the Ubuntu FFmpeg package on Linux, in Chromium, Firefox and WebKit, and retry a Microsoft ADPCM WAV file that the browser fails to decode. They also play a 6-minute, 14 MB synthetic MP3 and require its waveform from FFmpeg, and, without FFmpeg, that the page does not ask for it. WebKit on Linux may not report such a failure, and then there is nothing to retry. Decoding with a real FFmpeg on Windows and macOS has not been checked.

## Cue points on the waveform

The waveform above the seek bar shows the track's saved cues at their positions. For a track with cues, the waveform is 40 pixels tall; a track without cues keeps the smaller waveform of earlier versions. The waveform and the cues line up with the handle of the seek bar.

- A **hot cue** is a line across the waveform with its letter, A to H (or up to P for a library with 16 hot cues), on a flag at the top.
- A **memory cue** is a filled triangle on the bottom edge. A cue of a kind Workbench does not recognize is an outlined triangle.
- A **loop** is a shaded span from its start to its end, with its start marked as a hot or memory cue.

Hover over a cue to see its kind, letter, time, loop end and name in a tooltip. Screen readers announce the same details when a cue has keyboard focus; the tooltip does not appear on focus or touch. Click a cue to jump to it; playback keeps its current state. The cues form one stop in the Tab order: the arrow keys, **Home** and **End** move between them and **Enter** or **Space** jumps. While focus is anywhere in the player, **[** jumps to the previous cue and **]** to the next one. During playback, **[** pressed within a moment of passing a cue goes to the cue before it. The keys are ignored while you type in a text field, and on keyboard layouts that type another character on those keys the same physical keys work. Screen readers hear the cue times and hot cue letters with the seek bar.

Cue colours come from the `Red`, `Green` and `Blue` values of a collection XML. Cues read from a native library or an XML + ZIP workspace are drawn in the theme colour. Their stored colour value has not yet been checked against rekordbox, so Workbench does not show it; its XML export reads the same value as a packed red, green and blue number. Every cue has a black or white outline so it stays visible on the light and dark themes and over the waveform; the letter and shape tell cues apart, not the colour. With Windows contrast themes and other forced colours, every cue uses the system colours. Names are cut to 40 characters, with control and text-direction characters removed. Up to 64 cues per track are drawn. Cues close together can overlap, so a later flag covers an earlier one; the arrow keys, **[** and **]** still reach every cue. A collection XML analysed by an earlier version stored only cue times and kinds: analyse the XML again to see letters, colours, names and loops. Without a waveform, the cues are drawn along a thin line in the same place. The time scale runs left to right in every language.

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

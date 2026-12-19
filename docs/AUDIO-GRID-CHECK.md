# Check audio against its beat grid

**Library lab → Health & coverage → Check audio against its beat grid** listens to one minute of each track you select and compares the beats it hears with the beat grid saved for that track. It finds tracks whose audio no longer fits their grid, for example a cloud entry whose file was replaced by another song, a grid shifted by a constant offset, or a grid at half or double tempo.

The check is optional. It needs a model that you download once, after reading its licence, and FFmpeg installed on the computer, like [decoded playback](TRACK-PLAYBACK.md#decoding-with-ffmpeg). Everything else in Workbench works without them, offline.

## What it needs

- A loaded **XML + ZIP workspace**. The saved grids come from the analysis files (`ANLZ….DAT`, with the sub-millisecond table of the `.EXT` when it matches) in that backup ZIP. Workbench checks that the ZIP is still the one you imported before it reads them.
- A readable local audio file for each track, found at its recorded path or through your [audio folder mappings](CLOUD-FILE-HEALTH.md).
- FFmpeg. Without it the card says so and offers **Check again** after you install it.
- The beat tracker model, downloaded as described below.

## Downloading the model

Nothing about this check runs or reaches the network until you start it. The first time, **Download model…** opens a dialog that shows:

- what is downloaded: two model files and their licence file, from [github.com/CPJKU/madmom_models](https://github.com/CPJKU/madmom_models) at revision `7e3dc1b0cad499792767074d03c38b194b9b0a79`;
- their licence, [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/): non-commercial use only, and adaptations you share must use the same licence. Library Workbench's MIT licence does not cover them;
- the folder where they are stored.

**Download** stays unavailable until you tick that you accept the licence. Only then does the page send the request, with the action token every change uses, and only to Workbench on this computer.

| File | Address | Bytes | SHA-256 |
| --- | --- | --- | --- |
| `downbeats_blstm_7.pkl` | `https://raw.githubusercontent.com/CPJKU/madmom_models/7e3dc1b0cad499792767074d03c38b194b9b0a79/downbeats/2016/downbeats_blstm_7.pkl` | 409,619 | `371a319a66d32bee6ab8d4a15f6ae9e4ee22ff97b4276736bab93d9a994c06c1` |
| `downbeats_blstm_8.pkl` | `…/downbeats/2016/downbeats_blstm_8.pkl` | 409,619 | `a0d20e1922872a3e5b74df451d8b5701de6ca88d9f5739f313fb2991d7a84c77` |
| `LICENSE` | `…/LICENSE` | 1,039 | `4ab453b7c3b87cfb097e6a1535b0660f2b5adf775be15651b70e3aa1cf7b1757` |

The two models are madmom's public downbeat networks, folds 7 and 8, the same two that rekordbox 7 bundles ([rekordbox-beatgrid-reconstruction](https://github.com/fantuz/rekordbox-beatgrid-reconstruction) found them float-for-float identical). About 820 KB in all.

How the download is checked:

- Each file must have exactly the size and SHA-256 above **before** anything reads its contents. A file that differs is refused and nothing is stored.
- The model files are Python pickles. Workbench reads them with an unpickler that allows only the twelve madmom and NumPy names these two files contain; any other name stops the download.
- The networks are converted to plain NumPy arrays (`model7.npz`, `model8.npz`), which load without pickle support, and checked for the expected 38 arrays and shapes. The downloaded pickles are not kept.
- A redirect is refused. Each file must arrive within two minutes in all (plus at most one 30-second wait for the next piece), and **Stop** is checked between pieces. Requests use the proxy that Python's `urllib` finds: the `HTTPS_PROXY` and `NO_PROXY` environment variables, or else the system proxy settings (the Windows registry, the macOS network settings), like the MusicBrainz pilot. GitHub receives only a generic `User-Agent` and no library data.
- `LIBRARY_WORKBENCH_BEAT_MODEL_DOWNLOAD=0` turns downloading off; the card then says so and the request is refused before anything is sent. Continuous integration sets it. The tests use a stand-in for GitHub and never download anything.

## Where the files are and how to remove them

The files go in `beat-tracker-model` inside Workbench's data folder (`%LOCALAPPDATA%\LibraryWorkbench` on Windows, `~/Library/Application Support/LibraryWorkbench` on macOS, `~/.local/share/LibraryWorkbench` for the Linux package, `.data` in a source checkout, or the folder `LIBRARY_WORKBENCH_DATA_DIR` names):

| File | Contents |
| --- | --- |
| `model7.npz`, `model8.npz` | The converted networks |
| `LICENSE.txt` | The licence file of that revision, unchanged |
| `NOTICE.txt` | The licence, the source, the attribution and what was converted |
| `manifest.json` | Source address, revision, the address, size and SHA-256 of each downloaded file, the SHA-256 of each stored file, and the download time |

Before each use, Workbench checks the stored files against `manifest.json`. A missing, changed or damaged file is never used: the card says **damaged or changed**, names the file and offers **Download model again…**.

**Remove model…** asks for confirmation, then deletes these files and the folder. Saved reports stay. A file in that folder that Workbench did not write is left in place. You can also delete the folder yourself.

If `beat-tracker-model` is a symbolic link or a Windows junction, Workbench neither uses nor writes through it: the card says so, a download is refused before anything is requested, and **Remove model…** removes only the link, never what it points to.

The stored files are the same bytes each time the same pinned files are converted. A first download appears in one rename, and a later one replaces only files that changed and then the manifest in one step, so the card never shows a model as damaged while it is being downloaded.

## Running the check

1. Search the tracks of the loaded workspace. The list shows tracks with an analysis file, up to 50 at a time; tick tracks or use **Select all shown**. Your selection stays while you search again.
2. Leave **Also read files in synced cloud folders…** off to check only files outside your Dropbox or Google Drive folders. Turn it on to also read files in those folders that the computer reports as stored locally. A streaming cloud drive can download a file when it is read; online-only placeholders are never opened, whatever you choose.
3. **Check selected tracks** runs as a background job with progress and **Stop**. Stop ends the job at the next track or processing step and saves no report.

For each track Workbench decodes one 60-second piece: from 30 seconds in, or from the start of a track shorter than 90 seconds (WMA files are always read from the start, because FFmpeg cannot seek them exactly). It decodes to mono at 44.1 kHz through FFmpeg, on the file it opened and verified, as the player does; nothing is written to disk. It then runs both networks, averages them as madmom does, finds the beats with madmom's DBN beat tracker and compares them with the saved grid within that minute.

The results are saved as a report in **Saved evidence reports**, with a count of each result, a **finding** filter, paging and **Download full JSON**. The JSON keeps the measured offset, both tempos, the share of aligned beats, the piece that was heard and the file name (not the full path).

## What each result means

| Result | Meaning |
| --- | --- |
| **Matches** | The beats heard follow the saved grid within 12 ms, early or late, and the two tempos drift apart by no more than 12 ms over the minute. |
| **Offset** | The beats follow the grid at the same tempo, but at a constant distance of 12 ms or more. The detail says how much earlier or later the grid is. For an MP3 whose grid is 10 to 81 ms later, it adds **Likely the MP3 start delay**: rekordbox times an MP3 from its first frame, including the encoder delay and header frame that FFmpeg skips (#278). Such a grid can still be right for rekordbox. |
| **Tempo differs** | The tempo heard is not the grid's tempo, with both values. Checked before any offset: when the two tempos drift apart by more than 12 ms over the beats compared (0.02%, about 0.03 BPM at 128 BPM), the result is a tempo difference, not an offset, so you are not led to shift a grid whose tempo is wrong. **Double** or **half** says the grid has twice or half the tempo heard. |
| **Looks like different audio** | No steady beat lines up with the grid: the beats heard are irregular, or fewer than 60% of them stay within 35 ms of one steady line through their distances to the grid. |
| **Could not check** | With the reason: no saved beat grid in the backup, no readable local file, an online-only cloud file (not downloaded), a file in a synced cloud folder while that option is off, FFmpeg not found, a file FFmpeg could not decode, the model missing or damaged, or too few beats in the piece (fewer than eight heard or saved). |

The tracker hears tempos from 70 to 180 BPM. A saved grid slower than 70 BPM is compared at double its tempo, and one faster than 180 BPM at half, and the result says so.

## Limits

- One minute is compared, not the whole track. A grid that is wrong only elsewhere, a long beatless passage, or a tempo change outside that minute is not seen. A long passage without a beat can look like different audio.
- Two different recordings at exactly the same steady tempo can line up at a constant distance and read as **Offset**. Listen to a track before you act on an offset.
- The beats are heard on a 10 ms clock, and the tracker hears a beat a little before its attack. Workbench subtracts that lead (`TRACKER_LEAD_MS`, 11 ms) before it judges an offset, so the 12 ms tolerance is the same early and late; the report keeps both the offset after this correction and the raw one (`raw_offset_ms`). The lead was measured with the real model on 11 generated click tracks from 90 to 174 BPM: 10.0 to 13.3 ms, median 11.4 ms. It was measured on click tracks, not on real music, and accuracy on real music has not been measured against rekordbox grids.
- The check reads; it does not correct grids. To shift a grid by 1 ms, see **Shift a beat grid** in **Formats & STEMS**.
- If FFmpeg ends with an error or stops before the end of the piece, the track is **Could not check** rather than judged on part of the audio. **Stop** also ends a decode that is running.
- Only the loaded XML + ZIP workspace can be checked. Snapshots and source captures do not keep the full grids.

## Resources

One check runs at a time, one track at a time, with one FFmpeg process; a second check, a download or a removal is refused until the first ends. A selection holds at most 500 tracks. Each track takes about 3.5 seconds on a laptop CPU (2 × 1.1 s for the networks, 0.8 s for the beat tracker, 0.4 s for the features, plus decoding). On a 5-minute synthetic track the check allocated at most 95 MiB above the idle process, inside the 192 MiB allowance that `test_audio_grid_check` enforces; buffers are released after each track (#188).

## Where the code comes from

`beat_features.py`, `beat_network.py` and `beat_hmm.py` come from [rekordbox-beatgrid-reconstruction](https://github.com/fantuz/rekordbox-beatgrid-reconstruction/tree/6d179fcfdd0f3fd9fe04f78cca8f2c28102d5bdb) (MIT). `beat_hmm.py` is that project's NumPy port of madmom's `DBNDownBeatTrackingProcessor`, and `beat_features.py` computes madmom's logarithmic filterbanks instead of reading them from a model file; both follow madmom (BSD-3-Clause). The notices are in [THIRD-PARTY-NOTICES](../THIRD-PARTY-NOTICES.txt), and every package carries the licence texts under `licenses/vendored/`.

Tests use generated click tracks, generated backups and small random weights of the right shapes. They never download anything. `test_audio_grid_check` has one test that uses real weights when `LIBRARY_WORKBENCH_TEST_BEAT_MODEL` names a folder that **Download model** filled; otherwise it is skipped. The browser check `packaging/check_audio_grid_ui.py` shows that no download request is sent before the licence is confirmed, and exercises the results list and Stop.

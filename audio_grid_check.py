"""Check whether a track's audio still matches its saved beat grid.

For each selected track of the loaded XML + ZIP workspace, Workbench decodes one
60-second piece of the local file with the FFmpeg installed on the computer,
listens for beats with the downbeat tracker (beat_features, beat_network and
beat_hmm, with the weights a person downloaded through beat_models) and compares
the beats it hears with the grid saved in the backup's analysis file.

It reads the backup and the audio file only. It writes nothing to the library,
the backup, the snapshot or the audio, and never opens a cloud placeholder.
"""

from __future__ import annotations

from contextlib import closing
import gc
import os
from pathlib import Path
import subprocess
from threading import Lock
import time
from types import SimpleNamespace
import zipfile

import numpy as np

import beat_features
import beat_hmm
import beat_models
import beat_network
from engine import MP3_DELAY_MS, analysis_dat_index, asset_key
import ffmpeg_decoder
from native_grid import MAX_FILE_BYTES
from user_message import UserText

# Fewer beats than this in the piece, heard or saved, cannot show a tempo or an offset.
MIN_BEATS = 8
# How much earlier than the attack the tracker hears a beat, compensated before offsets are judged. Measured with
# the real fold 7 and 8 weights on generated click tracks (test_audio_grid_check.click_track): 11 tracks at 90 to
# 174 BPM gave 10.0 to 13.3 ms, median 11.4 ms. It was not measured on real music.
TRACKER_LEAD_MS = 11.0
# Offsets up to this, early or late after the lead is compensated, count as a match: half of the tracker's 10 ms
# frame, the spread of the measured lead and a margin. A grid 15 ms off reads as an offset.
MATCH_MS = 12
# A heard beat within this distance of the common offset counts as aligned.
ALIGN_MS = 35
# The share of heard beats that must be aligned for the audio to follow the grid.
ALIGNED_SHARE = 0.6
# The share of heard intervals within 10% of the typical one for a steady beat.
STEADY_SHARE = 0.5
# Half or double tempo, within this fraction.
OCTAVE_TOLERANCE = 0.03
# Typical beat lengths further apart than this are another tempo without comparing beats.
SAME_TEMPO = 0.02
# The tempos the tracker hears (beat_hmm.MIN_BPM and MAX_BPM). A saved grid outside is compared at double or half.
TRACKER_BPM = (beat_hmm.MIN_BPM, beat_hmm.MAX_BPM)
# The MP3 start delay range of engine.mp3_delay, plus the tracker's 10 ms clock.
MP3_NOTE_MS = (MP3_DELAY_MS[0], MP3_DELAY_MS[1] + 10)
WINDOW_SECONDS = 60.0
WINDOW_START = 30.0
RESULTS = ('matches', 'offset', 'tempo', 'different', 'not_checked')


def choose_window(duration):
    """(start, length) in seconds: one minute from 30 s in, or from the start of a shorter track."""
    if duration is None or not np.isfinite(duration) or duration <= 0:
        return 0.0, WINDOW_SECONDS
    if duration >= WINDOW_START + WINDOW_SECONDS:
        return WINDOW_START, WINDOW_SECONDS
    return 0.0, float(min(WINDOW_SECONDS, duration))


def _lagged_period(times, period, lag=8):
    """The median period over spans of ``lag`` beats: a missing or extra beat changes only the spans that cross it."""
    steps = np.maximum(1, np.rint(np.diff(times) / period))
    index = np.concatenate(([0.0], np.cumsum(steps)))
    if len(times) <= lag:
        return period
    return float(np.median((times[lag:] - times[:-lag]) / (index[lag:] - index[:-lag])))


def fit_period(times, period):
    """The beat period of a robust straight-line fit of beat number to time.

    Each beat is numbered from its time, with a period first taken from spans of eight beats, so a missing beat
    keeps the numbering and an extra beat is dropped as an outlier of more than 50 ms.
    """
    seed = _lagged_period(times, period)
    index = np.rint((times - times[0]) / seed)
    keep = np.ones(len(times), dtype=bool)
    for _ in range(5):
        slope, intercept = np.polyfit(index[keep], times[keep], 1)
        residual = times - (intercept + slope * index)
        updated = np.abs(residual - np.median(residual[keep])) < 0.05
        if updated.sum() < 2 or np.array_equal(updated, keep):
            break
        keep = updated
    return float(np.polyfit(index[keep], times[keep], 1)[0])


def compare(heard, grid_ms, start, end, suffix=None):
    """Compare heard beat times (seconds) with saved grid beats (milliseconds) between ``start`` and ``end``.

    ``raw_offset_ms`` is how much later the grid is than the beats as heard; ``offset_ms`` is the same after the
    tracker's lead is compensated, positive when the grid is late. ``drift_ms`` is how far the two tempos move apart
    over the beats compared. ``octave`` is ``double`` when the grid's tempo is twice the tempo heard and ``half``
    when it is half of it; ``checked_at`` says when a grid outside the tracker's range was compared at double or
    half its tempo.
    """
    heard = np.sort(np.asarray(heard, dtype=float))
    heard = heard[np.isfinite(heard) & (heard >= start) & (heard <= end)]
    saved = np.sort(np.asarray(grid_ms, dtype=float) / 1000.0)
    saved = saved[np.isfinite(saved)]
    window = saved[(saved >= start) & (saved <= end)]
    result = dict(
        result='not_checked',
        reason=None,
        beats_heard=int(len(heard)),
        grid_beats=int(len(window)),
        heard_bpm=None,
        grid_bpm=None,
        offset_ms=None,
        raw_offset_ms=None,
        drift_ms=None,
        aligned_share=None,
        octave=None,
        checked_at=None,
        mp3_delay=False,
    )
    if len(window) < MIN_BEATS:
        return {**result, 'reason': 'few_grid_beats'}
    if len(heard) < MIN_BEATS:
        return {**result, 'reason': 'few_beats_heard'}
    grid_typical = float(np.median(np.diff(window)))
    grid_period = fit_period(window, grid_typical)
    result['grid_bpm'] = round(60.0 / grid_period, 2)
    # A grid slower or faster than the tracker can hear is compared at double or half its tempo.
    while 60.0 / grid_period < TRACKER_BPM[0]:
        middles = (saved[:-1] + saved[1:]) / 2
        saved = np.sort(np.concatenate((saved, middles)))
        grid_period, grid_typical, result['checked_at'] = grid_period / 2, grid_typical / 2, 'double'
    while 60.0 / grid_period > TRACKER_BPM[1]:
        grid_period, grid_typical, result['checked_at'] = grid_period * 2, grid_typical * 2, 'half'
    intervals = np.diff(heard)
    typical = float(np.median(intervals))
    steady = float(np.mean(np.abs(intervals - typical) <= 0.1 * typical))
    if steady < STEADY_SHARE:
        result['heard_bpm'] = round(60.0 / typical, 2)
        return {**result, 'result': 'different', 'reason': 'no_steady_beat'}
    heard_period = fit_period(heard, typical)
    result['heard_bpm'] = round(60.0 / heard_period, 2)
    coarse = typical / grid_typical
    if abs(coarse - 2) <= 2 * OCTAVE_TOLERANCE:
        return {**result, 'result': 'tempo', 'octave': 'double'}
    if abs(coarse - 0.5) <= 0.5 * OCTAVE_TOLERANCE:
        return {**result, 'result': 'tempo', 'octave': 'half'}
    if abs(coarse - 1) > SAME_TEMPO:
        return {**result, 'result': 'tempo'}

    # The distance from each heard beat to the nearest saved beat, as a phase of the local beat, unwrapped so
    # a slow drift keeps growing past half a beat. It also follows a Dynamic grid that the beats follow.
    following = np.clip(np.searchsorted(saved, heard), 1, len(saved) - 1)
    left, right = saved[following - 1], saved[following]
    nearest = np.where(heard - left <= right - heard, left, right)
    local = right - left
    distance = np.unwrap(2 * np.pi * (nearest - heard) / local) * local / (2 * np.pi)
    # A robust straight line through those distances, started from the beats near their median: its slope is the
    # drift, and the share of beats within ALIGN_MS of it says whether the beats follow the grid at all.
    aligned = np.abs(distance - np.median(distance)) <= ALIGN_MS / 1000.0
    for _ in range(8):
        if aligned.sum() < 2:
            break
        slope, intercept = np.polyfit(heard[aligned], distance[aligned], 1)
        residual = distance - (intercept + slope * heard)
        updated = np.abs(residual) <= ALIGN_MS / 1000.0
        if np.array_equal(updated, aligned):
            break
        aligned = updated
    result['aligned_share'] = round(float(np.mean(aligned)), 3)
    if result['aligned_share'] < ALIGNED_SHARE:
        return {**result, 'result': 'different', 'reason': 'no_alignment'}
    # Before any offset: how far the tempos move apart over the beats compared.
    span = float(heard[-1] - heard[0])
    result['drift_ms'] = round(abs(slope) * span * 1000.0, 1)
    if result['drift_ms'] > MATCH_MS:
        return {**result, 'result': 'tempo'}
    # The offset in the middle of the beats compared, folded back into the nearest beat.
    middle = float(np.median(local))
    raw = float(np.median(distance[aligned] - slope * (heard[aligned] - heard[aligned].mean())))
    raw = (raw + middle / 2) % middle - middle / 2
    result['raw_offset_ms'] = round(raw * 1000.0, 1)
    result['offset_ms'] = round(raw * 1000.0 - TRACKER_LEAD_MS, 1)
    if abs(result['offset_ms']) < MATCH_MS:
        return {**result, 'result': 'matches'}
    # rekordbox times an MP3 from its first frame; FFmpeg skips the encoder delay and the header frame (#278).
    delay = str(suffix or '').lower() == '.mp3' and MP3_NOTE_MS[0] <= result['offset_ms'] <= MP3_NOTE_MS[1]
    return {**result, 'result': 'offset', 'mp3_delay': bool(delay)}


# One check at a time, one track at a time, one FFmpeg process at a time (#188).
MAX_TRACKS = 500
RUNNING = Lock()
# Peak memory above the idle process while one track is checked; measured in test_audio_grid_check.
PEAK_BYTES = 192 * 1024 * 1024
DECODE_TIMEOUT = 60
SECTIONS = {
    'matches': 'grid_matches',
    'offset': 'grid_offset',
    'tempo': 'grid_tempo',
    'different': 'grid_different_audio',
    'not_checked': 'grid_not_checked',
}
# Why a track could not be checked; the page shows each in the chosen language.
REASONS = {
    'no_grid': 'No saved beat grid in the backup.',
    'no_file': 'No readable local audio file at the recorded paths.',
    'not_readable': 'The audio file cannot be read.',
    'cloud_placeholder': 'Online-only cloud file. It was not downloaded, so it was not checked.',
    'synced_folder': 'In a synced cloud folder. Allow reading such files to check it.',
    'no_ffmpeg': 'FFmpeg was not found on this computer.',
    'model_unavailable': 'The beat tracker model is missing or damaged.',
    'not_decodable': 'FFmpeg could not decode this file.',
    'few_beats_heard': 'Too few beats heard in this piece.',
    'few_grid_beats': 'The saved grid has too few beats in this piece.',
}


class Unchecked(Exception):
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def grid_reader(archive):
    """A function giving the saved grid of a track (milliseconds) from the backup's analysis files, or None."""
    from grid_relation import grid_beats

    members = archive.infolist()
    dats = analysis_dat_index(members)
    exts = {}
    for member in members:
        key = asset_key(member.filename)
        if key.endswith('.ext'):
            exts[key] = None if key in exts else member

    def read(member):
        if member is None or member.file_size > MAX_FILE_BYTES:
            return None
        with archive.open(member) as stream:
            data = stream.read(member.file_size + 1)
        return data if len(data) == member.file_size else None

    def grid(track):
        key = asset_key(track.get('analysis_path'))
        if not key.endswith('.dat'):
            return None
        dat = read(dats.get(key))
        if dat is None:
            return None
        found = grid_beats(dat, read(exts.get(key[:-4] + '.ext')), min_beats=MIN_BEATS)
        return None if found is None else found[0]

    return grid


def local_audio(track, mappings, include_synced):
    """The verified local path, or Unchecked with the reason. Reads file attributes only, never audio."""
    from track_playback import inspect_audio_details

    details = inspect_audio_details(track, mappings)
    path = details['path']
    if path is None:
        if details['cloud_state'] == 'online_only':
            raise Unchecked('cloud_placeholder')
        raise Unchecked('not_readable' if details['status'] == 'inaccessible' else 'no_file')
    if details['playback_cloud'] and not include_synced:
        raise Unchecked('synced_folder')
    return Path(path)


def read_window(path, tools, duration, wanted=None):
    """Decode one window of a local file to mono float32 at 44.1 kHz: (samples, start, length).

    The file is opened without recalling cloud data and checked again once open, as the player does.
    FFmpeg reads that open file (on Windows, its verified path) and writes raw PCM to a pipe; nothing
    is written to disk.
    """
    from media import cloud_placeholder
    from playback_preview import file_fingerprint, local_regular_file, open_without_recalling

    suffix = path.suffix.lower()
    if ffmpeg_decoder.demuxer(suffix) is None:
        raise Unchecked('not_decodable')
    try:
        before = path.lstat()
    except OSError:
        raise Unchecked('no_file') from None
    if not local_regular_file(before):
        raise Unchecked('cloud_placeholder' if cloud_placeholder(before) else 'no_file')
    start, length = choose_window(duration)
    if not ffmpeg_decoder.exact_seek(suffix):
        start = 0.0
    try:
        stream = os.fdopen(open_without_recalling(path), 'rb')
    except OSError:
        raise Unchecked('not_readable') from None
    with stream:
        opened = os.fstat(stream.fileno())
        if not local_regular_file(opened):
            raise Unchecked('cloud_placeholder' if cloud_placeholder(opened) else 'no_file')
        if file_fingerprint(opened) != file_fingerprint(before):
            raise Unchecked('no_file')
        arguments, keep = ffmpeg_decoder.source_arguments(tools, suffix, stream, path)
        rate = beat_features.SAMPLE_RATE
        command = ffmpeg_decoder.decode_command(
            tools,
            arguments,
            SimpleNamespace(rate=rate, channels=1),
            round(start * rate),
            channels=1,
            rate=rate,
            seconds=length,
        )
        expected = round(length * rate) * 2
        pipe = ffmpeg_decoder.Pipe(command, keep)
        try:
            data = pipe.read(expected, time.monotonic() + DECODE_TIMEOUT, wanted=wanted)
            if len(data) < expected:
                # Less than asked for: only a clean end of a shorter file counts, not an error, a stall or a Stop.
                try:
                    status = pipe.process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    status = None
                if status != 0:
                    raise Unchecked('not_decodable')
        finally:
            pipe.close()
        if os.name == 'nt':
            # FFmpeg opened the path on Windows: it must still name the verified file.
            current = path.lstat()
            if not local_regular_file(current) or file_fingerprint(current) != file_fingerprint(before):
                raise Unchecked('no_file')
    samples = np.frombuffer(data[: len(data) // 2 * 2], dtype='<i2').astype(np.float32) / 32768.0
    del data
    if len(samples) < MIN_BEATS * rate // 4:
        raise Unchecked('not_decodable')
    return samples, start, len(samples) / rate


def heard_beats(samples, folds, check=None):
    """Beat times in seconds from the start of ``samples``."""
    features = beat_features.features(samples, beat_features.filterbanks())
    if check:
        check()
    activations = beat_network.ensemble_activations(features, folds, check)
    del features
    if check:
        check()
    return beat_hmm.downbeat_tracking(activations[:, 1:3])[:, 0]


FOLDED = {
    'double': ' Compared at double the saved tempo, because the tracker hears 70 to 180 BPM.',
    'half': ' Compared at half the saved tempo, because the tracker hears 70 to 180 BPM.',
}


def detail(row):
    """The English sentence for one result; the page builds the same sentence in the chosen language."""
    return _detail(row) + (FOLDED.get(row.get('checked_at'), '') if row['result'] != 'not_checked' else '')


def _detail(row):
    result = row['result']
    if result == 'matches':
        return f"Matches: the beats heard follow the saved grid ({row['offset_ms']:+.0f} ms, {row['heard_bpm']} BPM)."
    if result == 'offset':
        side = 'later' if row['offset_ms'] > 0 else 'earlier'
        text = f"Offset: the saved grid is {abs(row['offset_ms']):.0f} ms {side} than the beats heard."
        if row['mp3_delay']:
            text += ' Likely the MP3 start delay, which rekordbox counts and FFmpeg skips.'
        return text
    if result == 'tempo':
        octave = {'double': ' The grid has double the tempo heard.', 'half': ' The grid has half the tempo heard.'}
        return f"Tempo differs: heard {row['heard_bpm']} BPM, the saved grid has {row['grid_bpm']} BPM." + octave.get(
            row['octave'], ''
        )
    if result == 'different':
        return 'Looks like different audio: the beats heard do not line up with the saved grid.'
    return 'Could not check: ' + REASONS.get(row.get('reason'), row.get('reason') or '')


def row_for(identity, track, outcome, **extra):
    row = {
        'section': SECTIONS[outcome['result']],
        'severity': 'info' if outcome['result'] in ('matches', 'not_checked') else 'review',
        'track_id': identity,
        'title': track.get('title') or '',
        'artist': track.get('artist') or '',
        **outcome,
        **extra,
    }
    row['detail'] = detail(row)
    return row


def unchecked(reason):
    return dict(
        result='not_checked',
        reason=reason,
        beats_heard=None,
        grid_beats=None,
        heard_bpm=None,
        grid_bpm=None,
        offset_ms=None,
        aligned_share=None,
        octave=None,
        mp3_delay=False,
    )


def check_track(identity, track, grid, mappings, tools, folds, *, include_synced=False, check=None):
    """The result row of one track. Opens only a verified, locally stored file; writes nothing."""
    stopped, asked = [], [0.0]

    def wanted():
        # Lets Stop end a decode that is still running; asks at most four times a second.
        if check and not stopped and time.monotonic() - asked[0] >= 0.25:
            asked[0] = time.monotonic()
            try:
                check()
            except BaseException as error:
                stopped.append(error)
        return not stopped

    try:
        if grid is None:
            raise Unchecked('no_grid')
        if folds is None:
            raise Unchecked('model_unavailable')
        path = local_audio(track, mappings, include_synced)
        if tools is None:
            raise Unchecked('no_ffmpeg')
        try:
            samples, start, length = read_window(path, tools, track.get('duration_seconds'), wanted)
        finally:
            if stopped:
                raise stopped[0]
        if check:
            check()
        beats = heard_beats(samples, folds, check) + start
        del samples
        outcome = compare(beats, grid, start, start + length, path.suffix)
        return row_for(
            identity,
            track,
            outcome,
            filename=path.name,
            window_start_s=round(start, 3),
            window_seconds=round(length, 3),
        )
    except Unchecked as stop:
        return row_for(identity, track, unchecked(stop.reason))
    finally:
        gc.collect()


def check_tracks(tracks, grids, mappings, folder, *, include_synced=False, progress=None, tools=None):
    """Check each track in turn: ``tracks`` maps ID to catalog track, ``grids(track)`` gives its saved grid."""
    total = len(tracks)
    try:
        folds = beat_models.load(folder)
        model = beat_models.status(folder)
    except beat_models.ModelUnavailable as error:
        folds, model = None, {'state': 'unavailable', 'reason': str(error)}
    tools = tools if tools is not None else ffmpeg_decoder.locate()
    rows = []
    for done, (identity, track) in enumerate(tracks.items()):
        percent = 5 + 85 * done // max(total, 1)

        def check(percent=percent, done=done):
            if progress:
                progress(
                    percent, UserText('Checking audio against beat grids: {done} / {total}', done=done, total=total)
                )

        check()
        try:
            grid = grids(track)
        except (OSError, ValueError, zipfile.BadZipFile):
            grid = None
        rows.append(
            check_track(identity, track, grid, mappings, tools, folds, include_synced=include_synced, check=check)
        )
    counts = {SECTIONS[key]: sum(row['result'] == key for row in rows) for key in RESULTS}
    summary = {
        'tracks_checked': total,
        **counts,
        'window_seconds': WINDOW_SECONDS,
        'evidence': {
            'model': {'state': model['state'], 'revision': beat_models.REVISION, 'licence': beat_models.LICENCE['id']},
            'ffmpeg_found': tools is not None,
            'synced_cloud_files_read': bool(include_synced),
            'match_tolerance_ms': MATCH_MS,
            'tracker_lead_ms': TRACKER_LEAD_MS,
            'library_modified': False,
            'audio_files_modified': False,
            'cloud_placeholders_opened': False,
        },
    }
    return summary, rows


def workspace_grids(metadata):
    """Open the workspace's backup after checking it is the one imported: (archive, grids)."""
    from file_workflow import archive_index_digest, check_inputs

    captured = (metadata.get('pair_signature') or {}).get('archive_index_sha256')
    if not captured:
        raise ValueError('Reopen the paired workspace to verify its source backup')
    check_inputs(metadata)
    archive = zipfile.ZipFile(metadata['zip_path'])
    try:
        if archive_index_digest(archive) != captured:
            raise ValueError('The backup directory changed since import. Reimport the pair.')
        return archive, grid_reader(archive)
    except BaseException:
        archive.close()
        raise


def run_workspace_check(metadata, tracks, mappings, folder, *, include_synced=False, progress=None):
    """The background job: read the grids from the verified backup, then check each track."""
    archive, grids = workspace_grids(metadata)
    with closing(archive):
        return check_tracks(tracks, grids, mappings, folder, include_synced=include_synced, progress=progress)

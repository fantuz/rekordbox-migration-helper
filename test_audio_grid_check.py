"""Comparing heard beats with a saved grid, and the check job, with synthetic audio and weights only."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import tracemalloc
import unittest
from unittest.mock import patch
import wave
import zipfile

import numpy as np

import audio_grid_check as check
import beat_features
import beat_models
import ffmpeg_decoder
from task_control import OperationCancelled
from test_asset_formats import anlz_file, pqtz_section
from test_beat_models import LICENCE_TEXT, Downloads, madmom_pickle, pins
from test_beat_tracker import synthetic_weights

TOOLS = ffmpeg_decoder.locate()
# For tests whose FFmpeg process is replaced: the arguments are built, nothing runs.
STAND_IN_TOOLS = SimpleNamespace(ffmpeg='ffmpeg', ffprobe='ffprobe', descriptors=True)
REAL_MODEL = os.environ.get('LIBRARY_WORKBENCH_TEST_BEAT_MODEL')
REAL_FILES = beat_models.FILES


def grid(bpm=120.0, first=0.25, seconds=200.0):
    """A constant saved grid in milliseconds."""
    return np.arange(first, seconds, 60.0 / bpm) * 1000.0


def heard(bpm=120.0, first=0.25, start=30.0, end=90.0, jitter_ms=4.0, seed=1, lead_ms=None, frames=False):
    """Beats the tracker would hear in the window: early by its measured lead, with a little timing noise.

    ``frames`` rounds them to the tracker's 10 ms clock.
    """
    lead_ms = check.TRACKER_LEAD_MS if lead_ms is None else lead_ms
    times = np.arange(first, end + 1, 60.0 / bpm)
    times = times[(times >= start) & (times <= end)] - lead_ms / 1000.0
    times = times + np.random.default_rng(seed).uniform(-jitter_ms, jitter_ms, len(times)) / 1000.0
    return np.round(times * 100) / 100 if frames else times


class CompareTests(unittest.TestCase):
    def compare(self, beats, saved, suffix='.flac', start=30.0, end=90.0):
        return check.compare(beats, saved, start, end, suffix)

    def test_the_same_beats_match(self):
        result = self.compare(heard(), grid())
        self.assertEqual(result['result'], 'matches')
        self.assertLess(abs(result['offset_ms']), 5)
        self.assertAlmostEqual(result['heard_bpm'], 120, delta=0.3)
        self.assertAlmostEqual(result['grid_bpm'], 120, delta=0.01)
        self.assertGreater(result['aligned_share'], 0.95)
        self.assertEqual(result['grid_beats'], 120)

    def test_a_few_missing_or_extra_beats_still_match(self):
        beats = np.delete(heard(), [5, 6, 40])
        beats = np.sort(np.append(beats, [44.1, 71.37]))
        self.assertEqual(self.compare(beats, grid())['result'], 'matches')

    def test_offsets_up_to_the_tolerance_match(self):
        for shift in (-check.MATCH_MS + 2, check.MATCH_MS - 2):
            with self.subTest(shift=shift):
                result = self.compare(heard(jitter_ms=0) - shift / 1000, grid())
                self.assertEqual(result['result'], 'matches')
                self.assertAlmostEqual(result['offset_ms'], shift, delta=1)

    def test_the_tracker_lead_is_compensated_symmetrically(self):
        # Beats heard exactly at the attack would read as a grid that is late by the lead.
        self.assertGreater(check.TRACKER_LEAD_MS, 5)
        for shift in (-check.MATCH_MS - 3, -check.MATCH_MS + 2, 0, check.MATCH_MS - 2, check.MATCH_MS + 3):
            with self.subTest(shift=shift):
                result = self.compare(heard(jitter_ms=0) - shift / 1000, grid())
                self.assertEqual(result['result'], 'matches' if abs(shift) < check.MATCH_MS else 'offset')
                self.assertAlmostEqual(result['offset_ms'], shift, delta=1)
                self.assertAlmostEqual(result['raw_offset_ms'], shift + check.TRACKER_LEAD_MS, delta=1)
        # The same distance early or late is judged the same way.
        late = self.compare(heard(jitter_ms=0) - 0.015, grid())
        early = self.compare(heard(jitter_ms=0) + 0.015, grid())
        self.assertEqual((late['result'], early['result']), ('offset', 'offset'))
        self.assertAlmostEqual(late['offset_ms'], -early['offset_ms'], delta=1)

    def test_a_constant_offset_is_measured_with_its_direction(self):
        # The grid is 40 ms later than the beats heard.
        result = self.compare(heard() - 0.040, grid())
        self.assertEqual(result['result'], 'offset')
        self.assertAlmostEqual(result['offset_ms'], 40, delta=3)
        self.assertFalse(result['mp3_delay'])
        result = self.compare(heard() + 0.120, grid())
        self.assertEqual(result['result'], 'offset')
        self.assertAlmostEqual(result['offset_ms'], -120, delta=3)

    def test_a_later_grid_on_an_mp3_names_the_likely_start_delay(self):
        result = self.compare(heard() - 0.051, grid(), suffix='.MP3')
        self.assertEqual(result['result'], 'offset')
        self.assertTrue(result['mp3_delay'])
        # Earlier, outside the range or another format: no note.
        self.assertFalse(self.compare(heard() + 0.051, grid(), suffix='.mp3')['mp3_delay'])
        self.assertFalse(self.compare(heard() - 0.150, grid(), suffix='.mp3')['mp3_delay'])
        self.assertTrue(self.compare(heard() - 0.078, grid(), suffix='.mp3')['mp3_delay'])
        self.assertFalse(self.compare(heard() - 0.095, grid(), suffix='.mp3')['mp3_delay'])
        self.assertFalse(self.compare(heard() - 0.051, grid(), suffix='.wav')['mp3_delay'])

    def test_half_and_double_tempo(self):
        result = self.compare(heard()[::2], grid())
        self.assertEqual((result['result'], result['octave']), ('tempo', 'double'))
        self.assertAlmostEqual(result['heard_bpm'], 60, delta=0.5)
        result = self.compare(heard(bpm=240.0), grid())
        self.assertEqual((result['result'], result['octave']), ('tempo', 'half'))

    def test_small_tempo_errors_are_tempo_differs_before_any_offset(self):
        # Audio at these tempos against a 128.00 grid drifts by 90 to 200 ms within the minute.
        for bpm in (128.19, 128.30, 128.45):
            with self.subTest(bpm=bpm):
                result = self.compare(heard(bpm=bpm, jitter_ms=0, frames=True), grid(bpm=128.0))
                self.assertEqual(result['result'], 'tempo', result)
                self.assertAlmostEqual(result['heard_bpm'], bpm, delta=0.03)
                self.assertEqual(result['grid_bpm'], 128.0)
                self.assertGreater(result['drift_ms'], check.MATCH_MS)
                self.assertIsNone(result['offset_ms'])
        # 0.15% is about 90 ms over a minute.
        result = self.compare(heard(bpm=120.0 * 1.0015), grid())
        self.assertEqual(result['result'], 'tempo', result)
        self.assertAlmostEqual(result['drift_ms'], 90, delta=8)
        # 0.01% drifts by 6 ms: within the tolerance, so the grid matches.
        result = self.compare(heard(bpm=120.0 * 1.0001, jitter_ms=0), grid())
        self.assertEqual(result['result'], 'matches', result)
        self.assertLess(result['drift_ms'], check.MATCH_MS)

    def test_grids_outside_the_trackers_range_are_checked_at_double_or_half_tempo(self):
        result = self.compare(heard(bpm=130.0), grid(bpm=65.0))
        self.assertEqual((result['result'], result['checked_at']), ('matches', 'double'), result)
        self.assertEqual(result['grid_bpm'], 65.0)
        self.assertIn('double the saved tempo', check.detail(result))
        result = self.compare(heard(bpm=95.0), grid(bpm=190.0))
        self.assertEqual((result['result'], result['checked_at']), ('matches', 'half'), result)
        self.assertIn('half the saved tempo', check.detail(result))
        # Inside the range nothing is folded, and a folded grid can still be off.
        self.assertIsNone(self.compare(heard(), grid())['checked_at'])
        self.assertEqual(self.compare(heard(bpm=130.0) - 0.04, grid(bpm=65.0))['result'], 'offset')
        self.assertEqual(self.compare(heard(bpm=136.0), grid(bpm=65.0))['result'], 'tempo')

    def test_another_tempo(self):
        result = self.compare(heard(bpm=126.0), grid())
        self.assertEqual(result['result'], 'tempo')
        self.assertIsNone(result['octave'])
        self.assertAlmostEqual(result['heard_bpm'], 126, delta=0.5)
        # Close tempos drift apart within a minute.
        result = self.compare(heard(bpm=121.0, jitter_ms=0), grid())
        self.assertEqual(result['result'], 'tempo')
        self.assertAlmostEqual(result['heard_bpm'], 121, delta=0.1)

    def test_random_beats_look_like_different_audio(self):
        rng = np.random.default_rng(4)
        beats = np.sort(rng.uniform(30, 90, 120))
        self.assertEqual(self.compare(beats, grid())['result'], 'different')

    def test_a_steady_beat_that_keeps_changing_phase_looks_like_different_audio(self):
        beats = heard(jitter_ms=0)
        beats = beats + np.repeat(np.random.default_rng(9).uniform(-0.2, 0.2, 15), 8)[: len(beats)]
        self.assertEqual(self.compare(np.sort(beats), grid())['result'], 'different')

    def test_too_few_beats_cannot_be_checked(self):
        result = self.compare(heard()[:5], grid())
        self.assertEqual((result['result'], result['reason']), ('not_checked', 'few_beats_heard'))
        result = self.compare(heard(), grid(first=86.6))
        self.assertEqual((result['result'], result['reason']), ('not_checked', 'few_grid_beats'))

    def test_a_dynamic_grid_that_follows_the_beats_matches(self):
        times = np.cumsum(np.linspace(0.5, 0.46, 400))
        beats = times[(times >= 30) & (times <= 90)]
        self.assertEqual(self.compare(beats, times * 1000)['result'], 'matches')


class WindowTests(unittest.TestCase):
    def test_a_minute_from_thirty_seconds_in_or_the_start_of_a_short_track(self):
        self.assertEqual(check.choose_window(240.0), (30.0, 60.0))
        self.assertEqual(check.choose_window(90.0), (30.0, 60.0))
        self.assertEqual(check.choose_window(89.0), (0.0, 60.0))
        self.assertEqual(check.choose_window(45.5), (0.0, 45.5))
        self.assertEqual(check.choose_window(None), (0.0, 60.0))


def click_track(path, bpm=120.0, first=0.25, seconds=100.0, rate=44100):
    """A mono 16-bit WAV with a short click on each beat, louder on each bar's first beat."""
    samples = np.zeros(int(seconds * rate), dtype=np.float32)
    length = int(0.03 * rate)
    envelope = np.exp(-np.arange(length) / (0.006 * rate))
    for index, time in enumerate(np.arange(first, seconds - 0.05, 60.0 / bpm)):
        start = int(round(time * rate))
        tone = 150 if index % 4 == 0 else 1000
        piece = envelope * np.sin(2 * np.pi * tone * np.arange(length) / rate) * (0.9 if index % 4 == 0 else 0.6)
        samples[start : start + length] += piece[: len(samples) - start]
    with wave.open(str(path), 'wb') as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(rate)
        output.writeframes((samples * 32767).astype('<i2').tobytes())
    return path


def onsets(samples, rate=44100, threshold=0.2):
    """The first sample of each click, in seconds: a stand-in for the tracker that reads the decoded audio."""
    loud = np.flatnonzero(np.abs(samples) > threshold)
    if not len(loud):
        return np.empty(0)
    starts = loud[np.concatenate(([True], np.diff(loud) > rate // 20))]
    return starts / rate


def backup_with_grid(path, beats_ms, analysis='PIONEER/USBANLZ/P001/0000A1B2/ANLZ0000.DAT'):
    """A backup ZIP holding one DAT whose PQTZ grid has ``beats_ms``."""
    entries = [((index % 4) + 1, 12000, int(round(ms))) for index, ms in enumerate(beats_ms)]
    with zipfile.ZipFile(path, 'w') as archive:
        archive.writestr('master.db', b'synthetic database')
        archive.writestr(analysis, anlz_file(pqtz_section(entries)))
    return '/' + analysis


def create_audio_grid_fixture(root, tracks=None):
    """A synthetic encrypted backup ZIP and collection XML whose tracks point at click tracks in ``root/Music``.

    Each entry of ``tracks`` is (ID, title, audio tempo or None for no file, saved grid tempo, grid start in s).
    """
    from contextlib import closing
    from hashlib import md5
    from urllib.parse import quote

    from native_export import mutable_copy

    tracks = tracks or (
        ('801', 'On The Grid', 120.0, 120.0, 0.25),
        ('802', 'Shifted Grid', 120.0, 120.0, 0.31),
        ('803', 'Other Tempo', 126.0, 120.0, 0.25),
        ('804', 'Missing File', None, 120.0, 0.25),
    )
    root.mkdir(parents=True, exist_ok=True)
    music = root / 'Music'
    music.mkdir(exist_ok=True)
    backup, xml, master = root / 'Synthetic backup.zip', root / 'Synthetic collection.xml', root / 'master.db'
    files, rows = {}, []
    for index, (identity, title, audio_bpm, grid_bpm, first) in enumerate(tracks):
        path = music / (title + '.wav')
        if audio_bpm:
            click_track(path, bpm=audio_bpm)
        prefix = 'PIONEER/USBANLZ/P001/%08X' % (0x800 + index)
        beats = [
            ((n % 4) + 1, int(grid_bpm * 100), int(round(ms))) for n, ms in enumerate(grid(grid_bpm, first, 100.0))
        ]
        files[prefix + '/ANLZ0000.DAT'] = anlz_file(pqtz_section(beats))
        rows.append((identity, title, str(path), '/' + prefix + '/ANLZ0000.DAT', int(grid_bpm * 100)))
    with closing(mutable_copy(master)) as db:
        db.executescript("""
            CREATE TABLE djmdContent(ID TEXT PRIMARY KEY, Title TEXT, ArtistID TEXT, FileSize INTEGER,
                Length INTEGER, Rating INTEGER, Commnt TEXT, DeviceID TEXT, ServiceID INTEGER,
                FolderPath TEXT, OrgFolderPath TEXT, AnalysisDataPath TEXT, ImagePath TEXT,
                DJPlayCount INTEGER, rb_local_deleted INTEGER, StockDate TEXT, created_at TEXT,
                Analysed INTEGER, BitRate INTEGER, SampleRate INTEGER, BitDepth INTEGER, BPM INTEGER,
                ReleaseYear INTEGER, AlbumID TEXT, ComposerID TEXT, GenreID TEXT, LabelID TEXT);
            CREATE TABLE djmdArtist(ID TEXT, Name TEXT);
            INSERT INTO djmdArtist VALUES ('fixture-artist', 'Synthetic Artist');
            CREATE TABLE djmdAlbum(ID TEXT, Name TEXT);
            CREATE TABLE djmdGenre(ID TEXT, Name TEXT);
            CREATE TABLE djmdLabel(ID TEXT, Name TEXT);
            CREATE TABLE djmdCue(ID TEXT, ContentID TEXT, rb_local_deleted INTEGER);
            CREATE TABLE contentCue(ContentID TEXT, Cues TEXT, rb_local_deleted INTEGER);
            CREATE TABLE contentFile(ContentID TEXT, Path TEXT, Size INTEGER, Hash TEXT, rb_local_deleted INTEGER);
            CREATE TABLE djmdPlaylist(ID TEXT, Name TEXT, Attribute INTEGER, rb_local_deleted INTEGER);
            CREATE TABLE djmdSongPlaylist(ContentID TEXT, PlaylistID TEXT, rb_local_deleted INTEGER);
            CREATE TABLE djmdHistory(ID TEXT, DateCreated TEXT, rb_local_deleted INTEGER);
            CREATE TABLE djmdSongHistory(ContentID TEXT, HistoryID TEXT, rb_local_deleted INTEGER);
        """)
        for identity, title, path, analysis, bpm in rows:
            db.execute(
                """INSERT INTO djmdContent (ID, Title, ArtistID, FileSize, Length, FolderPath, AnalysisDataPath, BPM,
                   rb_local_deleted) VALUES (?, ?, 'fixture-artist', 1024, 100, ?, ?, ?, 0)""",
                (identity, title, path, analysis, bpm),
            )
            data = files[analysis[1:]]
            db.execute(
                'INSERT INTO contentFile VALUES (?, ?, ?, ?, 0)',
                (identity, analysis, len(data), md5(data, usedforsecurity=False).hexdigest()),
            )
        db.commit()
    with zipfile.ZipFile(backup, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
        archive.write(master, 'master.db')
        archive.writestr('contents.xml', '<ROOT><VALUE name="CONTENT_NUM" val="%d"/></ROOT>' % len(rows))
        for name, data in files.items():
            archive.writestr(name, data)
    entries = ''.join(
        '<TRACK TrackID="%s" Name="%s" Artist="Synthetic Artist" Size="1024" TotalTime="100" AverageBpm="%.2f" '
        'Location="file://localhost%s"/>' % (identity, title, bpm / 100, quote(path))
        for identity, title, path, analysis, bpm in rows
    )
    xml.write_text(
        '<DJ_PLAYLISTS><PRODUCT Version="7.2.0"/><COLLECTION Entries="%d">%s</COLLECTION></DJ_PLAYLISTS>'
        % (len(rows), entries),
        encoding='utf-8',
    )
    return dict(xml=xml, backup=backup, master=master, music=music, ids=[row[0] for row in rows])


class GridReaderTests(unittest.TestCase):
    def test_reads_the_saved_grid_of_a_track_from_the_backup(self):
        with TemporaryDirectory() as folder:
            backup = Path(folder) / 'backup.zip'
            analysis = backup_with_grid(backup, grid(seconds=20))
            with zipfile.ZipFile(backup) as archive:
                read = check.grid_reader(archive)
                np.testing.assert_allclose(read({'analysis_path': analysis}), grid(seconds=20).round())
                self.assertIsNone(read({'analysis_path': '/PIONEER/USBANLZ/P001/0000FFFF/ANLZ0000.DAT'}))
                self.assertIsNone(read({'analysis_path': None}))

    def test_a_grid_with_too_few_beats_is_no_grid(self):
        with TemporaryDirectory() as folder:
            backup = Path(folder) / 'backup.zip'
            analysis = backup_with_grid(backup, grid(seconds=3))
            with zipfile.ZipFile(backup) as archive:
                self.assertIsNone(check.grid_reader(archive)({'analysis_path': analysis}))


class TrackCheckTests(unittest.TestCase):
    """The job on synthetic files; the network runs with small random weights of the right shapes."""

    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.music = self.root / 'Music'
        self.music.mkdir()
        self.model = self.root / 'data' / beat_models.FOLDER
        payloads = [madmom_pickle(synthetic_weights(7)), madmom_pickle(synthetic_weights(8)), LICENCE_TEXT]
        with (
            patch.object(beat_models, 'FILES', pins(payloads)),
            patch.dict('os.environ', {beat_models.ENVIRONMENT: '1'}),
        ):
            beat_models.install(self.model, fetch=Downloads(payloads))
        pinned = patch.object(beat_models, 'FILES', pins(payloads))
        pinned.start()
        self.addCleanup(pinned.stop)

    def track(self, name='Click.wav', **fields):
        return {
            'title': name,
            'artist': 'Synthetic',
            'current_path': str(self.music / name),
            'duration_seconds': 100,
            **fields,
        }

    def run_check(self, tracks, saved=None, **options):
        saved = grid() if saved is None else saved
        return check.check_tracks(tracks, lambda track: saved, [], self.model, **options)

    def assert_not_checked(self, row, reason):
        self.assertEqual((row['section'], row['result'], row['reason']), ('grid_not_checked', 'not_checked', reason))
        self.assertTrue(row['detail'].startswith('Could not check: '))

    @unittest.skipUnless(TOOLS, 'FFmpeg is not installed')
    def test_the_decoded_minute_starts_thirty_seconds_in_at_the_right_time(self):
        path = click_track(self.music / 'Click.wav')
        samples, start, length = check.read_window(path, TOOLS, 100.0)
        self.assertEqual((start, round(length, 2)), (30.0, 60.0))
        self.assertEqual(samples.dtype, np.float32)
        expected = grid(seconds=100) / 1000
        expected = expected[(expected >= 30) & (expected < 89.9)]
        np.testing.assert_allclose(onsets(samples) + start, expected, atol=0.001)
        # A short track is read from its start.
        short = click_track(self.music / 'Short.wav', seconds=40.0)
        samples, start, length = check.read_window(short, TOOLS, 40.0)
        self.assertEqual((start, round(length, 1)), (0.0, 40.0))

    @unittest.skipUnless(TOOLS, 'FFmpeg is not installed')
    def test_the_whole_pipeline_runs_with_synthetic_weights_and_changes_nothing(self):
        path = click_track(self.music / 'Click.wav')
        before = path.read_bytes(), path.stat().st_mtime_ns
        spy = patch('beat_features.features', wraps=beat_features.features)
        with spy as features:
            summary, rows = self.run_check({'7': self.track()})
        self.assertEqual(features.call_args.args[0].shape, (60 * 44100,))
        (row,) = rows
        self.assertIn(row['result'], check.RESULTS)
        self.assertEqual(row['section'], check.SECTIONS[row['result']])
        self.assertEqual((row['track_id'], row['filename']), ('7', 'Click.wav'))
        self.assertEqual((row['window_start_s'], row['window_seconds']), (30.0, 60.0))
        self.assertEqual(summary['tracks_checked'], 1)
        self.assertEqual(sum(summary[check.SECTIONS[key]] for key in check.RESULTS), 1)
        self.assertEqual(summary['evidence']['model']['state'], 'ready')
        self.assertTrue(summary['evidence']['ffmpeg_found'])
        self.assertEqual((path.read_bytes(), path.stat().st_mtime_ns), before)

    @unittest.skipUnless(TOOLS, 'FFmpeg is not installed')
    def test_decoded_timing_and_comparison_agree_end_to_end(self):
        click_track(self.music / 'Click.wav')
        # A stand-in tracker that hears each click as early as the real one does.
        lead = check.TRACKER_LEAD_MS / 1000
        oracle = patch('audio_grid_check.heard_beats', lambda samples, folds, check=None: onsets(samples) - lead)
        with oracle:
            cases = {'matches': grid(), 'offset': grid(first=0.29), 'tempo': grid(bpm=126.0)}
            for expected, saved in cases.items():
                with self.subTest(expected=expected):
                    (row,) = self.run_check({'7': self.track()}, saved)[1]
                    self.assertEqual(row['result'], expected, row)
            (row,) = self.run_check({'7': self.track()}, grid(first=0.29))[1]
            self.assertAlmostEqual(row['offset_ms'], 40, delta=2)
            self.assertIn('40 ms later', row['detail'])

    @unittest.skipUnless(TOOLS and REAL_MODEL, 'needs FFmpeg and already downloaded weights')
    def test_real_weights_hear_a_click_track_on_its_grid(self):
        # A folder a person filled with Download model; this test never downloads.
        folder = Path(REAL_MODEL)
        with patch.object(beat_models, 'FILES', REAL_FILES):
            if beat_models.status(folder)['state'] != 'ready':
                self.skipTest('the downloaded weights are not ready')
            click_track(self.music / 'Click.wav')
            click_track(self.music / 'Faster.wav', bpm=128.19)

            def result(saved, name='Click.wav'):
                (row,) = check.check_tracks({'7': self.track(name)}, lambda track: saved, [], folder)[1]
                return row

            correct = result(grid())
            late, early = result(grid(first=0.265)), result(grid(first=0.22))
            faster = result(grid(bpm=128.0), 'Faster.wav')
        self.assertEqual(correct['result'], 'matches', correct)
        self.assertLess(abs(correct['offset_ms']), check.MATCH_MS)
        self.assertEqual((late['result'], early['result']), ('offset', 'offset'), (late, early))
        self.assertAlmostEqual(late['offset_ms'], 15, delta=4)
        self.assertAlmostEqual(early['offset_ms'], -30, delta=4)
        self.assertEqual(faster['result'], 'tempo', faster)

    def test_a_file_that_became_a_placeholder_before_reading_is_not_opened(self):
        path = click_track(self.music / 'Click.wav')
        with (
            patch('playback_preview.local_regular_file', return_value=False),
            patch('media.cloud_placeholder', return_value=True),
            patch('playback_preview.open_without_recalling', side_effect=AssertionError('opened')) as opened,
        ):
            with self.assertRaises(check.Unchecked) as stopped:
                check.read_window(path, object(), 100.0)
        self.assertEqual(stopped.exception.reason, 'cloud_placeholder')
        opened.assert_not_called()

    def test_a_file_that_became_a_placeholder_once_open_is_not_decoded(self):
        path = click_track(self.music / 'Click.wav')
        states = iter([True, False])
        with (
            patch('playback_preview.local_regular_file', side_effect=lambda info: next(states)),
            patch('media.cloud_placeholder', return_value=True),
            patch('ffmpeg_decoder.Pipe', side_effect=AssertionError('decoded')) as decoded,
        ):
            with self.assertRaises(check.Unchecked) as stopped:
                check.read_window(path, object(), 100.0)
        self.assertEqual(stopped.exception.reason, 'cloud_placeholder')
        decoded.assert_not_called()

    def test_a_file_replaced_before_it_is_opened_is_not_decoded(self):
        import playback_preview

        path = click_track(self.music / 'Click.wav')
        replacement = click_track(self.music / 'Other.wav', bpm=126.0, seconds=90.0)
        original = playback_preview.open_without_recalling

        def swap_then_open(target):
            os.replace(replacement, target)
            return original(target)

        with (
            patch('playback_preview.open_without_recalling', side_effect=swap_then_open),
            patch('ffmpeg_decoder.Pipe', side_effect=AssertionError('decoded')) as decoded,
        ):
            with self.assertRaises(check.Unchecked) as stopped:
                check.read_window(path, object(), 100.0)
        self.assertEqual(stopped.exception.reason, 'no_file')
        decoded.assert_not_called()

    def test_a_decode_that_ffmpeg_ends_with_an_error_is_not_analysed(self):
        path = click_track(self.music / 'Click.wav')

        class Partial:
            def __init__(self, command, keep):
                self.process = type('Process', (), {'wait': lambda self, timeout=None: 1, 'returncode': 1})()

            def read(self, count, deadline=None, *, wanted=None):
                return b'\0\1' * (count // 4)

            def close(self):
                pass

        with patch('ffmpeg_decoder.Pipe', Partial), patch('audio_grid_check.heard_beats', side_effect=AssertionError):
            with self.assertRaises(check.Unchecked) as stopped:
                check.read_window(path, STAND_IN_TOOLS, 100.0)
        self.assertEqual(stopped.exception.reason, 'not_decodable')

    def test_stop_also_ends_a_decode_that_is_running(self):
        path = click_track(self.music / 'Click.wav')
        closed = []

        class Slow:
            def __init__(self, command, keep):
                self.process = type('Process', (), {'wait': lambda self, timeout=None: -15, 'returncode': -15})()

            def read(self, count, deadline=None, *, wanted=None):
                while wanted is None or wanted():
                    pass
                return b''

            def close(self):
                closed.append(True)

        calls = []

        def progress(percent, text):
            calls.append(text)
            if len(calls) > 2:
                raise OperationCancelled('stopped')

        local = {'path': path, 'cloud_state': 'local', 'status': 'playable', 'playback_cloud': False}
        with patch('ffmpeg_decoder.Pipe', Slow), patch('track_playback.inspect_audio_details', return_value=local):
            with self.assertRaises(OperationCancelled):
                self.run_check({'7': self.track()}, tools=STAND_IN_TOOLS, progress=progress)
        self.assertEqual(closed, [True])

    def test_placeholders_and_missing_files_are_not_opened(self):
        placeholder = {'path': None, 'cloud_state': 'online_only', 'status': 'unverified', 'playback_cloud': True}
        refuse = patch('playback_preview.open_without_recalling', side_effect=AssertionError('opened'))
        no_decoder = patch('ffmpeg_decoder.Pipe', side_effect=AssertionError('decoded'))
        with refuse as opened, no_decoder as decoded:
            with patch('track_playback.inspect_audio_details', return_value=placeholder):
                (row,) = self.run_check({'1': self.track('Cloud.mp3')}, tools=object())[1]
            self.assert_not_checked(row, 'cloud_placeholder')
            summary, rows = self.run_check(
                {'2': self.track('Missing.wav'), '3': self.track(current_path='')}, tools=object()
            )
        self.assertEqual([r['reason'] for r in rows], ['no_file', 'no_file'])
        self.assertEqual(summary['grid_not_checked'], 2)
        opened.assert_not_called()
        decoded.assert_not_called()

    def test_synced_cloud_files_are_read_only_when_allowed(self):
        local = {'path': self.music / 'Click.wav', 'cloud_state': 'local', 'status': 'playable', 'playback_cloud': True}
        with patch('track_playback.inspect_audio_details', return_value=local):
            with patch('audio_grid_check.read_window', side_effect=AssertionError('read')):
                (row,) = self.run_check({'1': self.track()}, tools=object())[1]
            self.assert_not_checked(row, 'synced_folder')
            with patch('audio_grid_check.read_window', side_effect=check.Unchecked('not_decodable')) as read:
                (row,) = self.run_check({'1': self.track()}, tools=object(), include_synced=True)[1]
            read.assert_called_once()
            self.assert_not_checked(row, 'not_decodable')

    def test_missing_ffmpeg_grid_or_model_cannot_be_checked(self):
        click_track(self.music / 'Click.wav')
        with patch('ffmpeg_decoder.locate', return_value=None):
            (row,) = self.run_check({'1': self.track()})[1]
        self.assert_not_checked(row, 'no_ffmpeg')
        (row,) = check.check_tracks({'1': self.track()}, lambda track: None, [], self.model, tools=object())[1]
        self.assert_not_checked(row, 'no_grid')
        beat_models.remove(self.model)
        with patch('audio_grid_check.read_window', side_effect=AssertionError('read')):
            summary, rows = self.run_check({'1': self.track()}, tools=object())
        self.assert_not_checked(rows[0], 'model_unavailable')
        self.assertEqual(summary['evidence']['model']['state'], 'unavailable')

    def test_stop_ends_the_job_between_tracks(self):
        seen = []

        def progress(percent, text):
            seen.append(text)
            if len(seen) > 1:
                raise OperationCancelled('stopped')

        with self.assertRaises(OperationCancelled):
            self.run_check({'1': self.track('One.wav'), '2': self.track('Two.wav')}, progress=progress, tools=object())
        self.assertEqual(str(seen[0]), 'Checking audio against beat grids: 0 / 2')

    @unittest.skipUnless(TOOLS, 'FFmpeg is not installed')
    def test_one_track_stays_within_its_memory_allowance(self):
        click_track(self.music / 'Click.wav', seconds=200.0)
        tracemalloc.start()
        try:
            self.run_check({'7': self.track(duration_seconds=200)})
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
        self.assertLess(peak, check.PEAK_BYTES)


if __name__ == '__main__':
    unittest.main()

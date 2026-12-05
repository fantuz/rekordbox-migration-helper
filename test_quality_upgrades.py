"""Quality-upgrade candidates: ranking, thresholds, routes and the CSV guard. Invented records only."""

from copy import deepcopy
import csv
from io import StringIO
from pathlib import Path
import tempfile
from threading import Event, Thread
import unittest
from unittest.mock import patch

import app as application
from analyzer import analyze_folder
from insights_routes import spreadsheet_cell
import quality_upgrades
from quality_upgrades import checked_offset, checked_thresholds, upgrade_candidates
import result_cache
import stored_json
from test_discovery_history import native_fixture
from test_support import workspace_client
from workbench_store import Store


def song(identity, **values):
    return {
        'id': identity,
        'title': 'Track ' + identity,
        'artist': 'Synthetic artist',
        'format': 'MP3',
        'bitrate': 128,
        'play_count': 20,
        'rating': 3,
        'playlists': ['Synthetic set'],
        **values,
    }


def ids(result):
    return [row['id'] for row in result['candidates']]


class CandidateTests(unittest.TestCase):
    def test_default_thresholds_keep_low_bitrate_tracks_with_many_plays(self):
        tracks = [
            song('low'),
            song('high', bitrate=320),
            song('rare', play_count=9),
            song('edge', bitrate=256, play_count=10),
        ]
        result = upgrade_candidates(tracks)
        self.assertEqual(ids(result), ['low', 'edge'])
        self.assertEqual(result['counts'], {'considered': 4, 'lossless': 0, 'unknown_bitrate': 0})
        self.assertEqual(
            result['candidates'][0],
            {
                'id': 'low',
                'title': 'Track low',
                'artist': 'Synthetic artist',
                'format': 'MP3',
                'bitrate': 128,
                'play_count': 20,
                'rating': 3,
                'playlists': 1,
            },
        )

    def test_both_thresholds_are_inclusive_and_can_be_changed(self):
        tracks = [song('a', bitrate=192, play_count=3), song('b', bitrate=320, play_count=50)]
        self.assertEqual(ids(upgrade_candidates(tracks, max_bitrate=320, min_plays=3)), ['b', 'a'])
        self.assertEqual(ids(upgrade_candidates(tracks, max_bitrate=192, min_plays=3)), ['a'])
        self.assertEqual(ids(upgrade_candidates(tracks, max_bitrate=191, min_plays=0)), [])
        self.assertEqual(ids(upgrade_candidates(tracks, max_bitrate=320, min_plays=4)), ['b'])

    def test_lossless_formats_are_skipped_whatever_their_bitrate(self):
        tracks = [
            song('flac', format='FLAC', bitrate=None),
            song('wav', format='wav', bitrate=1411),
            song('wave', format='WAVE', bitrate=96),
            song('aiff', format='AIFF', bitrate=128),
            song('aif', format=' aif '),
            song('aifc', format='aifc'),
            song('alac', format='ALAC'),
            song('apple-lossless', format='Apple Lossless'),
            song('lossy-container', format='M4A', bitrate=256),
        ]
        for limits in ({}, {'max_bitrate': 2000, 'min_plays': 0}):
            with self.subTest(limits=limits):
                result = upgrade_candidates(tracks, **limits)
                self.assertEqual(ids(result), ['lossy-container'])
                self.assertEqual(result['counts'], {'considered': 9, 'lossless': 8, 'unknown_bitrate': 0})

    def test_an_mp4_container_above_the_aac_range_is_counted_as_lossless(self):
        # M4A and MP4 hold AAC or Apple Lossless. AAC is not stored above 512 kbps, so a higher rate is lossless.
        tracks = [
            song('aac', format='M4A', bitrate=256, play_count=40),
            song('aac-ceiling', format='m4a', bitrate=512, play_count=30),
            song('apple-lossless', format='M4A', bitrate=870, play_count=500),
            song('apple-lossless-mp4', format=' mp4 ', bitrate=513, play_count=400),
            song('other-format', format='OGG', bitrate=600, play_count=20),
        ]
        raised = upgrade_candidates(tracks, max_bitrate=2000, min_plays=0)
        self.assertEqual(ids(raised), ['aac', 'aac-ceiling', 'other-format'])
        self.assertEqual(raised['counts'], {'considered': 5, 'lossless': 2, 'unknown_bitrate': 0})
        # The count does not depend on the limit in force.
        default = upgrade_candidates(tracks)
        self.assertEqual(ids(default), ['aac'])
        self.assertEqual(default['counts'], raised['counts'])

    def test_unknown_bitrate_is_counted_and_never_listed_as_low_quality(self):
        tracks = [
            song('none', bitrate=None),
            song('zero', bitrate=0),
            song('text', bitrate='not recorded'),
            song('not-finite', bitrate=float('nan')),
            song('absent'),
            song('known', bitrate=96),
        ]
        del tracks[4]['bitrate']
        result = upgrade_candidates(tracks, max_bitrate=2000, min_plays=0)
        self.assertEqual(ids(result), ['known'])
        self.assertEqual(result['counts'], {'considered': 6, 'lossless': 0, 'unknown_bitrate': 5})

    def test_unknown_plays_are_not_counted_as_use(self):
        tracks = [song('unknown', play_count=None), song('never', play_count=0), song('often', play_count=12)]
        self.assertEqual(ids(upgrade_candidates(tracks)), ['often'])
        self.assertEqual(ids(upgrade_candidates(tracks, min_plays=1)), ['often'])
        # A minimum of zero asks for every low-bitrate track; unknown counts rank after known ones.
        self.assertEqual(ids(upgrade_candidates(tracks, min_plays=0)), ['often', 'never', 'unknown'])

    def test_minimum_rating_adds_highly_rated_tracks(self):
        tracks = [
            song('played', play_count=40, rating=1),
            song('loved', play_count=2, rating=5),
            song('liked', play_count=2, rating=4),
            song('unrated', play_count=2, rating=None),
            song('loved-unknown-plays', play_count=None, rating=5),
            song('loved-high-bitrate', play_count=2, rating=5, bitrate=320),
        ]
        self.assertEqual(ids(upgrade_candidates(tracks)), ['played'])
        self.assertEqual(ids(upgrade_candidates(tracks, min_rating=5)), ['played', 'loved', 'loved-unknown-plays'])
        self.assertEqual(
            ids(upgrade_candidates(tracks, min_rating=4)), ['played', 'loved', 'liked', 'loved-unknown-plays']
        )

    def test_ties_fall_back_to_rating_then_playlists_then_a_stable_name_order(self):
        tracks = [
            song('g', title='No rating', rating=None, playlists=['A', 'B', 'C', 'D']),
            song('d', title='Low rating', rating=2, playlists=['A', 'B', 'C']),
            # The titles would give the opposite order: the playlist count is compared first.
            song('h', title='Aaa unknown playlists', rating=4, playlists=None),
            song('c', title='Aardvark no playlist', rating=4, playlists=[]),
            song('b', title='Beta', rating=4, playlists=['A', 'B', 'C']),
            song('f', title='alpha', rating=4, playlists=['B', 'A', 'A', '']),
            song('a', title='alpha', rating=4, playlists=['A', 'B']),
            song('e', title='Most played', play_count=21, rating=0, playlists=[]),
        ]
        expected = ['e', 'b', 'a', 'f', 'c', 'h', 'd', 'g']
        self.assertEqual(ids(upgrade_candidates(tracks)), expected)
        self.assertEqual(ids(upgrade_candidates(list(reversed(tracks)))), expected)
        rows = {row['id']: row for row in upgrade_candidates(tracks)['candidates']}
        self.assertEqual(rows['f']['playlists'], 2)
        self.assertEqual(rows['c']['playlists'], 0)
        self.assertIsNone(rows['h']['playlists'])

    def test_no_playlist_is_unknown_where_membership_was_not_captured(self):
        # A capture without playlist tables records an empty list for every track. That is not "in no playlist".
        tracks = [song('none', playlists=[]), song('named', playlists=['A', 'B'], play_count=19)]
        unknown = {row['id']: row['playlists'] for row in upgrade_candidates(tracks, membership=False)['candidates']}
        self.assertEqual(unknown, {'none': None, 'named': 2})
        known = {row['id']: row['playlists'] for row in upgrade_candidates(tracks, membership=True)['candidates']}
        self.assertEqual(known, {'none': 0, 'named': 2})

    def test_empty_library(self):
        self.assertEqual(
            upgrade_candidates([]),
            {'candidates': [], 'counts': {'considered': 0, 'lossless': 0, 'unknown_bitrate': 0}},
        )

    def test_rows_carry_no_paths_and_tracks_stay_unchanged(self):
        track = song('a', current_path='/Music/a.mp3', original_path='/Old/a.mp3', title=None, format='')
        before = deepcopy(track)
        rows = upgrade_candidates([track])['candidates']
        self.assertEqual(
            rows,
            [
                {
                    'id': 'a',
                    'title': '',
                    'artist': 'Synthetic artist',
                    'format': '',
                    'bitrate': 128,
                    'play_count': 20,
                    'rating': 3,
                    'playlists': 1,
                }
            ],
        )
        self.assertEqual(track, before)


class ThresholdTests(unittest.TestCase):
    defaults = {'max_bitrate': 256, 'min_plays': 10, 'min_rating': None}

    def test_blank_values_use_the_defaults(self):
        self.assertEqual(checked_thresholds({}), self.defaults)
        self.assertEqual(checked_thresholds({'max_bitrate': '', 'min_plays': '', 'min_rating': ''}), self.defaults)

    def test_whole_numbers_inside_the_bounds_are_accepted(self):
        self.assertEqual(
            checked_thresholds({'max_bitrate': '1', 'min_plays': '0', 'min_rating': '1'}),
            {'max_bitrate': 1, 'min_plays': 0, 'min_rating': 1},
        )
        self.assertEqual(
            checked_thresholds({'max_bitrate': '2000', 'min_plays': '1000000', 'min_rating': '5'}),
            {'max_bitrate': 2000, 'min_plays': 1000000, 'min_rating': 5},
        )

    def test_values_outside_the_bounds_are_refused_in_plain_english(self):
        cases = (
            (
                'max_bitrate',
                ('0', '2001', '-1', '12.5', 'abc', 'nan', '1e3'),
                'Enter a maximum bitrate from 1 to 2000 kbps',
            ),
            ('min_plays', ('-1', '1000001', '1.5', 'many', 'inf'), 'Enter a minimum play count from 0 to 1000000'),
            ('min_rating', ('0', '6', '-1', '4.5', 'five'), 'Enter a minimum rating from 1 to 5 stars'),
        )
        for field, values, message in cases:
            for value in values:
                with self.subTest(field=field, value=value):
                    with self.assertRaises(ValueError) as raised:
                        checked_thresholds({field: value})
                    self.assertEqual(str(raised.exception), message)

    def test_offset_is_a_whole_non_negative_number(self):
        self.assertEqual(checked_offset(None), 0)
        self.assertEqual(checked_offset(''), 0)
        self.assertEqual(checked_offset('150'), 150)
        for value in ('-50', '1.5', 'next', 'nan'):
            with self.subTest(value=value):
                with self.assertRaises(ValueError) as raised:
                    checked_offset(value)
                self.assertEqual(str(raised.exception), 'Enter a whole, non-negative result offset')


class SpreadsheetCellTests(unittest.TestCase):
    def test_text_that_a_spreadsheet_would_run_gets_a_leading_apostrophe(self):
        for value in ('=1+1', '+SUM(1,2)', '-2+3', '@SUM(1,1)', ' =1+1', '﻿@SUM(1,1)', '​=1', '\tcmd', '\rcmd', '\ncmd'):
            with self.subTest(value=value):
                self.assertEqual(spreadsheet_cell(value), "'" + value)

    def test_ordinary_text_numbers_and_unknown_values_are_kept(self):
        for value in ('Plain title', 'A = B', 'Track - mix', 'user@example.invalid', '', ' spaced'):
            with self.subTest(value=value):
                self.assertEqual(spreadsheet_cell(value), value)
        self.assertEqual(spreadsheet_cell(None), '')
        self.assertEqual(spreadsheet_cell(-5), -5)
        self.assertEqual(spreadsheet_cell(128), 128)


class RouteTests(unittest.TestCase):
    route = '/api/collection/quality-upgrades'

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.data = self.root / 'work'
        self.data.mkdir()
        for name, value in (('DATA', self.data), ('active', None), ('sessions', {}), ('tasks', {})):
            patcher = patch.object(application, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.client = workspace_client(application)
        self.store = Store(self.data / 'workbench-sidecar.sqlite3')

    def save(self, tracks):
        saved = self.store.save_snapshot({'tracks': tracks, 'playlists': [], 'source_kind': 'test'}, 'Upgrades')
        return 'snapshot:' + saved['id']

    def get(self, source, suffix='', **values):
        return self.client.get(self.route + suffix, query_string={'source': source, **values})

    def test_a_saved_snapshot_lists_ranked_candidates_with_counts_and_no_paths(self):
        source = self.save(
            [
                song('second', play_count=11, current_path='/Music/second.mp3'),
                song('first', play_count=30, current_path='/Music/first.mp3'),
                song('lossless', format='FLAC', bitrate=None),
                song('unjudged', bitrate=None),
                song('fine', bitrate=320),
            ]
        )
        response = self.get(source)
        self.assertEqual(response.status_code, 200)
        result = response.json
        self.assertEqual([row['id'] for row in result['rows']], ['first', 'second'])
        self.assertEqual(result['counts'], {'considered': 5, 'lossless': 1, 'unknown_bitrate': 1})
        self.assertEqual(
            {key: result[key] for key in ('source', 'total', 'offset', 'page_size', 'max_bitrate', 'min_plays')},
            {'source': source, 'total': 2, 'offset': 0, 'page_size': 50, 'max_bitrate': 256, 'min_plays': 10},
        )
        self.assertIsNone(result['min_rating'])
        self.assertEqual(
            set(result['rows'][0]), {'id', 'title', 'artist', 'format', 'bitrate', 'play_count', 'rating', 'playlists'}
        )
        self.assertNotIn('/Music/', response.get_data(as_text=True))
        # A repeated read of an unchanged snapshot is cut from the ranking kept in memory.
        again = self.get(source)
        self.assertEqual((response.headers['X-Workbench-Cache'], again.headers['X-Workbench-Cache']), ('miss', 'hit'))
        self.assertEqual(again.json, result)

    def test_thresholds_from_the_request_are_applied_and_echoed(self):
        source = self.save([song('a', bitrate=320, play_count=2, rating=5), song('b', bitrate=192, play_count=4)])
        result = self.get(source, max_bitrate='320', min_plays='3', min_rating='5').json
        self.assertEqual([row['id'] for row in result['rows']], ['b', 'a'])
        self.assertEqual((result['max_bitrate'], result['min_plays'], result['min_rating']), (320, 3, 5))
        self.assertEqual(self.get(source, max_bitrate='200', min_plays='3').json['total'], 1)

    def test_a_source_capture_is_read_like_a_snapshot(self):
        folder = self.root / 'source'
        folder.mkdir()
        native_fixture(folder / 'master.db').close()
        identity = 'd' * 32
        analyze_folder(folder / 'master.db', self.data / 'analyzers' / identity, lambda *_: None)
        response = self.get('capture:' + identity)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json['counts'], {'considered': 2, 'lossless': 0, 'unknown_bitrate': 2})
        self.assertEqual(response.json['rows'], [])
        self.assertEqual(self.get('capture:' + identity).headers['X-Workbench-Cache'], 'hit')
        # A replaced capture document is a different collection: it is read and ranked again.
        document = stored_json.find(self.data / 'analyzers' / identity, 'comparison.json', 'metadata.json')
        value = stored_json.load(document)
        value['tracks'][0].update(bitrate=128, play_count=50)
        stored_json.save(document.parent, 'comparison.json', value)
        changed = self.get('capture:' + identity)
        self.assertEqual(changed.headers['X-Workbench-Cache'], 'miss')
        self.assertEqual([row['id'] for row in changed.json['rows']], [value['tracks'][0]['id']])
        self.assertEqual(changed.json['counts'], {'considered': 2, 'lossless': 0, 'unknown_bitrate': 1})
        # This database has no playlist tables, so membership is unknown, as in the statistics counters.
        self.assertIs(value['capabilities']['playlist_membership'], False)
        self.assertIsNone(changed.json['rows'][0]['playlists'])
        exported = list(csv.reader(StringIO(self.get('capture:' + identity, '.csv').data.decode('utf-8-sig'))))
        self.assertEqual(exported[1][-1], '')

    def test_only_a_saved_capture_or_snapshot_is_accepted_as_source(self):
        known = self.save([song('a')])
        sources = ('', 'workspace', 'snapshot:', 'capture:../outside', 'capture:' + 'f' * 32, 'snapshot:' + 'f' * 32)
        for suffix in ('', '.csv'):
            for source in sources:
                with self.subTest(suffix=suffix, source=source):
                    response = self.get(source, suffix)
                    self.assertEqual(response.status_code, 400)
                    self.assertIn('Choose a saved', response.json['error'])
            self.assertEqual(self.client.get(self.route + suffix).status_code, 400)
            self.assertEqual(self.get(known, suffix).status_code, 200)

    def test_candidates_are_paged_fifty_at_a_time_in_one_stable_order(self):
        source = self.save([song(f'{index:03}', play_count=500 - index) for index in range(120)])
        pages = [self.get(source, offset=offset).json for offset in (0, 50, 100, 150)]
        self.assertEqual([len(page['rows']) for page in pages], [50, 50, 20, 0])
        self.assertEqual([page['total'] for page in pages], [120] * 4)
        self.assertEqual([page['offset'] for page in pages], [0, 50, 100, 150])
        listed = [row['id'] for page in pages for row in page['rows']]
        self.assertEqual(listed, [f'{index:03}' for index in range(120)])
        for offset in ('-1', 'second', '2.5'):
            with self.subTest(offset=offset):
                response = self.get(source, offset=offset)
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.json['error'], 'Enter a whole, non-negative result offset')

    def test_pages_and_the_csv_share_one_ranking_and_stay_out_of_the_result_cache(self):
        source = self.save([song(f'{index:03}', play_count=500 - index) for index in range(120)])
        with patch('quality_upgrades.shared', wraps=quality_upgrades.shared) as read:
            pages = [self.get(source, offset=offset) for offset in (0, 50, 100, 0)]
            exported = self.get(source, '.csv')
            self.assertEqual(read.call_count, 1)
            self.assertEqual([page.headers['X-Workbench-Cache'] for page in pages], ['miss', 'hit', 'hit', 'hit'])
            self.assertEqual([len(page.json['rows']) for page in pages], [50, 50, 20, 50])
            self.assertEqual(pages[3].json, pages[0].json)
            self.assertEqual(len(exported.data.decode('utf-8-sig').splitlines()), 121)
            # Other limits are another list of the same collection.
            narrowed = self.get(source, min_plays='450')
            self.assertEqual((narrowed.headers['X-Workbench-Cache'], narrowed.json['total']), ('miss', 51))
            self.assertEqual(read.call_count, 2)
            self.assertEqual(self.get(source, min_plays='450', offset='50').json['rows'][0]['id'], '050')
            self.assertEqual(read.call_count, 2)
        # Paging far through a long list must not push other results out of the shared collection cache.
        with result_cache.connection(application) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM result_cache').fetchone()[0], 0)

    def test_only_the_latest_rankings_are_kept_and_clearing_the_caches_drops_them(self):
        source = self.save([song('a'), song('b', play_count=3)])
        kept = quality_upgrades.RANKINGS_KEPT
        limits = [str(value) for value in range(1, kept + 2)]
        with patch('quality_upgrades.shared', wraps=quality_upgrades.shared) as read:
            for value in limits:
                self.assertEqual(self.get(source, min_plays=value).headers['X-Workbench-Cache'], 'miss')
            self.assertEqual(read.call_count, kept + 1)
            # The latest lists are still held; the oldest one was dropped and is ranked again.
            for value in limits[1:]:
                self.assertEqual(self.get(source, min_plays=value).headers['X-Workbench-Cache'], 'hit')
            self.assertEqual(self.get(source, min_plays=limits[0]).headers['X-Workbench-Cache'], 'miss')
            self.assertEqual(self.get(source, min_plays=limits[0]).headers['X-Workbench-Cache'], 'hit')
            cleared = self.client.post(
                '/api/investigations/cache/clear', json={}, headers={'X-Workbench-Token': application.TOKEN}
            )
            self.assertEqual(cleared.status_code, 200)
            self.assertEqual(self.get(source, min_plays=limits[0]).headers['X-Workbench-Cache'], 'miss')

    def test_a_kept_list_and_cache_clearing_do_not_wait_while_another_list_is_ranked(self):
        source = self.save([song('a'), song('b', play_count=3)])
        self.assertEqual(self.get(source).headers['X-Workbench-Cache'], 'miss')
        real, reading, answered, outcome = quality_upgrades.shared, Event(), Event(), []

        def held_open(owner, wanted):
            reading.set()
            # The requests below must be answered while this list is still being read.
            outcome.append(answered.wait(10))
            return real(owner, wanted)

        def rank_other():
            response = workspace_client(application).get(self.route, query_string={'source': source, 'min_plays': '3'})
            outcome.append(response.headers['X-Workbench-Cache'])

        with patch('quality_upgrades.shared', held_open):
            other = Thread(target=rank_other)
            other.start()
            self.assertTrue(reading.wait(10))
            page = self.get(source)
            cleared = self.client.post(
                '/api/investigations/cache/clear', json={}, headers={'X-Workbench-Token': application.TOKEN}
            )
            answered.set()
            other.join()
        self.assertEqual((page.status_code, page.headers['X-Workbench-Cache']), (200, 'hit'))
        self.assertEqual(cleared.status_code, 200)
        self.assertEqual(outcome, [True, 'miss'])
        # A ranking that began before the caches were cleared is not kept.
        self.assertEqual(self.get(source, min_plays='3').headers['X-Workbench-Cache'], 'miss')

    def test_a_request_for_a_list_being_ranked_waits_for_that_ranking(self):
        source = self.save([song('a'), song('b')])
        real, reading, waiting, outcome = quality_upgrades.shared, Event(), Event(), []

        class Watched(Event):
            def wait(self, timeout=None):
                waiting.set()
                return super().wait(timeout)

        def held_open(owner, wanted):
            reading.set()
            # The second request is waiting for this ranking before it goes on.
            outcome.append(waiting.wait(10))
            return real(owner, wanted)

        def rank_first():
            response = workspace_client(application).get(self.route, query_string={'source': source})
            outcome.append(response.headers['X-Workbench-Cache'])

        with patch('quality_upgrades.shared', wraps=held_open) as read, patch('quality_upgrades.Event', Watched):
            first = Thread(target=rank_first)
            first.start()
            # The first request has claimed the ranking once it reads the library; the second must not rank again.
            self.assertTrue(reading.wait(10))
            second = self.get(source)
            first.join()
        self.assertEqual(read.call_count, 1)
        self.assertEqual(outcome, [True, 'miss'])
        self.assertEqual(second.headers['X-Workbench-Cache'], 'hit')
        self.assertEqual(second.json['total'], 2)

    def test_bad_thresholds_are_refused_before_the_collection_is_read(self):
        source = self.save([song('a')])
        cases = (
            ({'max_bitrate': '0'}, 'Enter a maximum bitrate from 1 to 2000 kbps'),
            ({'max_bitrate': '99999'}, 'Enter a maximum bitrate from 1 to 2000 kbps'),
            ({'min_plays': '-3'}, 'Enter a minimum play count from 0 to 1000000'),
            ({'min_plays': 'often'}, 'Enter a minimum play count from 0 to 1000000'),
            ({'min_rating': '9'}, 'Enter a minimum rating from 1 to 5 stars'),
        )
        for suffix in ('', '.csv'):
            for values, message in cases:
                with self.subTest(suffix=suffix, values=values):
                    with patch('quality_upgrades.shared') as read:
                        response = self.get(source, suffix, **values)
                    self.assertEqual(response.status_code, 400)
                    self.assertEqual(response.json['error'], message)
                    read.assert_not_called()

    def test_csv_holds_the_full_filtered_list_and_neutralizes_formulas(self):
        tracks = [song(f'{index:03}', play_count=500 - index) for index in range(60)]
        tracks[0].update(title='=HYPERLINK("https://example.invalid")', artist=' +SUM(1,2)')
        tracks[1].update(title='﻿@SUM(1,1)', artist='-2+3', format='-MP3')
        tracks[2].update(title='Plain, "quoted" title', playlists=['A', 'B'], rating=None)
        tracks.append(song('excluded', bitrate=320, play_count=900))
        tracks.append(song('rated', play_count=1, rating=5))
        source = self.save(tracks)
        response = self.get(source, '.csv')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.mimetype, 'text/csv')
        self.assertEqual(response.headers['Content-Disposition'], 'attachment; filename="quality-upgrades.csv"')
        self.assertTrue(response.data.startswith(b'\xef\xbb\xbf'))
        rows = list(csv.reader(StringIO(response.data.decode('utf-8-sig'), newline='')))
        self.assertEqual(
            rows[0], ['id', 'title', 'artist', 'format', 'bitrate_kbps', 'play_count', 'rating', 'playlists']
        )
        self.assertEqual(len(rows), 61)
        self.assertEqual([row[0] for row in rows[1:]], [f'{index:03}' for index in range(60)])
        self.assertEqual(rows[1][1:3], ['\'=HYPERLINK("https://example.invalid")', "' +SUM(1,2)"])
        self.assertEqual(rows[2][1:4], ["'﻿@SUM(1,1)", "'-2+3", "'-MP3"])
        self.assertEqual(rows[3], ['002', 'Plain, "quoted" title', 'Synthetic artist', 'MP3', '128', '498', '', '2'])
        self.assertFalse(any(cell.startswith(('=', '+', '-', '@')) for row in rows for cell in row))
        wider = self.get(source, '.csv', max_bitrate='320', min_plays='1', min_rating='5', offset='50')
        listed = [row[0] for row in csv.reader(StringIO(wider.data.decode('utf-8-sig'), newline=''))][1:]
        self.assertEqual(listed, ['excluded', *(f'{index:03}' for index in range(60)), 'rated'])


if __name__ == '__main__':
    unittest.main()

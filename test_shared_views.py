"""Views read one shared, frozen copy of a saved library; nothing they do can change it."""

from contextlib import contextmanager
import gc
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import app as application
import collection_sources
from collection_sources import resolve, shared
import collection_views
import insights_routes
from metadata_export import track
from onetagger_catalog_ids import save_catalog_ids
import reference_views
import result_cache
import shared_library
from shared_library import FrozenDict, FrozenList
import stored_json
from test_support import workspace_client
from workbench_store import Store


def library(count=12, scope='shared:library'):
    """An invented library with shared paths, repeated titles, playlists and saved history."""
    tracks = []
    for index in range(count):
        root = 'D:/Music/' if index % 2 else '/Volumes/USB/Music/'
        tracks.append(
            track(
                {
                    'id': str(index),
                    'title': 'Synthetic ' + str(index // 2),
                    'artist': 'Artist ' + str(index % 3),
                    'album': 'Album',
                    'genre': 'House',
                    'tonality': ('8A', 'Am', '')[index % 3],
                    'bpm': 120 + index,
                    'duration': 200 + index,
                    'rating': index % 6,
                    'play_count': index,
                    'year': 2000 + index,
                    'size_bytes': 4_000_000 + index,
                    'date_added': '2026-01-%02d' % (1 + index),
                    'current_path': root + 'Artist/' + str(index // 2) + '.flac',
                    'original_path': 'E:/Old/' + str(index) + '.flac',
                    'playlists': ['Warm-up'] if index % 2 else [],
                }
            )
        )
    return {
        'scope_key': scope,
        'source_kind': 'Synthetic shared library',
        'tracks': tracks,
        'playlists': [
            {'id': 'p1', 'name': 'Warm-up', 'tracks': ['1', '3', '5']},
            {'id': 'p2', 'name': 'Peak', 'tracks': ['3', '5', '7']},
        ],
        'histories': [
            {
                'id': 'h1',
                'name': 'Saved gig',
                'date': '2026-02-01',
                'entries': [{'track_id': '1', 'position': 1}, {'track_id': '2', 'position': 2}],
            }
        ],
        'capabilities': {
            'cue_positions': False,
            'playlist_order': True,
            'playlist_membership': True,
            'history_details': True,
            'history_order': True,
        },
    }


@contextmanager
def counted(owner, name):
    """Count the calls of ``owner.name`` while they still run."""
    original = getattr(owner, name)
    calls = []

    def counting(*args, **kwargs):
        calls.append(args)
        return original(*args, **kwargs)

    with patch.object(owner, name, counting):
        yield calls


def containers(value):
    if isinstance(value, dict):
        yield value
        for item in value.values():
            yield from containers(item)
    elif isinstance(value, list):
        yield value
        for item in value:
            yield from containers(item)


class SharedSourceTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.addCleanup(shared_library.clear)
        self.root = Path(temporary.name)
        self.owner = SimpleNamespace(DATA=self.root)
        self.store = Store(self.root / 'workbench-sidecar.sqlite3')
        self.library = library()
        self.identity = self.store.save_snapshot(self.library, 'Shared')['id']
        self.source = 'snapshot:' + self.identity

    def capture(self, identity='c' * 32, label='collection.xml', count=4):
        folder = self.root / 'analyzers' / identity
        stored_json.save(folder, 'metadata.json', library(count, 'capture:' + identity))
        (folder / 'report.json').write_text(
            json.dumps(
                {'id': identity, 'name': label, 'format': 'rekordbox XML', 'created': '2026-03-01T00:00:00+00:00'}
            ),
            encoding='utf-8',
        )
        return 'capture:' + identity

    def test_a_snapshot_is_decoded_once_and_every_reader_gets_the_same_frozen_library(self):
        with counted(Store, 'snapshot') as decodes:
            first = shared(self.owner, self.source)
            second = shared(self.owner, self.source)
        self.assertIs(second, first)
        self.assertEqual(len(decodes), 1)
        self.assertEqual(first, self.store.snapshot(self.identity))
        self.assertTrue(all(type(part) in (FrozenDict, FrozenList) for part in containers(first)))
        with self.assertRaises(TypeError):
            first['tracks'][0]['rating'] = 5
        with self.assertRaises(TypeError):
            first['tracks'].sort(key=lambda row: row['title'])
        with self.assertRaises(TypeError):
            first.update(id='changed')

    def test_resolve_still_returns_a_private_mutable_copy(self):
        kept = shared(self.owner, self.source)
        private = resolve(self.owner, self.source)
        self.assertIsNot(private, kept)
        self.assertTrue(all(type(part) in (dict, list) for part in containers(private)))
        private['tracks'][0]['title'] = 'Changed privately'
        private['tracks'].append({'id': 'extra'})
        private.update(label='Changed privately')
        self.assertEqual(kept, self.store.snapshot(self.identity))
        self.assertEqual(resolve(self.owner, self.source), self.store.snapshot(self.identity))
        self.assertIs(shared(self.owner, self.source), kept)

    def test_a_capture_is_shared_until_one_of_its_files_changes(self):
        source = self.capture()
        first = shared(self.owner, source)
        self.assertIs(shared(self.owner, source), first)
        self.assertIs(type(first), FrozenDict)
        self.assertIs(type(first['tracks'][0]), FrozenDict)
        self.assertEqual(first, resolve(self.owner, source))
        self.assertEqual(
            (first['scope_key'], first['source_capture'], first['label']),
            (source, 'c' * 32, 'collection.xml · rekordbox XML'),
        )
        self.capture(label='renamed.xml')
        second = shared(self.owner, source)
        self.assertIsNot(second, first)
        self.assertEqual(second['label'], 'renamed.xml · rekordbox XML')
        self.capture(label='renamed.xml', count=5)
        self.assertEqual(len(shared(self.owner, source)['tracks']), 5)

    def test_at_most_two_libraries_are_kept(self):
        others = [
            'snapshot:' + self.store.save_snapshot(library(3, 'scope:' + str(n)), 'Other')['id'] for n in range(2)
        ]
        with counted(Store, 'snapshot') as decodes:
            first = shared(self.owner, self.source)
            shared(self.owner, others[0])
            self.assertIs(shared(self.owner, self.source), first)
            shared(self.owner, others[1])
            self.assertEqual(len(decodes), 3)
            # The least recently used library left; the other two are still shared.
            self.assertIs(shared(self.owner, self.source), first)
            shared(self.owner, others[1])
            self.assertEqual(len(decodes), 3)
            shared(self.owner, others[0])
            self.assertEqual(len(decodes), 4)

    def test_the_same_source_in_another_data_directory_is_a_different_library(self):
        with tempfile.TemporaryDirectory() as other:
            Store(Path(other) / 'workbench-sidecar.sqlite3').save_snapshot(library(2), 'Elsewhere')
            with self.assertRaisesRegex(ValueError, 'Choose a saved Library lab snapshot'):
                shared(SimpleNamespace(DATA=Path(other)), self.source)
        self.assertEqual(len(shared(self.owner, self.source)['tracks']), 12)

    def test_an_unknown_source_is_refused_as_resolve_refuses_it(self):
        for source in (
            'snapshot:' + 'f' * 32,
            'snapshot:',
            'capture:' + 'd' * 32,
            'capture:../x',
            'elsewhere',
            '',
            None,
            7,
        ):
            with self.subTest(source=source):
                with self.assertRaises(ValueError) as private:
                    resolve(self.owner, source)
                with self.assertRaises(ValueError) as kept:
                    shared(self.owner, source)
                self.assertEqual(str(kept.exception), str(private.exception))

    def test_a_deleted_snapshot_is_refused_although_it_was_shared(self):
        shared(self.owner, self.source)
        with self.store.connection() as db:
            db.execute('DELETE FROM snapshots WHERE id=?', (self.identity,))
        with self.assertRaisesRegex(ValueError, 'Choose a saved Library lab snapshot'):
            shared(self.owner, self.source)

    def test_the_loaded_workspace_is_captured_privately_each_time(self):
        session = {'id': 'w1', 'name': 'Loaded', 'catalog': object()}
        owner = SimpleNamespace(DATA=self.root, current=lambda: session)
        with patch.object(
            collection_sources,
            'capture_workspace',
            lambda catalog, scope: {'scope_key': scope, 'tracks': [{'id': 'a'}]},
        ):
            first = shared(owner, 'workspace')
            second = shared(owner, 'workspace')
        self.assertIsNot(second, first)
        self.assertIs(type(first), dict)
        self.assertEqual(
            first, {'scope_key': 'session:w1', 'tracks': [{'id': 'a'}], 'label': 'Loaded', 'captured': None}
        )

    def test_stamp_identifies_saved_evidence_without_decoding_it(self):
        capture = self.capture()
        with counted(Store, 'snapshot') as decodes, counted(stored_json, 'load') as reads:
            mark = collection_sources.stamp(self.owner, self.source)
            capture_mark = collection_sources.stamp(self.owner, capture)
            self.assertEqual(collection_sources.stamp(self.owner, self.source), mark)
            self.assertIsNone(collection_sources.stamp(self.owner, 'snapshot:' + 'f' * 32))
            self.assertIsNone(collection_sources.stamp(self.owner, 'capture:' + 'd' * 32))
            self.assertIsNone(collection_sources.stamp(self.owner, 'workspace'))
        self.assertEqual((decodes, reads), ([], []))
        with self.store.connection() as db:
            digest = db.execute('SELECT digest FROM snapshots WHERE id=?', (self.identity,)).fetchone()[0]
        self.assertEqual(mark, ('snapshot', digest))
        self.assertEqual(capture_mark[0], 'capture')
        self.capture(label='renamed.xml')
        self.assertNotEqual(collection_sources.stamp(self.owner, capture), capture_mark)

    def test_clearing_the_result_caches_forgets_shared_libraries(self):
        first = shared(self.owner, self.source)
        result_cache.clear(self.owner)
        with counted(Store, 'snapshot') as decodes:
            second = shared(self.owner, self.source)
        self.assertIsNot(second, first)
        self.assertEqual(len(decodes), 1)

    def test_working_edits_are_never_part_of_a_shared_library(self):
        kept = shared(self.owner, self.source)
        self.store.save_override(kept['scope_key'], '1', 'rating', 5, kept['tracks'][1]['rating'])
        self.assertIs(shared(self.owner, self.source), kept)
        self.assertEqual(kept['tracks'][1]['rating'], 1)
        working = self.store.effective(kept)
        self.assertEqual((working['tracks'][1]['rating'], working['metadata_overrides_applied']), (5, 1))
        self.assertTrue(all(type(part) in (dict, list) for part in containers(working)))
        self.assertEqual(kept, self.store.snapshot(self.identity))


class SharedViewTests(unittest.TestCase):
    """Each converted endpoint answers from the frozen library: a change to it would raise and fail the request."""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.addCleanup(shared_library.clear)
        self.root = Path(temporary.name)
        self.data = self.root / 'work'
        for name, value in [('DATA', self.data), ('sessions', {}), ('active', None), ('tasks', {})]:
            patcher = patch.object(application, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        for target in ('cloud_analysis.provider_context', 'collection_views.playback_roots'):
            patcher = patch(target, return_value=[])
            patcher.start()
            self.addCleanup(patcher.stop)
        self.store = Store(self.data / 'workbench-sidecar.sqlite3')
        self.library = library()
        # Two records of one recorded path with different sizes, and two real files with the same tags.
        for identity, size in (('same-a', 100), ('same-b', 200)):
            self.library['tracks'].append(
                track(
                    {
                        'id': identity,
                        'title': 'Same path',
                        'artist': 'Twin',
                        'duration': 300,
                        'size_bytes': size,
                        'current_path': 'D:/Music/Shared/same.flac',
                    }
                )
            )
        for identity in ('file-a', 'file-b'):
            path = self.root / (identity + '.wav')
            path.write_bytes(b'tiny synthetic audio bytes')
            self.library['tracks'].append(
                track(
                    {'id': identity, 'title': 'Same file', 'artist': 'Twin', 'duration': 10, 'current_path': str(path)}
                )
            )
        self.library['analysis_folder_bytes'] = {'PIONEER/USBANLZ/P001/0001': 10, 'PIONEER/USBANLZ/P001/0002': 20}
        self.library['asset_references'] = []
        self.library['capabilities']['analysis_references'] = True
        self.identity = self.store.save_snapshot(self.library, 'Shared views')['id']
        self.source = 'snapshot:' + self.identity
        self.capture = 'capture:' + 'c' * 32
        folder = self.data / 'analyzers' / ('c' * 32)
        stored_json.save(folder, 'metadata.json', library(6, self.capture))
        (folder / 'report.json').write_text(
            json.dumps(
                {
                    'id': 'c' * 32,
                    'name': 'collection.xml',
                    'format': 'rekordbox XML',
                    'created': '2026-03-01T00:00:00+00:00',
                }
            ),
            encoding='utf-8',
        )
        self.client = workspace_client(application)
        self.headers = {'X-Workbench-Token': application.TOKEN}

    def read(self, url, query=None, *, method='GET', source=None, **options):
        """Answer one request from the library that is already shared, without a private decode."""
        source = source or self.source
        kept = shared(application, source)
        self.assertIs(type(kept), FrozenDict)
        self.assertIs(type(kept['tracks']), FrozenList)
        self.assertIs(type(kept['tracks'][0]), FrozenDict)
        with counted(Store, 'snapshot') as decodes, counted(stored_json, 'load') as reads:
            response = self.client.open(url, method=method, query_string=query, **options)
        self.assertEqual(response.status_code, 200, (url, query, response.get_data(as_text=True)[:400]))
        self.assertEqual((len(decodes), len(reads)), (0, 0), (url, query))
        self.assertIs(shared(application, source), kept)
        return response

    def assert_unchanged(self):
        self.assertEqual(shared(application, self.source), self.store.snapshot(self.identity))
        self.assertEqual(shared(application, self.capture), resolve(application, self.capture))

    def test_displayed_stars_are_read_and_edited_against_the_shared_library(self):
        query = [('source', self.source), ('track_id', '1'), ('track_id', '4')]
        rows = self.read('/api/ratings', query).json
        self.assertEqual(
            [(row['track_id'], row['captured'], row['staged']) for row in rows['rows']],
            [('1', 1, False), ('4', 4, False)],
        )
        body = {
            'source': self.source,
            'track_id': '1',
            'captured': 1,
            'value': 5,
            'edit_revision': rows['edit_revision'],
        }
        saved = self.read('/api/ratings', method='POST', json=body, headers=self.headers).json
        self.assertEqual((saved['value'], saved['captured'], saved['staged']), (5, 1, True))
        again = self.read('/api/ratings', query).json
        self.assertEqual([(row['value'], row['staged']) for row in again['rows']], [(5, True), (4, False)])
        body = {'source': self.source, 'track_id': '1', 'captured': 1, 'edit_revision': again['edit_revision']}
        reset = self.read('/api/ratings', method='DELETE', json=body, headers=self.headers).json
        self.assertEqual((reset['value'], reset['staged']), (1, False))
        rows = self.read('/api/ratings', [('source', self.capture), ('track_id', '2')], source=self.capture).json
        self.assertEqual(rows['rows'][0]['captured'], 2)
        self.assert_unchanged()

    def test_library_lab_tables_details_and_history_read_the_shared_library(self):
        self.store.save_override(self.library['scope_key'], '3', 'genre', 'Techno', 'House')
        page = self.read('/api/lab/tracks', {'snapshot': self.identity}).json
        self.assertEqual((page['total'], len(page['rows']), page['override_fields']), (16, 16, 1))
        self.assertEqual(page['rows'][3]['overrides']['genre']['value'], 'Techno')
        self.assertEqual(page['rows'][3]['original']['genre'], 'House')
        ordered = self.read('/api/lab/tracks', {'snapshot': self.identity, 'sort': 'genre', 'direction': 'desc'}).json
        self.assertEqual(ordered['rows'][0]['original']['id'], '3')
        found = self.read('/api/lab/tracks', {'snapshot': self.identity, 'q': 'synthetic 4'}).json
        self.assertEqual([row['original']['id'] for row in found['rows']], ['8', '9'])
        exact = self.read('/api/lab/tracks', {'snapshot': self.identity, 'q': 'library-id:same-a'}).json
        self.assertEqual([row['original']['id'] for row in exact['rows']], ['same-a'])
        detail = self.read('/api/lab/track', {'snapshot': self.identity, 'track_id': '3'}).json
        self.assertEqual(
            (detail['original']['title'], detail['overrides']['genre']['value']), ('Synthetic 1', 'Techno')
        )
        history = self.read('/api/lab/history', {'snapshot': self.identity}).json
        self.assertEqual(
            (history['sessions_total'], history['entries_total'], history['addition_dates']['tracks']), (1, 2, 16)
        )
        session = self.read(
            '/api/lab/history/h1', {'snapshot': self.identity, 'sort': 'title', 'direction': 'desc'}
        ).json
        self.assertEqual([row['track_id'] for row in session['rows']], ['2', '1'])
        self.read('/api/lab/history/h1/download', {'snapshot': self.identity})
        history = self.read('/api/lab/history', {'snapshot': self.capture}, source=self.capture).json
        self.assertEqual(history['addition_dates']['tracks'], 6)
        self.assert_unchanged()

    def test_library_intelligence_views_and_their_reports_read_the_shared_library(self):
        options = self.read('/api/intelligence/options', {'snapshot': self.identity}).json
        self.assertEqual([row['id'] for row in options['playlists']], ['p1', 'p2'])
        self.assertTrue(options['history_order'])
        overlap = self.read(
            '/api/intelligence/playlists', {'snapshot': self.identity, 'playlist': 'p1', 'minimum': 0}
        ).json
        self.assertEqual([(row['id'], row['common_tracks']) for row in overlap['rows']], [('p2', 2)])
        contents = self.read(
            '/api/intelligence/contents',
            {'snapshot': self.identity, 'playlist': 'p1', 'sort': 'title', 'direction': 'desc'},
        ).json
        self.assertEqual(contents['total'], 3)
        lenses = self.read('/api/intelligence/lenses', {'snapshot': self.identity, 'lens': 'unfiled'}).json
        self.assertGreater(lenses['total'], 0)
        session = self.read('/api/intelligence/session', {'snapshot': self.identity, 'history': 'h1'}).json
        self.assertEqual(session['total'], 2)
        report = self.read(
            '/api/intelligence/report',
            method='POST',
            headers=self.headers,
            json={'kind': 'contents', 'snapshot': self.identity, 'playlist': 'p1'},
        ).json
        self.assertEqual(report['rows'], 3)
        # A capture is named by its source; the reader adds that name to its own copy of the top level.
        options = self.read('/api/intelligence/options', {'snapshot': self.capture}, source=self.capture).json
        self.assertEqual([row['id'] for row in options['playlists']], ['p1', 'p2'])
        contents = self.read(
            '/api/intelligence/contents', {'snapshot': self.capture, 'playlist': 'p1'}, source=self.capture
        ).json
        self.assertEqual(contents['total'], 3)
        self.assertNotIn('id', shared(application, self.capture))
        self.assert_unchanged()

    def test_file_health_counts_the_tracks_of_an_unscanned_shared_library(self):
        page = self.read('/api/file-health', {'source': self.source}).json
        self.assertEqual((page['source_total'], page['scan_state'], page['rows']), (16, 'not_started', []))
        page = self.read('/api/file-health', {'source': self.capture}, source=self.capture).json
        self.assertEqual(page['source_total'], 6)
        self.assert_unchanged()

    def test_quality_upgrade_candidates_are_ranked_from_the_shared_library(self):
        limits = {'max_bitrate': '2000', 'min_plays': '0'}
        ranked = self.read('/api/collection/quality-upgrades', {'source': self.source, **limits})
        self.assertEqual((ranked.json['counts']['considered'], ranked.headers['X-Workbench-Cache']), (16, 'miss'))
        ranked = self.read('/api/collection/quality-upgrades', {'source': self.capture, **limits}, source=self.capture)
        self.assertEqual(ranked.json['counts']['considered'], 6)
        listing = self.read('/api/collection/quality-upgrades.csv', {'source': self.source, 'min_plays': '1'})
        self.assertEqual(listing.mimetype, 'text/csv')
        self.assert_unchanged()

    def test_collection_statistics_and_references_read_the_shared_library(self):
        statistics = self.read('/api/collection/statistics', {'source': self.source}).json
        self.assertEqual(statistics['counters']['total'], 16)
        inventory = self.read('/api/collection/analysis-inventory', {'source': self.source}).json
        self.assertEqual(inventory['count'], 2)
        for query in (
            {},
            {'group_by': 'folder'},
            {'group_by': 'cloud', 'sort': 'size', 'direction': 'desc'},
            {'mode': 'changed'},
            {'mode': 'shared_path'},
            {'q': 'synthetic 3'},
            {'q': 'key:8A'},
            {'hide_metadata_sidecars': '1', 'provider': 'other'},
        ):
            with self.subTest(query=query):
                page = self.read('/api/collection/references', {'source': self.source, **query}).json
                self.assertEqual(page['source_tracks'], 16)
                self.assertEqual(
                    page['total'],
                    {'changed': 12, 'shared_path': 2, 'synthetic 3': 2, 'key:8A': 8}.get(
                        query.get('mode') if 'mode' in query else query.get('q'), 16
                    ),
                )
        page = self.read('/api/collection/references', {'source': self.capture}, source=self.capture).json
        self.assertEqual(page['total'], 6)
        self.assert_unchanged()

    def test_duplicate_facets_lists_and_details_read_the_shared_library(self):
        facets = self.read('/api/collection/duplicate-facets', {'source': self.source}).json
        self.assertEqual(
            (
                facets['basis_counts']['path'],
                facets['basis_counts']['metadata'],
                facets['basis_counts']['stale_path'],
                facets['basis_counts']['relative_path'],
            ),
            (1, 2, 1, 6),
        )
        for basis in collection_views.DUPLICATE_BASES:
            with self.subTest(basis=basis):
                groups = self.read(
                    '/api/collection/duplicates', {'source': self.source, 'basis': basis, 'sort': 'root_count', 'q': ''}
                ).json
                self.assertEqual(groups['groups'], facets['basis_counts'][basis])
                for row in groups['rows'][:2]:
                    detail = self.read(
                        '/api/collection/duplicates/' + row['id'], {'source': self.source, 'basis': basis}
                    ).json
                    self.assertEqual(detail['count'], row['count'])
        hidden = self.read(
            '/api/collection/duplicates',
            {
                'source': self.source,
                'basis': 'metadata',
                'q': 'twin',
                'hide_metadata_sidecars': '1',
                'confidence': 'metadata_duration',
            },
        ).json
        self.assertLessEqual(hidden['groups'], 2)
        self.assert_unchanged()

    def test_duplicate_reviews_and_recorded_roots_are_checked_against_the_shared_library(self):
        query = {'source': self.source, 'basis': 'path'}
        row = self.read('/api/collection/duplicates', query).json['rows'][0]
        reviewed = self.read(
            '/api/collection/duplicates/' + row['id'] + '/review',
            method='POST',
            headers=self.headers,
            json={'source': self.source, 'basis': 'path', 'status': 'keep_separate'},
        ).json
        self.assertEqual(reviewed, {'saved': True, 'source_writes': False})
        self.assertEqual(self.read('/api/collection/duplicates', query).json['rows'][0]['review'], 'keep_separate')
        roots = self.read(
            '/api/collection/duplicate-roots',
            method='POST',
            headers=self.headers,
            json={'source': self.source, 'roots': ['D:/Music']},
        ).json
        self.assertEqual(roots['roots'], ['D:/Music'])
        relative = self.read('/api/collection/duplicates', {'source': self.source, 'basis': 'relative_path'}).json
        self.assertEqual(relative['custom_roots'], ['D:/Music'])
        self.assert_unchanged()

    def test_audio_bytes_of_a_shared_duplicate_group_are_compared_in_the_job(self):
        jobs = []

        def launch(work, message, *, local_only, on_finished, **_kwargs):
            jobs.append(work(lambda *_: None))
            on_finished('complete')
            return 'test-job'

        query = {'source': self.source, 'basis': 'metadata', 'q': 'same file'}
        row = self.read('/api/collection/duplicates', query).json['rows'][0]
        with patch.object(application, 'launch', launch):
            started = self.read(
                '/api/collection/duplicates/' + row['id'] + '/verify-bytes',
                query,
                method='POST',
                json={'budget_mib': 64},
                headers=self.headers,
            ).json
        self.assertEqual(started, {'job': 'test-job'})
        self.assertEqual((jobs[0]['status'], jobs[0]['file_count']), ('identical', 2))
        self.assert_unchanged()

    def test_dj_insights_build_their_index_from_the_shared_library(self):
        options = self.read('/api/insights/options', {'snapshot': self.identity, 'key_notation': 'alpha'}).json
        self.assertEqual((options['entries'], options['history_sessions']), (16, 1))
        tracks = self.read('/api/insights/tracks', {'snapshot': self.identity}).json
        self.assertEqual(tracks['scope_stats']['entries'], 16)
        self.assert_unchanged()

    def test_the_header_context_is_read_from_the_shared_library(self):
        self.store.set_setting('collection_context', self.source)
        info = self.read('/api/journeys').json
        self.assertEqual(
            (info['selected'], info['context']['tracks'], info['context']['label']), (self.source, 16, 'Shared views')
        )
        chosen = self.read(
            '/api/journeys/context',
            method='POST',
            json={'source': self.capture},
            headers=self.headers,
            source=self.capture,
        ).json
        self.assertEqual((chosen['tracks'], chosen['scope_key']), (6, self.capture))
        self.assert_unchanged()

    def pages(self, **query):
        """Every File references page for one set of arguments, five rows at a time."""
        rows, offset = [], 0
        while True:
            page = self.read('/api/collection/references', {'source': self.source, **query, 'offset': offset}).json
            rows.extend(page['rows'])
            offset += 5
            if offset >= page['total']:
                return rows, page

    def test_a_later_file_references_page_slices_the_list_classified_for_the_first(self):
        with counted(reference_views, 'reference_rows') as classified:
            whole = self.read(
                '/api/collection/references', {'source': self.source, 'sort': 'size', 'direction': 'desc'}
            ).json
            self.assertEqual((len(whole['rows']), whole['page_size'], len(classified)), (16, 100, 1))
        with (
            patch.object(collection_views, 'REFERENCE_PAGE_SIZE', 5),
            counted(reference_views, 'reference_rows') as classified,
        ):
            rows, last = self.pages(sort='size', direction='desc')
            self.assertEqual(len(classified), 0)
            self.assertEqual(rows, whole['rows'])
            self.assertEqual(
                (last['offset'], last['total'], last['tracks'], last['source_tracks'], last['page_size']),
                (15, 16, 16, 16, 5),
            )
            for name in ('counts', 'cloud', 'sidecars', 'key_counts', 'changed', 'missing_path', 'sort', 'direction'):
                self.assertEqual(last[name], whole[name], name)
            # Other arguments are another list; the two most recent stay.
            grouped, _ = self.pages(group_by='folder')
            self.assertEqual(len(classified), 1)
            self.assertEqual(
                sorted({row['group']['key']: row['group']['count'] for row in grouped}.values()), [2, 2, 6, 6]
            )
            new_page = {'source': self.source, 'offset': 3}
            self.read('/api/collection/references', {**new_page, 'sort': 'size', 'direction': 'desc'})
            self.read('/api/collection/references', {**new_page, 'group_by': 'folder'})
            self.assertEqual(len(classified), 1)
            # A third list replaces the least recently used one, which is then classified again.
            self.pages(mode='changed')
            self.read('/api/collection/references', {**new_page, 'offset': 4, 'group_by': 'folder'})
            self.assertEqual(len(classified), 2)
            self.read('/api/collection/references', {**new_page, 'offset': 4, 'sort': 'size', 'direction': 'desc'})
            self.assertEqual(len(classified), 3)
        self.assert_unchanged()

    def test_file_references_are_classified_again_when_their_evidence_changes(self):
        with (
            patch.object(collection_views, 'REFERENCE_PAGE_SIZE', 5),
            counted(reference_views, 'reference_rows') as classified,
        ):
            first, _ = self.pages()
            self.assertEqual(len(classified), 1)
            self.assertEqual(first[6]['catalog_ids'], {})
            # A confirmed catalogue ID changes what a row shows and what a search finds.
            save_catalog_ids(self.store, self.library, first[6]['id'], 'beatport', '123456', None, 0)
            second, _ = self.pages()
            self.assertEqual(len(classified), 2)
            self.assertEqual(second[6]['catalog_ids']['beatport']['track_id'], '123456')
            # A saved audio folder mapping changes the cloud location of a recorded path.
            self.store.set_setting(
                'audio_paths:' + self.library['scope_key'],
                [{'recorded_root': 'D:/Music', 'local_root': str(self.root)}],
            )
            self.pages()
            self.assertEqual(len(classified), 3)
            # Another library with the same arguments is a different list.
            other = 'snapshot:' + self.store.save_snapshot(library(7, 'scope:other'), 'Other')['id']
            page = self.client.get('/api/collection/references', query_string={'source': other, 'offset': 5})
            self.assertEqual((page.status_code, page.json['total'], len(page.json['rows'])), (200, 7, 2))
            self.assertEqual(len(classified), 4)
            self.pages()
            self.assertEqual(len(classified), 4)
            # Clearing the result caches forgets the kept lists as well.
            result_cache.clear(application)
            self.pages()
            self.assertEqual(len(classified), 5)

    def test_a_search_page_finds_confirmed_catalogue_ids_on_every_page(self):
        save_catalog_ids(self.store, self.library, '9', 'beatport', '777001', None, 0)
        with patch.object(collection_views, 'REFERENCE_PAGE_SIZE', 5):
            rows, page = self.pages(q='synthetic')
        self.assertEqual(page['total'], 12)
        self.assertEqual(
            {row['id']: row['catalog_ids'].get('beatport', {}).get('track_id') for row in rows}['9'], '777001'
        )
        found = self.read('/api/collection/references', {'source': self.source, 'q': '777001'}).json
        self.assertEqual([row['id'] for row in found['rows']], ['9'])

    def test_a_repeated_argument_is_answered_from_the_list_of_the_value_that_is_read(self):
        # The first value of a repeated argument is the one read, whatever the order of the others.
        url = '/api/collection/references?source=' + self.source
        with counted(reference_views, 'reference_rows') as classified:
            first = self.client.get(url + '&mode=changed&mode=all&offset=0').json
            second = self.client.get(url + '&mode=all&mode=changed&offset=1').json
            self.assertEqual((first['mode'], first['total'], first['offset']), ('changed', 12, 0))
            self.assertEqual((second['mode'], second['total'], second['offset']), ('all', 16, 1))
            self.assertEqual(len(classified), 2)
            # A default that is spelled out, or an argument that is not read, asks for the same list.
            spelled = self.client.get(url + '&mode=all&group_by=none&sort=title&direction=asc&unread=1&offset=2').json
            self.assertEqual((spelled['total'], spelled['offset'], spelled['rows']), (16, 2, second['rows'][1:]))
            self.assertEqual(len(classified), 2)

    def test_a_library_that_cannot_be_identified_is_classified_for_each_page(self):
        # A row without a digest has no mark, so nothing derived from it is kept.
        with self.store.connection() as db:
            db.execute('UPDATE snapshots SET digest=NULL WHERE id=?', (self.identity,))
        with (
            patch.object(collection_views, 'REFERENCE_PAGE_SIZE', 5),
            counted(reference_views, 'reference_rows') as classified,
        ):
            first = self.client.get('/api/collection/references', query_string={'source': self.source})
            second = self.client.get('/api/collection/references', query_string={'source': self.source, 'offset': 15})
        self.assertEqual((first.status_code, second.status_code), (200, 200))
        self.assertEqual((len(first.json['rows']), len(second.json['rows']), second.json['total']), (5, 1, 16))
        self.assertEqual(len(classified), 2)

    def test_first_views_are_built_while_the_cycle_collector_is_paused(self):
        # A first view allocates rows for the whole library; the collector would walk them and the kept
        # library again and again. It is restored when the view is built, also when the request is refused.
        seen = {}

        def watched(owner, name, label):
            original = getattr(owner, name)

            def watching(*args, **kwargs):
                seen.setdefault(label, []).append(gc.isenabled())
                return original(*args, **kwargs)

            return patch.object(owner, name, watching)

        self.addCleanup(gc.enable)
        with (
            watched(insights_routes, 'InsightIndex', 'DJ insights index'),
            watched(reference_views, 'reference_rows', 'File references list'),
            watched(collection_views, 'usb_candidates', 'duplicate facets'),
        ):
            for url, query, status in (
                ('/api/insights/options', {'snapshot': self.identity}, 200),
                ('/api/collection/references', {'source': self.source}, 200),
                ('/api/collection/references', {'source': self.source, 'mode': 'unsupported'}, 400),
                ('/api/collection/duplicate-facets', {'source': self.source}, 200),
            ):
                response = self.client.get(url, query_string=query)
                self.assertEqual(response.status_code, status, url)
                self.assertTrue(gc.isenabled(), url)
        self.assertEqual(
            seen, {'DJ insights index': [False], 'File references list': [False, False], 'duplicate facets': [False]}
        )

    def test_the_first_reader_decodes_and_later_views_reuse_that_library(self):
        with counted(Store, 'snapshot') as decodes:
            for url, query in (
                ('/api/journeys/context', None),
                ('/api/collection/references', {'source': self.source}),
                ('/api/ratings', [('source', self.source), ('track_id', '1')]),
                ('/api/lab/tracks', {'snapshot': self.identity}),
                ('/api/intelligence/options', {'snapshot': self.identity}),
                ('/api/insights/options', {'snapshot': self.identity}),
                ('/api/collection/duplicate-facets', {'source': self.source}),
            ):
                options = (
                    {'method': 'POST', 'json': {'source': self.source}, 'headers': self.headers}
                    if query is None
                    else {}
                )
                response = self.client.open(url, query_string=query, **options)
                self.assertEqual(response.status_code, 200, url)
        self.assertEqual(len(decodes), 1)


if __name__ == '__main__':
    unittest.main()

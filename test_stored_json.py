"""Stored library documents are compressed; documents from earlier versions stay readable."""

from hashlib import sha256
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from metadata_export import track
import stored_json
from workbench_store import Store, encoded


def library(tracks=400):
    return {
        'scope_key': 'capture:' + 'a' * 32,
        'source_capture': 'a' * 32,
        'playlists': [],
        'tracks': [
            track(
                {
                    'id': str(n),
                    'title': 'Synthetic title ' + str(n),
                    'artist': 'Synthetic artist',
                    'current_path': 'D:/Music/Synthetic artist/' + str(n) + '.flac',
                }
            )
            for n in range(tracks)
        ],
    }


class StoredDocumentTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def test_a_saved_document_is_compressed_and_reads_back_unchanged(self):
        value = library()
        path = stored_json.save(self.root, 'metadata.json', value)
        self.assertEqual(path, self.root / 'metadata.json.gz')
        self.assertEqual([p.name for p in self.root.iterdir()], ['metadata.json.gz'])
        self.assertLess(path.stat().st_size, len(encoded(value).encode()) / 4)
        self.assertEqual(stored_json.load(path), value)
        self.assertEqual(stored_json.load(stored_json.find(self.root, 'comparison.json', 'metadata.json')), value)

    def test_saving_again_replaces_the_document_and_leaves_no_partial_file(self):
        stored_json.save(self.root, 'metadata.json', library(3))
        stored_json.save(self.root, 'metadata.json', library(5))
        self.assertEqual([p.name for p in self.root.iterdir()], ['metadata.json.gz'])
        self.assertEqual(len(stored_json.load(self.root / 'metadata.json.gz')['tracks']), 5)

    def test_streamed_rows_are_deterministic_and_partial_writes_never_replace_the_capture(self):
        value = {'tracks': [{'id': '1', 'title': '日本語 🎧', 'tags': ['a', 'b']}], 'playlists': [], 'version': None}
        path = stored_json.save(self.root, 'metadata.json', value, stream_rows=True)
        original = path.read_bytes()
        self.assertEqual(stored_json.load(path), value)
        stored_json.save(self.root, 'metadata.json', value, stream_rows=True)
        self.assertEqual(path.read_bytes(), original)
        with self.assertRaises(TypeError):
            stored_json.save(self.root, 'metadata.json', {'tracks': [*value['tracks'], object()]}, stream_rows=True)
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(list(self.root.iterdir()), [path])

    def test_a_plain_document_from_an_earlier_version_still_reads(self):
        value = library(3)
        (self.root / 'metadata.json').write_text(json.dumps(value), encoding='utf-8')
        self.assertEqual(stored_json.find(self.root, 'comparison.json', 'metadata.json'), self.root / 'metadata.json')
        self.assertEqual(stored_json.load(self.root / 'metadata.json'), value)

    def test_find_follows_the_order_of_names_and_reports_absence(self):
        self.assertIsNone(stored_json.find(self.root, 'comparison.json', 'metadata.json'))
        (self.root / 'metadata.json').write_text('{}', encoding='utf-8')
        stored_json.save(self.root, 'comparison.json', {'kind': 'comparison'})
        self.assertEqual(stored_json.find(self.root, 'comparison.json', 'metadata.json').name, 'comparison.json.gz')
        self.assertEqual(stored_json.find(self.root, 'metadata.json').name, 'metadata.json')
        # A folder is never taken for a document.
        (self.root / 'report.json').mkdir()
        self.assertIsNone(stored_json.find(self.root, 'report.json'))

    def test_packed_text_round_trips_and_earlier_plain_text_passes_through(self):
        text = encoded(library(50))
        packed = stored_json.pack(text)
        # The packed form is text, so a row that holds it can still be archived as JSON.
        self.assertIsInstance(packed, str)
        self.assertEqual(json.loads(json.dumps(packed)), packed)
        self.assertLess(len(packed), len(text.encode()) / 4)
        self.assertEqual(stored_json.unpack(packed), text)
        self.assertEqual(stored_json.unpack(text), text)
        self.assertEqual(stored_json.unpack('{}'), '{}')
        self.assertIsNone(stored_json.unpack(None))
        with self.assertRaises(ValueError):
            stored_json.unpack(packed[:-8])

    def test_a_form_from_a_later_release_is_reported_as_such(self):
        for stored in ('z2:AAAA', 'q12:payload', 'Z1:AAAA'):
            with self.subTest(stored=stored), self.assertRaisesRegex(ValueError, 'newer Library Workbench; update'):
                stored_json.unpack(stored)
        with self.assertRaisesRegex(ValueError, 'damaged'):
            stored_json.unpack('z1:AAAA')
        self.assertEqual(stored_json.unpack(' \n{"a":1}'), ' \n{"a":1}')
        for name, data in (
            ('zstd', b'\x28\xb5\x2f\xfd' + b'\0' * 8),
            ('prefix', b'n2:payload'),
            ('xz', b'\xfd7zXZ\0'),
            ('bzip2', b'BZh91AY&SY'),
            ('lz4', b'\x04\x22\x4d\x18\x64\x40'),
        ):
            path = self.root / (name + '.json')
            path.write_bytes(data)
            with self.subTest(name=name), self.assertRaises(stored_json.NewerFormat):
                stored_json.load(path)

    def test_a_damaged_document_is_not_reported_as_written_by_a_newer_release(self):
        # An update would not open these: a file of NUL bytes left by a crash, or JSON saved as UTF-16.
        for name, data in (('zeros', b'\0' * 64), ('utf16', '{"a": 1}'.encode('utf-16')), ('binary', b'\x89PNG')):
            path = self.root / (name + '.json')
            path.write_bytes(data)
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, '^A stored library document is damaged$'):
                stored_json.load(path)
        for stored in ('\0' * 16, '\ufffd{}'):
            with (
                self.subTest(stored=stored),
                self.assertRaisesRegex(ValueError, '^A stored library document is damaged$'),
            ):
                stored_json.unpack(stored)
        self.assertEqual(stored_json.unpack('\ufeff{}'), '\ufeff{}')
        self.assertEqual(stored_json.unpack(''), '')
        (self.root / 'plain.json').write_text('\n  [1, null, true]', encoding='utf-8')
        self.assertEqual(stored_json.load(self.root / 'plain.json'), [1, None, True])


class SnapshotPayloadTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.store = Store(Path(temporary.name) / 'workbench-sidecar.sqlite3')

    def row(self, identity):
        with self.store.connection() as db:
            return db.execute(
                'SELECT digest,payload,typeof(payload) AS kind,length(payload) AS size FROM snapshots WHERE id=?',
                (identity,),
            ).fetchone()

    def test_a_saved_snapshot_is_stored_compressed_and_its_digest_names_the_document(self):
        value = library()
        saved = self.store.save_snapshot(value, 'Synthetic')
        row = self.row(saved['id'])
        loaded = self.store.snapshot(saved['id'])
        self.assertEqual(loaded['tracks'], value['tracks'])
        self.assertEqual((loaded['id'], loaded['label']), (saved['id'], 'Synthetic'))
        document = encoded(loaded)
        self.assertEqual(row['kind'], 'text')
        self.assertFalse(row['payload'].startswith('{'))
        self.assertLess(row['size'], len(document.encode()) / 4)
        # The digest is still the hash of the document itself, whatever its stored form.
        self.assertEqual(row['digest'], sha256(document.encode()).hexdigest())
        self.assertEqual(saved['digest'], row['digest'])

    def test_a_snapshot_saved_as_text_by_an_earlier_version_still_loads(self):
        value = dict(library(3), id='b' * 32, label='Earlier', saved_at='2026-01-01T00:00:00+00:00')
        document = encoded(value)
        with self.store.connection() as db:
            db.execute(
                'INSERT INTO snapshots VALUES (?,?,?,?,?,?,?)',
                (
                    'b' * 32,
                    'Earlier',
                    value['saved_at'],
                    None,
                    value['scope_key'],
                    sha256(document.encode()).hexdigest(),
                    document,
                ),
            )
        self.assertEqual(self.row('b' * 32)['kind'], 'text')
        self.assertEqual(self.store.snapshot('b' * 32), value)

    def test_one_key_of_a_stored_snapshot_can_be_read_in_sql_from_either_form(self):
        saved = self.store.save_snapshot(library(3), 'Synthetic')
        document = encoded(dict(library(3), id='c' * 32, label='Earlier', saved_at='2026-01-01T00:00:00+00:00'))
        with self.store.connection() as db:
            db.execute(
                'INSERT INTO snapshots VALUES (?,?,?,?,?,?,?)',
                ('c' * 32, 'Earlier', 'now', None, 'scope', 'digest', document),
            )
            found = [
                row[0]
                for row in db.execute(
                    "SELECT json_extract(stored_text(payload),'$.source_capture') FROM snapshots WHERE id IN (?,?) ORDER BY id",
                    (saved['id'], 'c' * 32),
                )
            ]
        self.assertEqual(found, ['a' * 32, 'a' * 32])

    def test_a_snapshot_from_a_later_release_is_listed_and_reported_when_opened(self):
        saved = self.store.save_snapshot(library(3), 'Synthetic')
        with self.store.connection() as db:
            db.execute(
                'INSERT INTO snapshots(id,label,created,source_kind,scope_key,digest,payload) VALUES (?,?,?,?,?,?,?)',
                ('e' * 32, 'Later', 'now', None, 'scope', 'digest', 'z2:AAAA'),
            )
            found = dict(
                db.execute("SELECT id,json_extract(stored_text(payload),'$.source_capture') FROM snapshots").fetchall()
            )
        self.assertEqual(found, {saved['id']: 'a' * 32, 'e' * 32: None})
        self.assertEqual({row['id'] for row in self.store.snapshots()}, {saved['id'], 'e' * 32})
        with self.assertRaisesRegex(ValueError, 'written by a newer Library Workbench; update to open it'):
            self.store.snapshot('e' * 32)


class CompressedCaptureTests(unittest.TestCase):
    """A collection XML analysed by this version, seen through the application's own routes."""

    def setUp(self):
        import app
        from test_support import workspace_client
        from xml_analysis import analyze_xml

        self.app = app
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        for name, value in (
            ('DATA', self.root),
            ('active', None),
            ('sessions', {}),
            ('tasks', {}),
            ('discover_locations', lambda: {'found': [], 'candidates': [], 'cloud_locations': []}),
        ):
            patcher = patch.object(app, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.identity = 'd' * 32
        source = self.root / 'collection.xml'
        source.write_text(
            '<DJ_PLAYLISTS><COLLECTION>'
            '<TRACK TrackID="1" Name="One" Artist="A" TotalTime="200" Location="file://localhost/D:/Music/one.flac"/>'
            '<TRACK TrackID="2" Name="Two" Artist="B" Location="file://localhost/D:/Music/two.flac"/>'
            '</COLLECTION></DJ_PLAYLISTS>',
            encoding='utf-8',
        )
        self.folder = self.root / 'analyzers' / self.identity
        analyze_xml(source, self.folder, lambda *_: None, 'summer.xml')
        self.client = workspace_client(app)

    def test_the_library_document_is_written_once(self):
        self.assertEqual(sorted(p.name for p in self.folder.iterdir()), ['metadata.json.gz', 'report.json'])

    def test_listings_offer_the_capture(self):
        reports = self.client.get('/api/analyzer').json['reports']
        self.assertEqual([(r['id'], r['metadata_available']) for r in reports], [(self.identity, True)])
        self.assertIn(self.identity, [s['id'] for s in self.client.get('/api/quick-export').json['sources']])
        self.assertIn('capture:' + self.identity, [s['id'] for s in self.client.get('/api/journeys').json['sources']])
        self.assertIn(self.identity, [s['id'] for s in self.client.get('/api/lab').json['sources']])

    def test_views_read_the_capture_and_cache_against_its_document(self):
        query = {'source': 'capture:' + self.identity}
        first = self.client.get('/api/collection/statistics', query_string=query)
        self.assertEqual((first.status_code, first.json['counters']['total']), (200, 2))
        self.assertEqual(first.headers['X-Workbench-Cache'], 'miss')
        self.assertEqual(
            self.client.get('/api/collection/statistics', query_string=query).headers['X-Workbench-Cache'], 'hit'
        )
        chosen = self.client.post('/api/journeys/context', json=query, headers={'X-Workbench-Token': self.app.TOKEN})
        self.assertEqual(
            (chosen.status_code, chosen.json['tracks'], chosen.json['label']),
            (200, 2, 'summer.xml · rekordbox (version unspecified) XML metadata'),
        )
        status = self.client.get('/api/library-preparation', query_string=query)
        self.assertEqual((status.status_code, status.json['scope']), (200, 'capture:' + self.identity))
        # A replaced document is a different capture state for the result cache.
        value = stored_json.load(self.folder / 'metadata.json.gz')
        value['tracks'] = value['tracks'][:1]
        stored_json.save(self.folder, 'metadata.json', value)
        again = self.client.get('/api/collection/statistics', query_string=query)
        self.assertEqual((again.headers['X-Workbench-Cache'], again.json['counters']['total']), ('miss', 1))

    def test_views_report_a_document_from_a_later_release(self):
        with Store(self.root / 'workbench-sidecar.sqlite3').connection() as db:
            db.execute(
                'INSERT INTO snapshots(id,label,created,source_kind,scope_key,digest,payload) VALUES (?,?,?,?,?,?,?)',
                ('e' * 32, 'Later', 'now', None, 'snapshot:' + 'e' * 32, 'digest', 'z2:AAAA'),
            )
        (self.folder / 'metadata.json.gz').unlink()
        (self.folder / 'metadata.json').write_bytes(b'\x28\xb5\x2f\xfd' + b'\0' * 8)
        for path, query in (
            ('/api/lab/tracks', {'snapshot': 'e' * 32}),
            ('/api/collection/statistics', {'source': 'snapshot:' + 'e' * 32}),
            ('/api/collection/duplicates', {'source': 'snapshot:' + 'e' * 32}),
            ('/api/collection/statistics', {'source': 'capture:' + self.identity}),
        ):
            with self.subTest(path=path, query=query):
                response = self.client.get(path, query_string=query)
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.json['error'], stored_json.NEWER)
        self.assertIn('e' * 32, [row['id'] for row in self.client.get('/api/lab').json['snapshots']])


if __name__ == '__main__':
    unittest.main()


class TopLevelKeyTests(unittest.TestCase):
    """#282: one short key of a stored snapshot is read without building the whole document."""

    def test_the_value_matches_a_full_parse_in_both_stored_forms(self):
        text = encoded(library(50))
        for stored in (stored_json.pack(text), text, json.dumps(library(5), indent=2)):
            with self.subTest(form=stored[:3]):
                self.assertEqual(stored_json.top_level_string(stored, 'source_capture'), (True, 'a' * 32))

    def test_an_absent_key_and_a_null_value_read_as_none(self):
        document = library(3)
        document.pop('source_capture')
        self.assertEqual(
            stored_json.top_level_string(stored_json.pack(encoded(document)), 'source_capture'), (True, None)
        )
        document['source_capture'] = None
        self.assertEqual(
            stored_json.top_level_string(stored_json.pack(encoded(document)), 'source_capture'), (True, None)
        )

    def test_a_key_that_also_appears_inside_a_value_is_left_to_a_full_parse(self):
        document = library(3)
        document['tracks'][0]['source_capture'] = 'b' * 32
        self.assertEqual(
            stored_json.top_level_string(stored_json.pack(encoded(document)), 'source_capture'), (False, None)
        )

    def test_a_form_from_a_later_release_or_damaged_text_is_reported(self):
        with self.assertRaises(stored_json.NewerFormat):
            stored_json.top_level_string('z2:AAAA', 'source_capture')
        with self.assertRaisesRegex(ValueError, 'damaged'):
            stored_json.top_level_string('z1:not base64!', 'source_capture')

    def test_reading_one_key_of_a_large_library_holds_far_less_than_the_document(self):
        import tracemalloc

        text = encoded(library(20000))
        stored = stored_json.pack(text)
        tracemalloc.start()
        try:
            self.assertEqual(stored_json.top_level_string(stored, 'source_capture'), (True, 'a' * 32))
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
        self.assertLess(peak, len(text) // 4, (peak, len(text)))

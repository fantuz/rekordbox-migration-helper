"""Report row limits, and report pages that stay quick at any size. All data is invented."""

from contextlib import closing
from hashlib import sha256
import inspect
import json
import math
from pathlib import Path
import sqlite3
import tempfile
import time
import tracemalloc
import unittest
from unittest.mock import patch
from uuid import uuid4

import analysis_audit
import app as application
import lab_routes
import report_pages
import stems_cache
from analysis_audit import audit_assets
from result_order import page_result
from source_insights import source_insights
from stems_cache import provider_report
from stems_eligibility import context, eligibility
from stems_formats import REPORT_FILTERS
from stems_report import stems_report
from test_stems_followup import MODEL, write_cache
from test_support import workspace_client
from workbench_store import Store, encoded

ALLOWED_SORT = ('section', 'severity', 'validation', 'title', 'artist', 'detail', 'track_id', *REPORT_FILTERS)
LIMIT = 50_000


def save_like_480984a(store, kind, sources, summary, rows):
    """Write a report exactly as Library Workbench 480984a did: rows only, no stored facets."""
    identity = uuid4().hex
    with store.connection() as db:
        db.execute(
            'INSERT INTO reports VALUES (?,?,?,?,?)',
            (identity, kind, '2026-12-01T00:00:00+00:00', encoded(sources), encoded(summary)),
        )
        db.executemany(
            'INSERT INTO report_rows VALUES (?,?,?,?,?,?,?)',
            (
                (
                    identity,
                    n,
                    row.get('section', 'info'),
                    row.get('severity', 'info'),
                    str(row.get('track_id', '')),
                    str(row).casefold(),
                    encoded(row),
                )
                for n, row in enumerate(rows)
            ),
        )
    return identity


def expected_page(store, identity, args, full=False):
    """Today's answer: every matching row read, sorted and sliced in Python."""
    result = store.report(
        identity,
        args.get('offset', 0),
        args.get('section', ''),
        args.get('q', ''),
        True,
        severity=args.get('severity', ''),
        validation=args.get('validation', ''),
        **{field: args.get(field, '') for field in REPORT_FILTERS},
    )
    return page_result(result, args, ALLOWED_SORT, full=full)


def expected_download(store, identity, args):
    return json.dumps(expected_page(store, identity, args, full=True), ensure_ascii=False, indent=2).encode()


TEXT = ['ß', 'ẞ', 'SS', 'ss', 'Zebra', 'zebra', 'éclair', 'Eclair', '日本 <mix>', 'Ελληνικά', 'Русский', 'العربية']
ODD = [None, '', 0, 7, -3, 2**70, 1.5, -0.0, 1e16, True, False, [1, 'b'], {'k': 'v'}, ' lead', 'None', 'true']


def mixed_rows(count, odd):
    """Rows with repeated, missing, empty and non-text values in every sortable and filterable field."""
    values = TEXT + (ODD if odd else ['Alpha', 'alpha', 'Beta', 'Ω'])
    choices = {field: (*options, 'legacy-unmapped') for field, options in REPORT_FILTERS.items()}
    sections = ['analysis_format', 'native_fields', 'stems_cache', 'Ünïcode section']
    validations = ['recognized', 'corrupt', 'unsupported', 'not_checked', 'other']
    if odd:
        sections += [None, 5, 1.5, True]
        validations += [None, 1, True, 2.5]
    rows = []
    for i in range(count):
        row = {
            'section': sections[i % len(sections)],
            'severity': ('info', 'review', 'error', 'other')[i % 4],
            'title': values[i % len(values)],
            'artist': values[(i * 3) % len(values)],
            'detail': values[(i * 5 + 1) % len(values)],
            'track_id': values[(i * 7 + 2) % len(values)] if odd else f'id-{i % 40}',
            'validation': validations[i % len(validations)],
        }
        for n, (field, options) in enumerate(choices.items()):
            row[field] = options[(i + n) % len(options)]
        if odd:
            row['provider'] = [None, 3, True, 'rbstemsplus', 'recordbox'][i % 5]
            if i % 9 == 0:
                del row['section']
            if i % 11 == 0:
                del row['severity']
            if i % 13 == 0:
                del row['title'], row['validation']
            if i % 17 == 0:
                row['severity'] = None
        row['n'] = i
        rows.append(row)
    return rows


class SharedLimitTests(unittest.TestCase):
    def test_every_findings_cap_defaults_to_the_shared_limit(self):
        from report_limits import REPORT_ROW_LIMIT

        self.assertEqual(REPORT_ROW_LIMIT, LIMIT)
        for function in (source_insights, eligibility, provider_report, audit_assets, stems_report):
            with self.subTest(function=function.__name__):
                self.assertEqual(inspect.signature(function).parameters['max_rows'].default, LIMIT)

    def test_source_insights_keeps_fifty_thousand_findings_and_counts_the_next(self):
        evidence = {'artist_roles': {}, 'fields': {'ReleaseDate': {'captured': True, 'raw': '2020'}}, 'units': {}}
        tracks = [{'id': str(i), 'title': f'Invented {i}', 'native_evidence': evidence} for i in range(LIMIT)]
        summary, rows = source_insights({'tracks': tracks, 'playlists': []})
        self.assertEqual((summary['findings'], len(rows), summary['row_limit']), (LIMIT, LIMIT, LIMIT))
        self.assertTrue(summary['findings_complete'])
        self.assertEqual(summary['omitted_by_section'], {})
        smart = {'id': 'smart', 'name': 'Invented smart list', 'smart': True, 'smart_definition': None}
        summary, rows = source_insights({'tracks': tracks, 'playlists': [smart]})
        self.assertEqual((summary['findings'], summary['retained_findings'], len(rows)), (LIMIT + 1, LIMIT, LIMIT))
        self.assertFalse(summary['findings_complete'])
        self.assertEqual(summary['smart_rules_not_checked'], 1)
        self.assertEqual(summary['omitted_by_section'], {'smart_playlist': 1})
        self.assertEqual(rows[-1]['track_id'], str(LIMIT - 1))

    def test_stems_eligibility_keeps_fifty_thousand_rows_and_counts_every_track(self):
        tracks = [{'id': str(i), 'title': f'Invented {i}', 'current_path': '/invented/a.wav'} for i in range(LIMIT + 1)]
        profile = context({'enabled': 'enabled', 'mode': 'performance'})
        summary, rows = eligibility({'tracks': tracks}, profile)
        self.assertEqual((summary['tracks'], summary['retained_findings'], len(rows)), (LIMIT + 1, LIMIT, LIMIT))
        self.assertEqual((summary['eligible_candidates'], summary['row_limit']), (LIMIT + 1, LIMIT))
        self.assertFalse(summary['findings_complete'])
        summary, rows = eligibility({'tracks': tracks[:LIMIT]}, profile)
        self.assertTrue(summary['findings_complete'])
        self.assertEqual(len(rows), LIMIT)

    def test_provider_cache_keeps_fifty_thousand_chunk_rows_and_counts_the_next(self):
        rows = []
        for i in range(LIMIT + 1):
            key = sha256(str(i).encode()).hexdigest()
            for suffix, kind, extra in (
                ('.flac', 'rbstems_flac', {'frames': 4410}),
                ('.desc', 'rbstems_descriptor', {'descriptor_frames': 1}),
            ):
                rows.append(
                    {
                        'format': kind,
                        'validation': 'recognized',
                        'detail': '',
                        '_archive_scope': '',
                        '_source': f'/invented/rbstemsplus/{MODEL}/{key[:2]}/{key}{suffix}',
                        **extra,
                    }
                )
        reports, summary = provider_report(rows, [], context(), lambda *_: None, time.monotonic() + 600)
        self.assertEqual(len(reports), LIMIT)
        self.assertEqual(summary['chunk_sets_present'], LIMIT + 1)
        self.assertEqual(
            (summary['findings'], summary['retained_findings'], summary['row_limit']), (LIMIT + 1, LIMIT, LIMIT)
        )
        self.assertFalse(summary['findings_complete'])
        self.assertFalse(summary['deadline_reached'])


class ProviderLimitTests(unittest.TestCase):
    """The row limit only stops keeping rows. Chunks and manifest entries are still counted."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.audio = self.root / 'audio'
        self.audio.mkdir()
        self.keys = [sha256(f'invented {i}'.encode()).hexdigest() for i in range(8)]
        self.cache = write_cache(self.root / 'RB Stems Plus Cache.noindex', self.keys)
        self.meta = self.root / 'metadata'
        self.meta.mkdir()
        lines = [f'rbstemsplus-manifest 1\nhelper 1.0\nmodel {MODEL}\nplaylist invented\nrate 1 0.1 1\n']
        for i in range(3):
            source = self.audio / f'invented {i}.wav'
            source.write_bytes(b'invented source metadata only')
            stamp = source.stat()
            lines.append(f'file {stamp.st_size} {stamp.st_mtime_ns} 1 1 {source}\n{self.keys[i]}\n')
        # Bytes, not text: text mode writes \r\n on Windows, and the manifest reader refuses a carriage return.
        (self.meta / 'invented.manifest').write_bytes(''.join(lines).encode('utf-8'))

    def audit(self, **kwargs):
        paths = [str(p) for p in (self.cache, self.meta, self.audio)]
        return audit_assets({}, paths, lambda *_: None, inspect=True, **kwargs)

    def test_counters_continue_past_the_row_limit(self):
        complete = self.audit()[0]['format_inspection']['provider_cache']
        self.assertEqual(complete['chunk_sets_present'], 8)
        self.assertEqual(complete['manifest_associations_consistent'], 3)
        self.assertEqual((complete['findings'], complete['retained_findings']), (11, 11))
        self.assertTrue(complete['findings_complete'])
        summary, rows = self.audit(max_rows=5)
        provider = summary['format_inspection']['provider_cache']
        self.assertEqual(provider['chunk_sets_present'], 8)
        self.assertEqual(provider['manifest_associations_consistent'], 3)
        self.assertEqual((provider['findings'], provider['retained_findings'], provider['row_limit']), (11, 5, 5))
        self.assertFalse(provider['findings_complete'])
        self.assertFalse(provider['deadline_reached'])
        self.assertTrue(summary['inventory_complete'])
        self.assertFalse(summary['deadline_reached'])
        self.assertEqual(len([r for r in rows if r['section'] in ('stems_cache_chunk', 'stems_preparation')]), 5)

    def test_a_deadline_is_reported_and_never_looks_like_an_empty_cache(self):
        original = stems_cache.provider_report

        def late(rows, roots, profile, progress, deadline, **kwargs):
            return original(rows, roots, profile, progress, time.monotonic() - 1, **kwargs)

        with patch.object(analysis_audit, 'provider_report', late):
            summary, _ = self.audit()
        provider = summary['format_inspection']['provider_cache']
        self.assertTrue(provider['deadline_reached'])
        self.assertFalse(provider['findings_complete'])
        self.assertTrue(summary['deadline_reached'])
        self.assertFalse(summary['inventory_complete'])
        self.assertTrue(any('time' in warning.casefold() for warning in summary['scope_warnings']))

    def test_an_inventory_stopped_by_the_time_budget_reports_the_deadline(self):
        for inspected in (False, True):
            summary, _ = audit_assets(
                {}, [str(self.cache)], lambda *_: None, inspect=inspected, allow_empty=True, max_seconds=0
            )
            self.assertFalse(summary['inventory_complete'], inspected)
            self.assertTrue(summary['deadline_reached'], inspected)
            self.assertTrue(any('budget' in warning for warning in summary['scope_warnings']), inspected)
        # The entry budget is not a deadline: the inventory is incomplete, and the deadline was not reached.
        summary, _ = audit_assets({}, [str(self.cache)], lambda *_: None, allow_empty=True, max_files=1)
        self.assertFalse(summary['inventory_complete'])
        self.assertFalse(summary['deadline_reached'])

    def test_a_source_check_stopped_by_the_deadline_is_reported(self):
        snapshot = {'tracks': [{'id': 'a', 'current_path': str(self.audio / 'invented 0.wav')}]}
        original = stems_cache.recordbox_source_matches
        saved = self.root / 'Recordbox'
        saved.mkdir()
        from test_asset_formats import stems_bytes

        (saved / ('0123456789abcdef01234567-htdemucs.stems')).write_bytes(stems_bytes())

        def late(snapshot, rows, folders, progress, deadline, **kwargs):
            return original(snapshot, rows, folders, progress, time.monotonic() - 1, **kwargs)

        with patch.object(analysis_audit, 'recordbox_source_matches', late):
            summary, _ = audit_assets(
                snapshot, [str(saved)], lambda *_: None, inspect=True, recordbox_sources=[self.audio]
            )
        matches = summary['format_inspection']['recordbox_source_matches']
        self.assertTrue(matches['deadline_reached'])
        self.assertFalse(matches['source_check_complete'])
        self.assertTrue(summary['deadline_reached'])
        self.assertTrue(any('time' in warning.casefold() for warning in summary['scope_warnings']))

    def test_stems_report_passes_one_limit_to_every_capped_step(self):
        tracks = [{'id': str(i), 'title': f'Invented {i}', 'current_path': '/invented/a.wav'} for i in range(9)]
        summary, rows = stems_report(
            {'tracks': tracks}, [str(self.cache), str(self.meta)], {}, lambda *_: None, max_rows=4
        )
        self.assertEqual(summary['stems_eligibility']['row_limit'], 4)
        self.assertEqual(summary['format_inspection']['provider_cache']['row_limit'], 4)
        self.assertEqual(len([r for r in rows if r['section'] == 'stems_eligibility']), 4)


class ReportPageTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        for name, value in (('DATA', self.root), ('sessions', {}), ('active', None)):
            patcher = patch.object(application, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.store = Store(self.root / 'workbench-sidecar.sqlite3')
        self.client = workspace_client(application)

    def get(self, identity, download=False, **args):
        path = '/api/lab/reports/' + identity + ('/download' if download else '')
        return self.client.get(path, query_string=args)

    def assert_same(self, identity, args):
        response = self.get(identity, **args)
        self.assertEqual(response.status_code, 200, (args, response.json))
        expected = json.loads(json.dumps(expected_page(self.store, identity, args)))
        self.assertEqual(response.json, expected, args)
        return response.json

    def plans(self, total, facets):
        plans = []
        for sort in ('', *ALLOWED_SORT):
            for direction in ('asc', 'desc'):
                for offset in sorted({0, 50, max(0, total - 50), max(0, total - 1), total, total + 7}):
                    plans.append({'sort': sort, 'direction': direction, 'offset': offset})
        for row in facets['sections']:
            if row['section'] is not None:
                plans.append({'section': row['section'], 'sort': 'title', 'direction': 'desc'})
                plans.append({'section': row['section'], 'offset': 50})
        for value in ('info', 'review', 'error'):
            plans.append({'severity': value, 'offset': 50})
        for value in ('recognized', 'corrupt', 'unsupported', 'not_checked'):
            plans.append({'validation': value})
            plans.append({'validation': value, 'sort': 'artist', 'offset': 20})
        for field, choices in REPORT_FILTERS.items():
            for value in choices:
                plans.append({field: value})
                plans.append({field: value, 'offset': 10, 'sort': 'detail', 'direction': 'desc'})
        for query in ('ß', 'ss', 'none', '日本', 'zz-no-such-finding', '1', 'true', "'", '[1'):
            plans.append({'q': query})
            plans.append({'q': query, 'sort': 'track_id', 'offset': 50})
        plans += [
            {'q': 'a', 'section': 'native_fields', 'sort': 'section'},
            {'validation': 'recognized', 'severity': 'info', 'offset': 3},
            {'provider': 'rbstemsplus', 'cache_state': 'present', 'sort': 'validation', 'direction': 'desc'},
            {'validation': 'corrupt', 'eligibility': 'candidate', 'q': 'e', 'offset': 1},
        ]
        return plans

    def check_equivalence(self, odd):
        rows = mixed_rows(263, odd)
        earlier = save_like_480984a(self.store, 'formats', ['invented'], {'rows': []}, rows)
        current = self.store.save_report('formats', ['invented'], {'rows': []}, rows)['id']
        facets = expected_page(self.store, earlier, {})
        self.assertEqual(facets['total'], len(rows))
        for args in self.plans(len(rows), facets):
            with self.subTest(args=args):
                old = self.assert_same(earlier, args)
                new = self.assert_same(current, args)
                for key in ('rows', 'total', 'sections', 'validations', 'filter_facets'):
                    self.assertEqual(old[key], new[key], key)

    def test_pages_totals_and_facets_match_the_earlier_reading_for_text_values(self):
        self.check_equivalence(odd=False)

    def test_pages_totals_and_facets_match_the_earlier_reading_for_mixed_values(self):
        self.check_equivalence(odd=True)

    def test_download_is_streamed_and_equal_to_the_earlier_document(self):
        rows = mixed_rows(263, True)
        for identity in (
            save_like_480984a(self.store, 'formats', ['invented'], {'rows': [], 'note': '"rows": []'}, rows),
            self.store.save_report('formats', ['invented'], {'rows': [], 'note': '"rows": []'}, rows)['id'],
            self.store.save_report('empty', [], {}, [])['id'],
        ):
            for args in (
                {},
                {'sort': 'title', 'direction': 'desc'},
                {'validation': 'recognized'},
                {'q': 'ß', 'sort': 'artist'},
                {'section': 'native_fields', 'offset': 50},
                {'q': 'zz-no-such-finding'},
                {'provider': 'rbstemsplus', 'severity': 'review'},
            ):
                with self.subTest(identity=identity, args=args):
                    response = self.get(identity, download=True, **args)
                    self.assertEqual(response.status_code, 200)
                    # A streamed body has no length to announce before its first piece.
                    self.assertNotIn('Content-Length', response.headers)
                    self.assertEqual(response.mimetype, 'application/json')
                    self.assertEqual(
                        response.headers['Content-Disposition'], 'attachment; filename="library-lab-report.json"'
                    )
                    self.assertEqual(response.get_data(), expected_download(self.store, identity, args))

    def test_sorted_pages_and_downloads_need_no_newer_sqlite_than_the_app_already_uses(self):
        # The Linux build links the SQLite of its build image; the -> operator needs SQLite 3.38, NULLS LAST 3.30.
        statements = []
        reader = report_pages.open_reader

        def traced(*args, **options):
            db = reader(*args, **options)
            db.set_trace_callback(statements.append)
            return db

        identity = self.store.save_report('formats', [], {}, mixed_rows(120, True))['id']
        with patch('report_pages.open_reader', traced):
            for args in (
                {'sort': 'title'},
                {'sort': 'title', 'direction': 'desc', 'offset': 100},
                {'sort': 'detail', 'q': 'e', 'offset': 50},
            ):
                self.assert_same(identity, args)
            args = {'sort': 'artist', 'direction': 'desc'}
            self.assertEqual(
                self.get(identity, download=True, **args).get_data(), expected_download(self.store, identity, args)
            )
        text = '\n'.join(statements)
        self.assertIn('report_sort_key', text)
        self.assertNotIn('->', text)
        self.assertNotIn('NULLS', text.upper())

    def test_facets_are_stored_with_a_new_report_and_added_once_to_an_earlier_one(self):
        rows = mixed_rows(120, False)
        current = self.store.save_report('formats', [], {}, rows)['id']
        earlier = save_like_480984a(self.store, 'formats', [], {}, rows)

        def stored(identity):
            with self.store.connection() as db:
                row = db.execute('SELECT facets FROM report_facets WHERE report_id=?', (identity,)).fetchone()
            return json.loads(row[0]) if row else None

        self.assertIsNotNone(stored(current))
        self.assertLess(len(encoded(stored(current))), 2048)
        self.assertIsNone(stored(earlier))
        self.assert_same(earlier, {'sort': 'title'})
        self.assertEqual(stored(earlier), stored(current))
        with patch('report_pages.compute_facets', side_effect=AssertionError('computed twice')):
            self.assert_same(earlier, {'validation': 'corrupt'})
            self.assert_same(current, {'validation': 'corrupt'})

    def test_an_earlier_report_opens_while_another_write_holds_the_database(self):
        identity = save_like_480984a(self.store, 'formats', [], {}, mixed_rows(80, False))
        with closing(sqlite3.connect(self.store.path, timeout=0)) as writer:
            writer.execute('BEGIN IMMEDIATE')
            started = time.monotonic()
            self.assert_same(identity, {})
            self.assertLess(time.monotonic() - started, 10)
            writer.rollback()
        with self.store.connection() as db:
            self.assertIsNone(db.execute('SELECT 1 FROM report_facets WHERE report_id=?', (identity,)).fetchone())
        self.assert_same(identity, {'offset': 50})
        with self.store.connection() as db:
            self.assertIsNotNone(db.execute('SELECT 1 FROM report_facets WHERE report_id=?', (identity,)).fetchone())

    def test_a_sidecar_from_an_earlier_version_gains_the_facets_table(self):
        path = self.root / 'workbench-sidecar.sqlite3'
        path.unlink()
        for suffix in ('-wal', '-shm'):
            Path(str(path) + suffix).unlink(missing_ok=True)
        with closing(sqlite3.connect(path)) as db:
            db.executescript(
                'CREATE TABLE reports(id TEXT PRIMARY KEY,kind TEXT,created TEXT,sources TEXT,summary TEXT);'
                'CREATE TABLE report_rows(report_id TEXT,ordinal INTEGER,section TEXT,severity TEXT,track_id TEXT,'
                'search_text TEXT,payload TEXT,PRIMARY KEY(report_id,ordinal));'
                'CREATE INDEX report_sections ON report_rows(report_id,section,ordinal);'
            )
        identity = save_like_480984a(Store(path), 'formats', [], {}, mixed_rows(75, True))
        self.store = Store(path)
        self.assert_same(identity, {'sort': 'detail', 'direction': 'desc', 'offset': 50})
        self.assertEqual(self.get(identity, download=True).get_data(), expected_download(self.store, identity, {}))

    def test_offsets_are_validated_before_sqlite_sees_them(self):
        identity = self.store.save_report('formats', [], {}, mixed_rows(60, False))['id']
        for offset in (str(2**70), '10000001', 'abc', '1.5', ''):
            with self.subTest(offset=offset):
                response = self.get(identity, offset=offset)
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.json['error'], 'Choose a valid page offset')
        self.assertEqual(self.get(identity, offset='10000000').json['rows'], [])
        self.assertEqual(self.get(identity, offset='-20').json['offset'], 0)
        self.assertEqual(self.get(identity, sort='payload').status_code, 400)
        self.assertEqual(self.get(identity, direction='sideways').status_code, 400)
        self.assertEqual(self.get(uuid4().hex).json['error'], 'Report not found')

    def test_a_failed_save_leaves_no_part_of_the_report(self):
        def counts():
            with self.store.connection() as db:
                return [
                    db.execute('SELECT count(*) FROM ' + table).fetchone()[0]
                    for table in ('reports', 'report_rows', 'report_facets')
                ]

        rows = mixed_rows(40, False)
        with self.assertRaises(ValueError):
            self.store.save_report('formats', [], {}, rows[:20] + [{'section': 'x', 'value': math.nan}] + rows[20:])
        self.assertEqual(counts(), [0, 0, 0])
        with patch('report_pages.FacetTally.document', side_effect=sqlite3.OperationalError('disk I/O error')):
            with self.assertRaises(sqlite3.OperationalError):
                self.store.save_report('formats', [], {}, rows)
        self.assertEqual(counts(), [0, 0, 0])

    def test_a_page_reads_only_its_rows_and_a_download_holds_one_piece_at_a_time(self):
        rows = [
            {
                'section': 'native_fields',
                'title': f'Invented title {i}',
                'detail': 'x' * 300,
                'validation': 'recognized',
            }
            for i in range(20_000)
        ]
        identity = self.store.save_report('source_insights', [], {}, rows)['id']
        self.get(identity)
        for args in (
            {},
            {'offset': 19_950},
            {'sort': 'title', 'direction': 'desc', 'offset': 10_000},
            {'q': 'title 1999'},
        ):
            with self.subTest(args=args):
                tracemalloc.start()
                try:
                    response = self.get(identity, **args)
                    peak = tracemalloc.get_traced_memory()[1]
                finally:
                    tracemalloc.stop()
                self.assertEqual(response.status_code, 200)
                self.assertLess(peak, 2 * 1024**2)
        tracemalloc.start()
        try:
            response = self.get(identity, download=True)
            size = sum(len(piece) for piece in response.response)
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
            response.close()
        self.assertGreater(size, 20_000 * 300)
        self.assertLess(peak, 5 * 1024**2)


class ReportLimitRouteTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        for name, value in (('DATA', self.root), ('sessions', {}), ('active', None)):
            patcher = patch.object(application, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.store = Store(self.root / 'workbench-sidecar.sqlite3')
        evidence = {'artist_roles': {}, 'fields': {'ReleaseDate': {'captured': True, 'raw': '2020'}}, 'units': {}}
        tracks = [
            {'id': str(i), 'title': f'Invented {i}', 'current_path': '/invented/a.wav', 'native_evidence': evidence}
            for i in range(7)
        ]
        self.sid = self.store.save_snapshot(
            {'scope_key': 'invented:limit', 'tracks': tracks, 'playlists': []}, 'Invented'
        )['id']
        self.client = workspace_client(application)

    def run_check(self, kind, **extra):
        result = {}

        def launch(work, *_args, **_kwargs):
            result.update(work(lambda *_: None))
            return 'invented-job'

        with patch.object(application, 'launch', side_effect=launch):
            response = self.client.post(
                '/api/lab/check',
                headers={'X-Workbench-Token': application.TOKEN},
                json={'kind': kind, 'snapshot': self.sid, **extra},
            )
        self.assertEqual(response.status_code, 200, response.data)
        return self.store.report(result['id'], all_rows=True)

    def test_checks_pass_the_route_limit_to_their_jobs(self):
        # The route reads the chosen limit once per check and passes it to every capped job.
        with patch.object(lab_routes, 'chosen_row_limit', return_value=3):
            insights = self.run_check('source_insights')
            stems = self.run_check('stems', profile={'enabled': 'enabled', 'mode': 'performance'})
        self.assertEqual(
            (insights['total'], insights['summary']['row_limit'], insights['summary']['findings']), (3, 3, 7)
        )
        self.assertEqual((stems['total'], stems['summary']['stems_eligibility']['row_limit']), (3, 3))
        default = self.run_check('source_insights')
        self.assertEqual((default['total'], default['summary']['row_limit']), (7, LIMIT))


class InvestigationFacetTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        for name, value in (('DATA', self.root), ('sessions', {}), ('active', None)):
            patcher = patch.object(application, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.store = Store(self.root / 'workbench-sidecar.sqlite3')
        self.client = workspace_client(application)
        self.headers = {'X-Workbench-Token': application.TOKEN}

    def post(self, path, body):
        response = self.client.post('/api/investigations/' + path, json=body, headers=self.headers)
        self.assertEqual(response.status_code, 200, response.json)
        return response.json

    def test_archive_leaves_no_facets_behind_and_restore_reads_the_report_again(self):
        rows = mixed_rows(90, True)
        identity = self.store.save_report('formats', [], {}, rows)['id']
        before = expected_page(self.store, identity, {'sort': 'title'})
        preview = self.post('preview', {'keys': ['reports:' + identity]})
        archive = self.post('archive', {'keys': ['reports:' + identity], 'token': preview['token']})['id']
        with self.store.connection() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM report_facets').fetchone()[0], 0)
            entries = [json.loads(row[0]) for row in db.execute('SELECT payload FROM investigation_archive_entries')]
        # An earlier version restores only tables it knows; derived facets are rebuilt when the report is read.
        self.assertEqual({entry[1] for entry in entries}, {'reports', 'report_rows'})
        self.assertEqual(self.client.get('/api/lab/reports/' + identity).status_code, 400)
        self.post(archive + '/restore', {})
        response = self.client.get('/api/lab/reports/' + identity, query_string={'sort': 'title'})
        self.assertEqual(response.json, json.loads(json.dumps(before)))
        preview = self.post('preview', {'keys': ['reports:' + identity]})
        archive = self.post('archive', {'keys': ['reports:' + identity], 'token': preview['token']})['id']
        purge = self.post('purge-preview', {'ids': [archive]})
        self.post('purge', {'ids': [archive], 'confirmed': True, 'token': purge['token']})
        with self.store.connection() as db:
            self.assertEqual(
                [
                    db.execute('SELECT count(*) FROM ' + t).fetchone()[0]
                    for t in ('reports', 'report_rows', 'report_facets')
                ],
                [0, 0, 0],
            )


if __name__ == '__main__':
    unittest.main()

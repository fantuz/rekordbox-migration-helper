"""Synthetic captured duplicate records and recorded-size comparisons."""
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import RLock
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from flask import Flask, jsonify

from collection_views import register
from duplicate_evidence import recorded_comparisons
from workbench_store import Store


ENDPOINT = '/api/collection/duplicates'


def group(title, sizes, *, isrc=None, zero_duration=False):
    return [
        {'id': f'{title}-{index}', 'title': title, 'artist': 'Synthetic artist',
         'current_path': f'/Music/{title}.mp3', 'size': size, 'isrc': isrc,
         'duration': 0 if zero_duration and index == 0 else 180}
        for index, size in enumerate(sizes)
    ]


class DuplicateReviewMetricsTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        data = Path(directory.name)
        app = Flask(__name__)
        app.config['TESTING'] = True
        app.register_error_handler(ValueError, lambda error: (jsonify(error=str(error)), 400))
        register(SimpleNamespace(app=app, DATA=data, lock=RLock()))
        roots = patch('cloud_analysis.provider_context', return_value=[])
        roots.start()
        self.addCleanup(roots.stop)
        self.client = app.test_client()
        store = Store(data / 'workbench-sidecar.sqlite3')
        shared_isrc = 'US-ABC-24-00123'
        tracks = [
            *group('Two', [50000, 50000], zero_duration=True),
            *group('Track A', [120000] * 5, isrc=shared_isrc),
            *group('Track B', [120000, 121024] * 3, isrc=shared_isrc, zero_duration=True),
            *group('Ten', [50000, 75000] * 5),
            *group('Partial', [120000, 124000, None]),
        ]
        snapshot = store.save_snapshot({'scope_key': 'synthetic:duplicate-metrics', 'tracks': tracks}, 'Groups')
        self.source = 'snapshot:' + snapshot['id']

    def get(self, endpoint=ENDPOINT, **filters):
        response = self.client.get(endpoint, query_string={'source': self.source, **filters})
        self.assertEqual(response.status_code, 200, response.json)
        return response.json

    def test_counts_follow_active_basis_and_other_filters(self):
        result = self.get(min_records=5)
        self.assertEqual({row['title'] for row in result['rows']}, {'Track A', 'Track B', 'Ten'})
        counts = {'2': 1, '3': 4, '5': 3, '10': 1}
        self.assertEqual(result['record_counts'], counts)
        self.assertEqual(self.get(min_records=5, offset=1)['record_counts'], counts)
        self.assertEqual([row['title'] for row in self.get(exact_records=2)['rows']], ['Two'])
        self.assertEqual(self.get(min_records=7)['groups'], 1)
        self.assertEqual(self.get(basis='isrc')['record_counts'], {'2': 0, '3': 1, '5': 1, '10': 1})

        track_b = next(row['id'] for row in result['rows'] if row['title'] == 'Track B')
        saved = self.client.post(f'{ENDPOINT}/{track_b}/review',
                                 json={'source': self.source, 'status': 'keep_separate'})
        self.assertEqual(saved.status_code, 200)
        filtered = self.get(min_records=5, review_status='keep_separate', criterion='size_differs',
                            flag='zero_duration', size_delta_mode='within_bytes', size_delta_limit=4096)
        self.assertEqual([row['id'] for row in filtered['rows']], [track_b])
        self.assertEqual(filtered['record_counts'], {'2': 0, '3': 1, '5': 1, '10': 0})
        flagged = self.get(min_records=5, flag='zero_duration')
        self.assertEqual(flagged['record_counts'], {'2': 1, '3': 1, '5': 1, '10': 0})

    def test_size_delta_is_visible_and_tolerance_is_adjustable(self):
        small = self.get(criterion='size_differs', size_delta_mode='within_bytes',
                         size_delta_limit=4096)['rows']
        self.assertEqual([row['title'] for row in small], ['Track B'])
        self.assertEqual(self.get(criterion='size_differs', size_delta_mode='within_bytes',
                                  size_delta_limit=1023)['rows'], [])
        within_percent = self.get(criterion='size_differs', size_delta_mode='within_percent',
                                  size_delta_limit=1)['rows']
        self.assertEqual([row['title'] for row in within_percent], ['Track B'])
        above = self.get(size_delta_mode='above_percent', size_delta_limit=1,
                         sort='recorded_size_delta', direction='asc')['rows']
        self.assertEqual([row['title'] for row in above], ['Partial', 'Ten'])
        self.assertEqual(above[0]['recorded_size_known'], 2)

        row = small[0]
        self.assertEqual((row['recorded_size_min'], row['recorded_size_max'], row['recorded_size_delta']),
                         (120000, 121024, 1024))
        self.assertAlmostEqual(row['recorded_size_delta_percent'], 1024 / 120000 * 100)
        detail = self.get(f'{ENDPOINT}/{row["id"]}')
        self.assertEqual(detail['recorded_size_delta'], 1024)
        self.assertEqual([entry['recorded_size_delta_from_min'] for entry in detail['rows']], [0, 1024] * 3)

    def test_size_inputs_preserve_zero_spread_and_unknowns(self):
        equal = recorded_comparisons([{'size': 1200}, {'size_bytes': '1200'}])
        self.assertEqual(equal['recorded_size_delta'], 0)
        self.assertEqual(equal['recorded_size_delta_percent'], 0)
        self.assertTrue(equal['evidence']['size_agrees'])
        partial = recorded_comparisons([{'size': 1200}, {'size': 1200}, {'size': 0}])
        self.assertEqual(partial['recorded_size_known'], 2)
        self.assertIsNone(partial['recorded_size_delta'])
        self.assertIsNone(partial['recorded_size_delta_percent'])
        self.assertFalse(partial['evidence']['size_agrees'])
        invalid = recorded_comparisons([{'size': True}, {'size': 'invalid'}, {'size': 2**53}])
        self.assertEqual(invalid['recorded_size_known'], 0)
        self.assertIsNone(invalid['recorded_size_min'])

    def test_invalid_count_and_tolerance_filters_are_rejected(self):
        for filters in ({'min_records': 1}, {'min_records': '3.5'}, {'min_records': 5, 'exact_records': 2},
                        {'size_delta_mode': 'unexpected'}, {'size_delta_limit': 4},
                        {'size_delta_mode': 'within_bytes', 'size_delta_limit': '4.5'},
                        {'size_delta_mode': 'within_percent', 'size_delta_limit': 'NaN'},
                        {'size_delta_mode': 'above_percent', 'size_delta_limit': -1}):
            with self.subTest(filters=filters):
                response = self.client.get(ENDPOINT, query_string={'source': self.source, **filters})
                self.assertEqual(response.status_code, 400)

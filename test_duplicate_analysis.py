"""Synthetic tests for saved analysis ownership and logical-byte estimates."""
import json
import unittest

from duplicate_analysis import analysis_evidence, analysis_folder_key, analysis_inputs


def record(identity, folder=None):
    return {'id': identity, 'analysis_path': f'/PIONEER/USBANLZ/P001/{folder}/ANLZ0000.DAT' if folder else None}


def snapshot(tracks, sizes, blocked=(), *, complete=True):
    return {'tracks': tracks, 'capabilities': {'analysis_references': complete},
            'asset_references': [row['analysis_path'] for row in tracks if row['analysis_path']],
            'analysis_folder_bytes': {f'usbanlz/p001/{key}': size for key, size in sizes.items()},
            'analysis_shared_or_unknown_folders': [f'usbanlz/p001/{key}' for key in blocked]}


class DuplicateAnalysisTests(unittest.TestCase):
    def test_folder_keys_match_native_capture_and_other_analysis_members(self):
        examples = (
            r'C:\PIONEER\USBANLZ\P001\A\ANLZ0000.DAT',
            '/PIONEER/usbanlz/P001/A/ANLZ0000.EXT',
            'USBANLZ/P001/A/ANLZ0000.2EX',
            'file:///Volumes/USB/PIONEER/USBANLZ/P001/%41/ANLZ0000.DAT',
        )
        for value in examples:
            with self.subTest(value=value):
                self.assertEqual(analysis_folder_key(value), 'usbanlz/p001/a')
        for value in (None, '', '/PIONEER/USBANLZ/P001/A/', '/myusbanlz/P001/A/ANLZ0000.DAT',
                      'https://host/USBANLZ/P001/A/ANLZ0000.DAT',
                      '/PIONEER/USBANLZ/../A/ANLZ0000.DAT', '/PIONEER/USBANLZ/ANLZ0000.DAT'):
            with self.subTest(value=value):
                self.assertIsNone(analysis_folder_key(value))

    def test_track_a_and_b_recognize_distinct_folders_without_assuming_sizes(self):
        for label, count in (('a', 5), ('b', 6)):
            with self.subTest(label=label):
                tracks = [record(str(i), str(i)) for i in range(count)]
                self.assertEqual(analysis_evidence(analysis_inputs(tracks)), {
                    'distinct_per_record': True, 'records_with_folder': count, 'folder_count': count,
                    'folders_with_size': 0, 'estimated_bytes': None,
                })

    def test_known_sharing_and_unknown_analysis_are_distinguished(self):
        first = record('1', 'a')
        alias = {'id': '2', 'analysis_path': r'D:\USBANLZ\P001\A\ANLZ0000.EXT'}
        unknown = record('3')
        evidence = analysis_evidence(analysis_inputs([first, alias, unknown]))
        self.assertFalse(evidence['distinct_per_record'])
        self.assertEqual((evidence['records_with_folder'], evidence['folder_count']), (2, 1))
        self.assertIsNone(analysis_evidence(analysis_inputs([first, unknown]))['distinct_per_record'])
        self.assertIsNone(analysis_evidence(analysis_inputs([first]))['distinct_per_record'])

    def test_estimate_excludes_keeper_global_owners_and_unresolved_references(self):
        keeper, eligible, shared, blocked, ambiguous, unmeasured = [record(k, k) for k in
                                                                    ('a', 'b', 'c', 'd', 'e', 'f')]
        group = [keeper, eligible, shared, blocked, ambiguous, unmeasured]
        captured = snapshot(group + [record('external', 'c')],
                            {'a': 800, 'b': 100, 'c': 200, 'd': 300, 'e': None, 'only-reference': 500},
                            blocked=('d',))
        captured['asset_references'].append(record('source-asset', 'only-reference')['analysis_path'])
        # These inputs are cached before the advisory keeper is selected.
        inputs = json.loads(json.dumps(analysis_inputs(group, captured)))
        self.assertEqual(analysis_evidence(inputs, 'a'), {
            'distinct_per_record': True, 'records_with_folder': 6, 'folder_count': 6,
            'folders_with_size': 4, 'estimated_bytes': 100,
        })
        self.assertEqual(analysis_evidence(inputs, 'b')['estimated_bytes'], 800)
        for keeper_id in (None, 'missing', 'external'):
            self.assertIsNone(analysis_evidence(inputs, keeper_id)['estimated_bytes'])

    def test_shared_group_folder_is_never_counted_and_complete_ownership_is_required(self):
        keeper, second, alias, third = record('1', 'a'), record('2', 'b'), record('3', 'b'), record('4', 'c')
        tracks = [keeper, second, alias, third]
        complete = snapshot(tracks, {'a': 200, 'b': 500, 'c': 0})
        estimate = analysis_evidence(analysis_inputs(tracks, complete), keeper_id='1')
        self.assertFalse(estimate['distinct_per_record'])
        self.assertEqual(estimate['estimated_bytes'], 0)
        incomplete = snapshot(tracks, {'a': 200, 'b': 500, 'c': 300}, complete=False)
        evidence = analysis_evidence(analysis_inputs(tracks, incomplete), keeper_id='1')
        self.assertEqual(evidence['folders_with_size'], 3)
        self.assertIsNone(evidence['estimated_bytes'])

    def test_keeper_without_a_folder_or_only_keeper_size_returns_unknown(self):
        known, missing, other = record('1', 'a'), record('2'), record('3', 'b')
        tracks = [known, missing, other]
        captured = snapshot(tracks, {'a': '500', 'b': True})
        inputs = analysis_inputs(tracks, captured)
        self.assertEqual(analysis_evidence(inputs, '1')['folders_with_size'], 1)
        self.assertIsNone(analysis_evidence(inputs, '1')['estimated_bytes'])
        self.assertIsNone(analysis_evidence(inputs, '2')['estimated_bytes'])


if __name__ == '__main__':
    unittest.main()

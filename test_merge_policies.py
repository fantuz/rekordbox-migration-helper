"""Merge policies: the donor's grid for byte-identical files, conflict rules and the cloud-first keeper (#255, #263)."""

from collections import defaultdict
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
import json
import shutil
import tempfile
import time
import unittest
from unittest.mock import patch

from lxml import etree

import app as application
import engine
import export_verification
from engine import Catalog, decision_map, export_xml
from file_workflow import list_exports
from media import file_record, verify_pair
from native_export import mutable_copy
from test_asset_formats import anlz_file, pqtz_section
from test_export_verification import ExportFixture
import test_export_verification as export_tests
from test_support import workspace_client
from workspace_safety import revision

PATHS = ['D:/Music/k.mp3', 'D:/Music/d1.mp3']
PROOF = {'kind': 'identical_bytes', 'sha256': 'f' * 64, 'paths': PATHS}


def verified(pair='d1~k', same=True, kind='identical_bytes', digest='f' * 64):
    """A Verify local file bytes result of two path-matched files (media.verify_pair)."""
    return {
        'pair_id': pair,
        'same_file_bytes': same,
        'proof_kind': kind if same else None,
        'paths': list(PATHS),
        'sha256': {PATHS[0]: digest, PATHS[1]: digest if same else 'e' * 64},
    }


OFFSET = {'kind': 'offset', 'ms': 231, 'percent': 50}


def at(year, month=1):
    """A time as rekordbox records it in master.db."""
    return f'{year}-{month:02d}-01 10:00:00.000 +00:00'


def cue(track, kind=1, start=32000, label='Drop'):
    return {
        'ID': f'{track}:{kind}:{start}',
        'ContentID': track,
        'Kind': kind,
        'InMsec': start,
        'OutMsec': -1,
        'Comment': label,
    }


def track(identity, created, grid, rating=0, **extra):
    return {
        'track_id': identity,
        'title': 'Song',
        'artist': 'Fixture',
        'rating': rating,
        'play_count': 0,
        'october_xml': 1,
        'date_added': '2024-06-01',
        'last_played': None,
        'current_path': f'D:/Music/{identity}.mp3',
        'original_path': None,
        'xml_location': None,
        'preview_sha256': None,
        'grid_sha256': grid,
        'created_at': created,
        'duration_seconds': 300,
        **extra,
    }


def catalog(
    keeper_cues=(),
    first_cues=(cue('d1'),),
    second_cues=(),
    grids=('k', 'd1', 'd2'),
    created=(at(2022), at(2023), at(2024)),
    ratings=(0, 0, 0),
    relations=None,
):
    """A keeper ``k`` and two donors, ``d1`` (older) and ``d2`` (newer), each paired with the keeper."""
    built = Catalog.__new__(Catalog)
    built.policy = 'newest'
    built.source_cue_conflicts = defaultdict(list)
    built.tracks = {
        name: track(name, when, grid and 'pqtz-timing-v1:' + grid, rating)
        for name, when, grid, rating in zip(('k', 'd1', 'd2'), created, grids, ratings)
    }
    built.cues = defaultdict(list, {'k': list(keeper_cues), 'd1': list(first_cues), 'd2': list(second_cues)})
    built.pairs = {}
    built.grid_relations = relations if relations is not None else {'d1~k': OFFSET, 'd2~k': OFFSET}
    built.add_pair('k', 'd1', 1)
    built.add_pair('k', 'd2', 1)
    return built


class DonorGridTests(unittest.TestCase):
    """#255: carry the donor's grid with its cues only when the files are proven byte-identical."""

    def test_proven_identical_files_bring_the_donors_grid_with_its_cues(self):
        built = catalog()
        merged = built.merge(built.pairs['d1~k'], 'k', carry_grid=True, file_proof=PROOF)
        self.assertEqual(merged['grid'], {'track': 'd1', 'reason': 'identical_files'})
        self.assertEqual(merged['warnings'], [])
        self.assertIn({'type': 'grid', 'rule': 'identical_files', 'track': 'd1'}, merged['decided'])

    def test_without_proof_or_when_not_asked_the_keepers_grid_stays_and_the_warning_shows(self):
        built = catalog()
        for options, reason in (
            ({'carry_grid': True}, 'no_proof'),
            ({'file_proof': PROOF}, 'not_requested'),
            ({}, 'not_requested'),
        ):
            with self.subTest(options=options):
                merged = built.merge(built.pairs['d1~k'], 'k', **options)
                self.assertEqual(merged['grid'], {'track': 'k', 'reason': reason})
                self.assertEqual(merged['warnings'], [{'type': 'cues_on_other_grid', 'cues': 1, 'relation': OFFSET}])
                self.assertEqual(merged['decided'], [])

    def test_the_keepers_own_cues_keep_its_grid(self):
        built = catalog(keeper_cues=[cue('k', kind=0, start=900, label='Intro')])
        merged = built.merge(built.pairs['d1~k'], 'k', carry_grid=True, file_proof=PROOF)
        self.assertEqual(merged['grid'], {'track': 'k', 'reason': 'keeper_cues', 'cues': 1})
        self.assertEqual(merged['warnings'][0]['type'], 'cues_on_other_grid')

    def test_a_keeper_with_only_automatic_cues_takes_the_donors_grid_and_drops_them(self):
        automatic = [cue('k', kind=0, start=900, label='CUE(Auto)'), cue('k', kind=2, start=1900, label='1.1Bars')]
        built = catalog(keeper_cues=automatic)
        built.cues['d1'].append(cue('d1', kind=0, start=400, label='Start'))
        # The donor's automatic cue on B would conflict; the carried grid gives B to it.
        built.cues['d1'].append(cue('d1', kind=2, start=2400, label='1.1Bars'))
        merged = built.merge(built.pairs['d1~k'], 'k', carry_grid=True, file_proof=PROOF)
        dropped = [
            {'kind': 0, 'slot': None, 'name': 'CUE(Auto)', 'start': 900, 'end': -1},
            {'kind': 2, 'slot': 'B', 'name': '1.1Bars', 'start': 1900, 'end': -1},
        ]
        self.assertEqual(merged['grid'], {'track': 'd1', 'reason': 'identical_files', 'auto_cues_dropped': dropped})
        self.assertEqual({c['ContentID'] for c in merged['cues']}, {'d1'})
        self.assertIn(
            {'type': 'auto_cues_dropped', 'rule': 'identical_files', 'track': 'k', 'cues': dropped}, merged['decided']
        )
        self.assertEqual(merged['warnings'], [])
        # Without proof nothing is dropped, and the keeper keeps its grid.
        merged = built.merge(built.pairs['d1~k'], 'k', carry_grid=True)
        self.assertEqual(len(merged['cues']), 4)
        self.assertEqual(merged['conflicts'][0]['type'], 'cue_slot')
        self.assertEqual(merged['grid'], {'track': 'k', 'reason': 'no_proof'})

    def test_a_carried_grid_never_empties_a_hot_cue_slot(self):
        # The reviewer's case: both copies have 1.1Bars on hot cue A at different times, the donor adds a
        # memory cue, and the automatic-cue rule is ticked. A must end up as the donor's cue, on its grid.
        built = catalog(
            keeper_cues=[cue('k', kind=1, start=1000, label='1.1Bars')],
            first_cues=[cue('d1', kind=1, start=1500, label='1.1Bars'), cue('d1', kind=0, start=500, label='Intro')],
        )
        for prefer_auto in (True, False):
            with self.subTest(prefer_auto=prefer_auto):
                merged = built.merge(
                    built.pairs['d1~k'], 'k', prefer_auto=prefer_auto, carry_grid=True, file_proof=PROOF
                )
                self.assertEqual(merged['conflicts'], [])
                self.assertEqual(
                    sorted((c['Kind'], c['InMsec'], c['ContentID'], c['Comment']) for c in merged['cues']),
                    [(0, 500, 'd1', 'Intro'), (1, 1500, 'd1', '1.1Bars')],
                )
                self.assertEqual(merged['grid']['track'], 'd1')

    def test_an_automatic_keeper_cue_in_a_slot_the_donor_leaves_empty_stays(self):
        built = catalog(keeper_cues=[cue('k', kind=2, start=1900, label='1.1Bars')])
        merged = built.merge(built.pairs['d1~k'], 'k', carry_grid=True, file_proof=PROOF)
        self.assertEqual(merged['grid'], {'track': 'd1', 'reason': 'identical_files'})
        self.assertEqual(sorted(c['Kind'] for c in merged['cues']), [1, 2])
        self.assertEqual(merged['warnings'], [{'type': 'keeper_auto_cues_kept', 'cues': 1}])

    def test_one_manual_cue_of_the_keeper_keeps_its_grid_and_its_automatic_cues(self):
        own = [cue('k', kind=0, start=900, label='CUE(Auto)'), cue('k', kind=2, start=1900, label='Break')]
        built = catalog(keeper_cues=own)
        merged = built.merge(built.pairs['d1~k'], 'k', carry_grid=True, file_proof=PROOF)
        self.assertEqual(merged['grid'], {'track': 'k', 'reason': 'keeper_cues', 'cues': 1})
        self.assertEqual(len(merged['cues']), 3)

    def test_a_keeper_cue_the_donor_shares_does_not_hold_the_grid(self):
        shared = cue('k', kind=0, start=900, label='Intro')
        built = catalog(keeper_cues=[shared], first_cues=[{**shared, 'ID': 'd1-copy', 'ContentID': 'd1'}, cue('d1')])
        merged = built.merge(built.pairs['d1~k'], 'k', carry_grid=True, file_proof=PROOF)
        self.assertEqual(merged['grid'], {'track': 'd1', 'reason': 'identical_files'})

    def test_agreeing_or_close_grids_and_merges_without_carried_cues_change_nothing(self):
        for grids, relations, cues in (
            (('same', 'same', 'd2'), {}, [cue('d1')]),
            (('k', 'd1', 'd2'), {'d1~k': {'kind': 'close'}}, [cue('d1')]),
            (('k', 'd1', 'd2'), None, []),
        ):
            with self.subTest(grids=grids, relations=relations):
                built = catalog(first_cues=cues, grids=grids, relations=relations)
                merged = built.merge(built.pairs['d1~k'], 'k', carry_grid=True, file_proof=PROOF)
                self.assertEqual(merged['grid'], {'track': 'k', 'reason': 'keeper'})
                self.assertEqual(merged['warnings'], [])

    def test_a_second_donor_on_another_grid_keeps_the_first_grid_unless_the_newest_donor_wins(self):
        built = catalog(second_cues=[cue('d2', kind=2, start=64000)])
        first = built.merge(built.pairs['d1~k'], 'k', carry_grid=True, file_proof=PROOF)
        first['donors'] = ['d1']
        second = built.merge(built.pairs['d2~k'], 'k', accumulated=first, carry_grid=True, file_proof=PROOF)
        self.assertEqual(second['grid'], {'track': 'd1', 'reason': 'identical_files', 'held': 'other_donor'})
        self.assertEqual(second['warnings'], [{'type': 'cues_on_other_grid', 'cues': 1, 'relation': None}])
        newest = built.merge(
            built.pairs['d2~k'], 'k', accumulated=first, carry_grid=True, file_proof=PROOF, donor_rule='newest'
        )
        self.assertEqual(newest['grid'], {'track': 'd2', 'reason': 'identical_files'})
        # The newer donor's grid supersedes the first donor's, so only its entry remains.
        self.assertEqual(
            [entry for entry in newest['decided'] if entry['type'] == 'grid'],
            [{'type': 'grid', 'rule': 'newest_donor', 'track': 'd2', 'time': 'created'}],
        )
        # The older donor's cue now sits on the newer donor's grid.
        self.assertEqual(newest['warnings'], [{'type': 'cues_on_other_grid', 'cues': 1, 'relation': None}])

    def test_describe_says_which_grid_each_choice_of_keeper_uses(self):
        built = catalog()
        built.file_proofs = {'d1~k': PROOF}
        described = built.describe(built.pairs['d1~k'])
        self.assertEqual(described['grid_choice']['k'], {'track': 'd1', 'reason': 'identical_files'})
        self.assertEqual(described['cues_on_other_grid'], {})
        built.file_proofs = {}
        described = built.describe(built.pairs['d1~k'])
        self.assertEqual(described['grid_choice']['k'], {'track': 'k', 'reason': 'no_proof'})
        self.assertEqual(described['cues_on_other_grid'], {'k': 1})


class ConflictRuleTests(unittest.TestCase):
    """#255: opt-in rules beside today's behaviour, recorded in the merge result."""

    def test_highest_rating_wins_only_when_chosen(self):
        built = catalog(ratings=(3, 5, 0))
        pair = built.pairs['d1~k']
        self.assertEqual(built.merge(pair, 'k')['conflicts'], [{'type': 'rating', 'keeper': 3, 'donor': 5}])
        merged = built.merge(pair, 'k', rating_rule='highest')
        self.assertEqual((merged['conflicts'], merged['rating']), ([], 5))
        self.assertEqual(merged['decided'], [{'type': 'rating', 'rule': 'highest_rating', 'track': 'd1', 'value': 5}])
        built.tracks['k']['rating'] = 5
        built.tracks['d1']['rating'] = 2
        merged = built.merge(pair, 'k', rating_rule='highest')
        self.assertEqual(merged['decided'], [{'type': 'rating', 'rule': 'highest_rating', 'track': 'k', 'value': 5}])

    def staged_pair(self, first, second, **options):
        built = catalog(first_cues=[first], second_cues=[second], grids=('g', 'g', 'g'))
        result = built.merge(built.pairs['d1~k'], 'k', **options)
        result['donors'] = ['d1']
        return built, built.merge(built.pairs['d2~k'], 'k', accumulated=result, **options)

    def test_newest_donor_wins_a_hot_cue_slot_between_donors(self):
        built, merged = self.staged_pair(cue('d1', start=10000), cue('d2', start=20000))
        self.assertEqual(merged['conflicts'][0]['type'], 'cue_slot')
        built, merged = self.staged_pair(cue('d1', start=10000), cue('d2', start=20000), donor_rule='newest')
        self.assertEqual(merged['conflicts'], [])
        self.assertEqual([c['InMsec'] for c in merged['cues']], [20000])
        self.assertIn(
            {'type': 'cue_slot', 'rule': 'newest_donor', 'kind': 1, 'track': 'd2', 'time': 'created'}, merged['decided']
        )

    def test_newest_donor_goes_by_the_last_cue_edit_when_both_donors_record_one(self):
        # d2 was created later, but d1's cue was edited last.
        first = {**cue('d1', start=10000), 'updated_at': '2025-03-01 10:00:00.000 +00:00'}
        second = {**cue('d2', start=20000), 'updated_at': '2024-05-01 10:00:00.000 +00:00'}
        built, merged = self.staged_pair(first, second, donor_rule='newest')
        self.assertEqual([c['InMsec'] for c in merged['cues']], [10000])
        self.assertIn(
            {'type': 'cue_slot', 'rule': 'newest_donor', 'kind': 1, 'track': 'd1', 'time': 'cue_edit'},
            merged['decided'],
        )

    def test_a_recent_automatic_cue_row_does_not_make_a_donor_newer(self):
        # d1: a manual cue edited in 2024 and a CUE(Auto) row touched in 2026; d2: a manual cue edited in 2025.
        first = [
            {**cue('d1', start=10000), 'updated_at': at(2024)},
            {**cue('d1', kind=0, start=100, label='CUE(Auto)'), 'updated_at': at(2026)},
        ]
        second = [{**cue('d2', start=20000), 'updated_at': at(2025)}]
        built = catalog(first_cues=first, second_cues=second)
        result = built.merge(built.pairs['d1~k'], 'k', carry_grid=True, file_proof=PROOF, donor_rule='newest')
        result['donors'] = ['d1']
        merged = built.merge(
            built.pairs['d2~k'], 'k', accumulated=result, carry_grid=True, file_proof=PROOF, donor_rule='newest'
        )
        self.assertEqual([c['InMsec'] for c in merged['cues'] if c['Kind'] == 1], [20000])
        self.assertEqual(merged['grid']['track'], 'd2')
        self.assertIn({'type': 'grid', 'rule': 'newest_donor', 'track': 'd2', 'time': 'cue_edit'}, merged['decided'])

    def test_an_edit_to_another_slot_does_not_decide_this_one(self):
        first = [{**cue('d1', start=10000), 'updated_at': at(2024)}, {**cue('d1', kind=2), 'updated_at': at(2026)}]
        second = [{**cue('d2', start=20000), 'updated_at': at(2025)}]
        built = catalog(first_cues=first, second_cues=second, grids=('g', 'g', 'g'))
        result = built.merge(built.pairs['d1~k'], 'k', donor_rule='newest')
        result['donors'] = ['d1']
        merged = built.merge(built.pairs['d2~k'], 'k', accumulated=result, donor_rule='newest')
        self.assertEqual([c['InMsec'] for c in merged['cues'] if c['Kind'] == 1], [20000])

    def test_a_cue_rows_creation_is_not_an_edit(self):
        # d1's cue row was created in 2026 but never edited, so the donors' own creation times decide: d2 is newer.
        first = {**cue('d1', start=10000), 'created_at': at(2026)}
        second = {**cue('d2', start=20000), 'updated_at': at(2025)}
        built, merged = self.staged_pair(first, second, donor_rule='newest')
        self.assertEqual([c['InMsec'] for c in merged['cues']], [20000])
        self.assertIn(
            {'type': 'cue_slot', 'rule': 'newest_donor', 'kind': 1, 'track': 'd2', 'time': 'created'}, merged['decided']
        )

    def test_dates_without_a_time_or_a_zone_are_unknown(self):
        from export_verification import recorded_time

        for read in (engine.stamp, recorded_time):
            with self.subTest(read=read.__module__):
                self.assertIsNone(read('2025-03-01'))
                self.assertIsNone(read('2025-03-01 10:00:00'))
                self.assertIsNotNone(read('2025-03-01 10:00:00.000 +00:00'))
                self.assertIsNotNone(read('2025-03-01T10:00:00Z'))

    def test_a_held_conflict_at_export_names_the_tracks(self):
        from user_message import UserMessage

        built = catalog(
            first_cues=[{**cue('d1', start=10000), 'updated_at': at(2025)}],
            second_cues=[{**cue('d2', start=20000), 'updated_at': at(2025)}],
            grids=('g', 'g', 'g'),
            created=(at(2022), at(2023), at(2023)),
        )
        decisions = {
            'd1~k': {'action': 'merge', 'keeper': 'k'},
            'd2~k': {'action': 'merge', 'keeper': 'k', 'donor_rule': 'newest'},
        }
        with self.assertRaises(UserMessage) as held:
            decision_map(built, decisions)
        self.assertEqual(held.exception.params, {'donor': 'd2', 'keeper': 'k', 'conflict': 'cue_slot A'})

    def test_newest_donor_falls_back_to_creation_without_a_cue_edit_time(self):
        # XML cues carry no edit time, and a value that is no timestamp counts as unknown.
        first = {**cue('d1', start=10000), 'representation': 'xml'}
        second = {**cue('d2', start=20000), 'updated_at': 'old'}
        built, merged = self.staged_pair(first, second, donor_rule='newest')
        self.assertEqual([c['InMsec'] for c in merged['cues']], [20000])
        self.assertIn(
            {'type': 'cue_slot', 'rule': 'newest_donor', 'kind': 1, 'track': 'd2', 'time': 'created'}, merged['decided']
        )
        # Only one donor records a cue edit: both are compared by creation.
        first = {**cue('d1', start=10000), 'updated_at': at(2026)}
        built, merged = self.staged_pair(first, cue('d2', start=20000), donor_rule='newest')
        self.assertEqual([c['InMsec'] for c in merged['cues']], [20000])

    def test_equal_or_unknown_edit_times_stay_held(self):
        stamp = '2025-03-01 10:00:00.000 +00:00'
        built, merged = self.staged_pair(
            {**cue('d1', start=10000), 'updated_at': stamp},
            {**cue('d2', start=20000), 'updated_at': stamp},
            donor_rule='newest',
        )
        self.assertEqual(merged['conflicts'][0]['type'], 'cue_slot')
        built = catalog(
            first_cues=[cue('d1', start=10000)],
            second_cues=[cue('d2', start=20000)],
            grids=('g', 'g', 'g'),
            created=(at(2022), 'unknown', '2024-01-01'),
        )
        result = built.merge(built.pairs['d1~k'], 'k', donor_rule='newest')
        result['donors'] = ['d1']
        merged = built.merge(built.pairs['d2~k'], 'k', accumulated=result, donor_rule='newest')
        self.assertEqual(merged['conflicts'][0]['type'], 'cue_slot')

    def test_newest_donor_never_lets_an_automatic_cue_replace_a_manual_one(self):
        built, merged = self.staged_pair(
            cue('d1', start=10000, label='My drop'), cue('d2', start=20000, label='1.1Bars'), donor_rule='newest'
        )
        self.assertEqual(merged['conflicts'], [])
        self.assertEqual([(c['InMsec'], c['Comment']) for c in merged['cues']], [(10000, 'My drop')])
        self.assertIn({'type': 'cue_slot', 'rule': 'manual_over_auto', 'kind': 1, 'track': 'd1'}, merged['decided'])
        # Two automatic cues are still decided by creation time.
        built, merged = self.staged_pair(
            cue('d1', start=10000, label='1.1Bars'), cue('d2', start=20000, label='CUE(Auto)'), donor_rule='newest'
        )
        self.assertEqual([(c['InMsec'], c['Comment']) for c in merged['cues']], [(20000, 'CUE(Auto)')])

    def test_a_later_rating_decision_supersedes_an_earlier_one(self):
        built = catalog(ratings=(1, 3, 5), grids=('g', 'g', 'g'))
        first = built.merge(built.pairs['d1~k'], 'k', rating_rule='highest')
        first['donors'] = ['d1']
        second = built.merge(built.pairs['d2~k'], 'k', accumulated=first, rating_rule='highest')
        self.assertEqual(second['decided'], [{'type': 'rating', 'rule': 'highest_rating', 'track': 'd2', 'value': 5}])

    def test_an_older_donor_loses_the_slot_to_a_newer_one_staged_before_it(self):
        built = catalog(
            first_cues=[cue('d1', start=10000)], second_cues=[cue('d2', start=20000)], grids=('g', 'g', 'g')
        )
        result = built.merge(built.pairs['d2~k'], 'k', donor_rule='newest')
        result['donors'] = ['d2']
        merged = built.merge(built.pairs['d1~k'], 'k', accumulated=result, donor_rule='newest')
        self.assertEqual(merged['conflicts'], [])
        self.assertEqual([c['InMsec'] for c in merged['cues']], [20000])
        self.assertIn(
            {'type': 'cue_slot', 'rule': 'newest_donor', 'kind': 1, 'track': 'd2', 'time': 'created'}, merged['decided']
        )

    def test_newest_donor_decides_a_label_between_donors(self):
        built, merged = self.staged_pair(cue('d1', label='Old'), cue('d2', label='New'), donor_rule='newest')
        self.assertEqual([(c['InMsec'], c['Comment']) for c in merged['cues']], [(32000, 'New')])
        self.assertIn(
            {'type': 'cue_label', 'rule': 'newest_donor', 'kind': 1, 'track': 'd2', 'time': 'created'},
            merged['decided'],
        )

    def test_the_keepers_own_cue_and_unknown_creation_times_stay_held(self):
        built = catalog(keeper_cues=[cue('k', start=5000)], first_cues=[cue('d1', start=10000)], grids=('g', 'g', 'g'))
        merged = built.merge(built.pairs['d1~k'], 'k', donor_rule='newest')
        self.assertEqual(merged['conflicts'][0]['type'], 'cue_slot')
        built = catalog(
            first_cues=[cue('d1', start=10000)],
            second_cues=[cue('d2', start=20000)],
            grids=('g', 'g', 'g'),
            created=(at(2022), None, at(2024)),
        )
        result = built.merge(built.pairs['d1~k'], 'k', donor_rule='newest')
        result['donors'] = ['d1']
        merged = built.merge(built.pairs['d2~k'], 'k', accumulated=result, donor_rule='newest')
        self.assertEqual(merged['conflicts'][0]['type'], 'cue_slot')

    def test_decision_map_applies_the_rules_stored_with_each_decision(self):
        built = catalog(
            first_cues=[cue('d1', start=10000)],
            second_cues=[cue('d2', start=20000)],
            grids=('g', 'g', 'g'),
            ratings=(0, 2, 4),
        )
        decisions = {
            'd1~k': {'action': 'merge', 'keeper': 'k'},
            'd2~k': {'action': 'merge', 'keeper': 'k', 'donor_rule': 'newest', 'rating_rule': 'highest'},
        }
        _, results = decision_map(built, decisions)
        self.assertEqual(results['k']['rating'], 4)
        self.assertEqual([c['InMsec'] for c in results['k']['cues']], [20000])
        with self.assertRaisesRegex(ValueError, 'still has a held conflict'):
            decision_map(built, {**decisions, 'd2~k': {'action': 'merge', 'keeper': 'k'}})


class ProofKindTests(unittest.TestCase):
    """A proof needs both entries' own files, each found by its recorded path (#255)."""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.catalog = SimpleNamespace(pairs={'a~b': {'a': 'a', 'b': 'b'}})

    def write(self, name, data=b'same audio'):
        path = self.root / name
        path.write_bytes(data)
        return file_record(path)

    @staticmethod
    def match(record, evidence):
        return {'status': 'found', 'evidence': evidence, 'candidates': [record], 'candidate_count': 1}

    def verify(self, a, b):
        result = verify_pair(self.catalog, {'matches': {'a': a, 'b': b}}, 'a~b', lambda *_: None)
        return result, application.file_proof({'media_verifications': {'a~b': result}}, 'a~b')

    def test_a_name_and_size_match_gives_no_proof(self):
        first, second = self.write('a.mp3'), self.write('b.mp3')
        result, proof = self.verify(self.match(first, 'mapped_path_and_size'), self.match(second, 'filename_and_size'))
        self.assertTrue(result['same_file_bytes'])
        self.assertIsNone(result['proof_kind'])
        self.assertIsNone(proof)
        # One file found by name and size for both entries: the second entry's own file was never read.
        result, proof = self.verify(self.match(first, 'filename_and_size'), self.match(first, 'filename_and_size'))
        self.assertIsNone(proof)
        # A result saved before proofs had kinds is no proof either.
        old = {'same_file_bytes': True, 'sha256': {'x': 'f' * 64}, 'paths': ['x', 'y']}
        self.assertIsNone(application.file_proof({'media_verifications': {'a~b': old}}, 'a~b'))

    def test_two_path_matched_files_with_identical_bytes_give_a_proof(self):
        first, second = self.write('a.mp3'), self.write('b.mp3')
        result, proof = self.verify(
            self.match(first, 'mapped_path_and_size'), self.match(second, 'mapped_path_and_size')
        )
        self.assertEqual(result['proof_kind'], 'identical_bytes')
        self.assertEqual(proof['kind'], 'identical_bytes')
        self.assertEqual(proof['paths'], [first['path'], second['path']])
        different = self.write('c.mp3', b'other audio')
        result, proof = self.verify(
            self.match(first, 'mapped_path_and_size'), self.match(different, 'mapped_path_and_size')
        )
        self.assertIsNone(proof)

    def test_one_file_found_by_path_for_both_entries_is_a_same_file_proof(self):
        first = self.write('a.mp3')
        result, proof = self.verify(
            self.match(first, 'mapped_path_and_size'), self.match(first, 'mapped_path_and_size')
        )
        self.assertEqual(result['proof_kind'], 'same_file')
        self.assertEqual(proof['kind'], 'same_file')
        # The recovery scan lists every piece of evidence of a candidate.
        listed = {**first, 'evidence': ['mapped_path_and_size', 'filename_and_size']}
        result, proof = self.verify(
            self.match(listed, 'mapped_path_and_size'), self.match(listed, 'mapped_path_and_size')
        )
        self.assertEqual(proof['kind'], 'same_file')
        named = {**first, 'evidence': ['filename_and_size']}
        result, proof = self.verify(self.match(listed, 'mapped_path_and_size'), self.match(named, 'filename_and_size'))
        self.assertIsNone(proof)


class CloudFirstSettingTests(unittest.TestCase):
    """#263: the cloud twin created first is suggested only while the setting is on."""

    def setUp(self):
        from test_cloud_twins import manual_cue, twin_catalog

        self.catalog, self.pair = twin_catalog(
            '2023-01-01 10:00:00', '2024-01-01 10:00:00', local_cues=[manual_cue('local')]
        )

    def test_on_by_default(self):
        self.assertEqual(self.catalog.preferred(self.pair)[0], 'cloud')
        self.assertFalse(self.catalog.describe(self.pair)['cloud_first_off'])

    def test_off_falls_back_to_the_usual_rules_and_says_so(self):
        self.catalog.cloud_first = False
        self.assertEqual(self.catalog.preferred(self.pair), ('local', 'Contains cues without automatic labels'))
        self.assertTrue(self.catalog.describe(self.pair)['cloud_first_off'])


class CarriedGridExportTests(ExportFixture):
    """The XML export writes the donor's TEMPO list, the reader checks it, and the native ZIP refuses it."""

    remove_b_from_xml = export_tests.IndependentExportTests.remove_b_from_xml
    attach_grid = export_tests.IndependentExportTests.attach_grid

    DECISION = {'a~b': {'action': 'merge', 'keeper': 'a', 'grid': 'donor', 'file_proof': PROOF}}

    def setUp(self):
        super().setUp()
        self.catalog.cues['a'] = []
        self.catalog.tracks['a']['grid_sha256'] = 'pqtz-timing-v1:a'
        self.catalog.tracks['b']['grid_sha256'] = 'pqtz-timing-v1:b'
        self.catalog.grid_relations = {'a~b': OFFSET}
        tree = etree.parse(str(self.xml))
        donor = tree.find(".//COLLECTION/TRACK[@TrackID='b']")
        donor.set('AverageBpm', '127.50')
        etree.SubElement(donor, 'TEMPO', Inizio='0.231', Bpm='127.50', Metro='4/4', Battito='1')
        etree.SubElement(donor, 'TEMPO', Inizio='60.231', Bpm='128.00', Metro='4/4', Battito='3')
        tree.write(str(self.xml), encoding='utf-8')

    def exported(self, result):
        tree = etree.parse(str(Path(result['directory']) / 'edited-collection.xml'))
        return tree.find(".//COLLECTION/TRACK[@TrackID='a']")

    def test_the_donors_xml_tempo_list_and_bpm_replace_the_keepers(self):
        originals = (self.backup.read_bytes(), self.xml.read_bytes())
        result = self.prepare('xml', decisions=self.DECISION)
        keeper = self.exported(result)
        self.assertEqual(
            [(t.get('Inizio'), t.get('Bpm'), t.get('Battito')) for t in keeper.findall('TEMPO')],
            [('0.231', '127.50', '1'), ('60.231', '128.00', '3')],
        )
        self.assertEqual(keeper.get('AverageBpm'), '127.50')
        self.assertEqual([child.tag for child in keeper], ['TEMPO', 'TEMPO', 'POSITION_MARK'])
        self.assertEqual(result['validation']['grids_carried'], {'tracks': 1, 'examples': ['a']})
        self.assertEqual(result['validation']['independent_verification']['status'], 'passed')
        self.assertEqual((self.backup.read_bytes(), self.xml.read_bytes()), originals)

    def test_a_decision_without_proof_keeps_the_keepers_grid(self):
        result = self.prepare('xml', decisions={'a~b': {'action': 'merge', 'keeper': 'a', 'grid': 'donor'}})
        keeper = self.exported(result)
        self.assertEqual([t.get('Inizio') for t in keeper.findall('TEMPO')], ['0.000'])
        self.assertEqual(result['validation']['grids_carried'], {'tracks': 0, 'examples': []})

    def test_a_donor_outside_the_xml_gives_its_grid_from_the_backup(self):
        self.remove_b_from_xml()
        self.attach_grid(anlz_file(pqtz_section(((1, 12495, 257), (2, 12501, 737)))))
        result = self.prepare('xml', decisions=self.DECISION)
        keeper = self.exported(result)
        self.assertEqual(
            [(t.get('Inizio'), t.get('Bpm'), t.get('Battito')) for t in keeper.findall('TEMPO')],
            [('0.257', '124.95', '1'), ('0.737', '125.01', '2')],
        )
        self.assertEqual(keeper.get('AverageBpm'), '128.00')
        self.assertEqual(result['validation']['independent_verification']['status'], 'passed')

    def test_verification_rejects_a_keeper_that_kept_its_own_grid(self):
        def keep_own_grid(c, d, r, path, p):
            result = export_xml(c, d, r, path, p)
            tree = etree.parse(str(path))
            keeper = tree.find(".//COLLECTION/TRACK[@TrackID='a']")
            for tempo in keeper.findall('TEMPO'):
                keeper.remove(tempo)
            keeper.insert(0, etree.Element('TEMPO', Inizio='0.000', Bpm='128.00', Metro='4/4', Battito='1'))
            tree.write(str(path), encoding='utf-8')
            return result

        with self.assertRaisesRegex(ValueError, 'Independent XML verification'):
            self.prepare('xml', decisions=self.DECISION, xml_writer=keep_own_grid)
        self.assertEqual(list_exports(self.root / 'exports'), [])

    def test_an_unreadable_donor_grid_names_the_track(self):
        self.remove_b_from_xml()
        with self.assertRaisesRegex(ValueError, 'beat grid of track b could not be read'):
            self.prepare('xml', decisions=self.DECISION)
        self.assertEqual(list_exports(self.root / 'exports'), [])

    def test_the_reader_decides_without_the_writers_grid_choice(self):
        real = engine.Catalog.merged_grid

        def carry_anyway(catalog, pair, keeper, donor, *args, **options):
            real(catalog, pair, keeper, donor, *args, **options)
            return {'track': donor, 'reason': 'identical_files'}, []

        with patch.object(engine.Catalog, 'merged_grid', carry_anyway):
            with self.assertRaisesRegex(ValueError, 'Independent XML verification'):
                self.prepare('xml', decisions={'a~b': {'action': 'merge', 'keeper': 'a'}})
        self.assertEqual(list_exports(self.root / 'exports'), [])

    def test_the_tempo_entries_read_from_a_donor_are_bounded(self):
        self.assertEqual(engine.MAX_CARRIED_TEMPO, 100_000)
        self.assertEqual(export_verification.MAX_CARRIED_TEMPO, 100_000)
        with patch.object(engine, 'MAX_CARRIED_TEMPO', 2), patch.object(export_verification, 'MAX_CARRIED_TEMPO', 2):
            self.assertEqual(
                self.prepare('xml', decisions=self.DECISION)['validation']['independent_verification']['status'],
                'passed',
            )
            tree = etree.parse(str(self.xml))
            donor = tree.find(".//COLLECTION/TRACK[@TrackID='b']")
            etree.SubElement(donor, 'TEMPO', Inizio='120.231', Bpm='128.00', Metro='4/4', Battito='1')
            tree.write(str(self.xml), encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'exceeds the size limit'):
                self.prepare('xml', decisions=self.DECISION)

    def keeper_auto_cue(self, kind=1, label='1.1Bars'):
        self.catalog.cues['a'] = [
            {'ID': 'cue-a', 'ContentID': 'a', 'Kind': kind, 'InMsec': 1000, 'OutMsec': -1, 'Comment': label}
        ]

    def keeper_auto_memory_cue(self):
        """The keeper's only cue is CUE(Auto); the donor brings a memory cue of its own."""
        self.keeper_auto_cue(kind=0, label='CUE(Auto)')
        self.catalog.cues['b'].append(
            {'ID': 'cue-b-intro', 'ContentID': 'b', 'Kind': 0, 'InMsec': 500, 'OutMsec': -1, 'Comment': 'Intro'}
        )

    def test_a_keeper_with_only_an_automatic_cue_takes_the_grid_without_it(self):
        self.keeper_auto_memory_cue()
        result = self.prepare('xml', decisions=self.DECISION)
        keeper = self.exported(result)
        self.assertEqual([t.get('Inizio') for t in keeper.findall('TEMPO')], ['0.231', '60.231'])
        self.assertEqual(sorted(m.get('Name') for m in keeper.findall('POSITION_MARK')), ['Intro', 'Label b'])
        self.assertEqual(result['validation']['independent_verification']['status'], 'passed')
        for kind in ('pair', 'zip'):
            with self.subTest(kind=kind), self.assertRaisesRegex(ValueError, "carry a donor's beat grid"):
                self.prepare(kind, decisions=self.DECISION)

    def test_the_reader_blocks_an_automatic_keeper_cue_kept_beside_a_carried_grid(self):
        self.keeper_auto_memory_cue()

        def keep_auto(c, d, r, path, p):
            result = export_xml(c, d, r, path, p)
            tree = etree.parse(str(path))
            keeper = tree.find(".//COLLECTION/TRACK[@TrackID='a']")
            etree.SubElement(keeper, 'POSITION_MARK', Name='CUE(Auto)', Type='0', Start='1.000', Num='-1')
            tree.write(str(path), encoding='utf-8')
            return result

        with self.assertRaisesRegex(ValueError, 'Independent XML verification'):
            self.prepare('xml', decisions=self.DECISION, xml_writer=keep_auto)
        real = engine.Catalog.merged_grid

        def restore_auto(catalog, pair, keeper, donor, out, *args, **options):
            before = [dict(c) for c in out]
            grid, warnings = real(catalog, pair, keeper, donor, out, *args, **options)
            out[:] = before
            return grid, warnings

        with patch.object(engine.Catalog, 'merged_grid', restore_auto):
            with self.assertRaisesRegex(ValueError, 'Independent XML verification'):
                self.prepare('xml', decisions=self.DECISION)
        self.assertEqual(list_exports(self.root / 'exports'), [])

    def test_a_keepers_unnamed_and_named_manual_cues_survive_and_keep_its_grid(self):
        unnamed = {'ID': 'cue-a0', 'ContentID': 'a', 'Kind': 0, 'InMsec': 700, 'OutMsec': -1, 'Comment': ''}
        named = {'ID': 'cue-a1', 'ContentID': 'a', 'Kind': 0, 'InMsec': 1000, 'OutMsec': -1, 'Comment': 'My intro'}
        self.catalog.cues['b'].append(
            {'ID': 'cue-b-intro', 'ContentID': 'b', 'Kind': 0, 'InMsec': 500, 'OutMsec': -1, 'Comment': 'Intro'}
        )
        for own, marks in (
            ([unnamed], [('0.500', 'Intro'), ('0.700', ''), ('2.000', 'Label b')]),
            ([unnamed, named], [('0.500', 'Intro'), ('0.700', ''), ('1.000', 'My intro'), ('2.000', 'Label b')]),
        ):
            with self.subTest(own=[c['Comment'] for c in own]):
                self.catalog.cues['a'] = [dict(c) for c in own]
                result = self.prepare('xml', decisions=self.DECISION)
                keeper = self.exported(result)
                self.assertEqual([t.get('Inizio') for t in keeper.findall('TEMPO')], ['0.000'])
                self.assertEqual(
                    sorted((m.get('Start'), m.get('Name')) for m in keeper.findall('POSITION_MARK')), marks
                )
                self.assertEqual(result['validation']['independent_verification']['status'], 'passed')
                shutil.rmtree(result['directory'])

    def test_the_reader_catches_an_unnamed_manual_keeper_cue_treated_as_automatic(self):
        # On hot cue B, where the donor's manual cue would replace an automatic one.
        self.catalog.cues['a'] = [
            {'ID': 'cue-a', 'ContentID': 'a', 'Kind': 2, 'InMsec': 1000, 'OutMsec': -1, 'Comment': ''}
        ]
        real = engine.is_auto
        with patch.object(engine, 'is_auto', lambda c: real(c) or not (c.get('Comment') or '').strip()):
            with self.assertRaisesRegex(ValueError, 'Independent verification failed: .*track a loses a manual cue'):
                self.prepare('xml', decisions=self.DECISION)
        self.assertEqual(list_exports(self.root / 'exports'), [])

    def test_the_reader_catches_a_named_keeper_cue_removed_by_the_merge(self):
        self.catalog.cues['a'] = [
            {'ID': 'cue-a', 'ContentID': 'a', 'Kind': 0, 'InMsec': 1000, 'OutMsec': -1, 'Comment': 'My intro'}
        ]
        real = engine.Catalog.merged_grid

        def remove_intro(catalog, pair, keeper, donor, out, *args, **options):
            result = real(catalog, pair, keeper, donor, out, *args, **options)
            out[:] = [c for c in out if c.get('Comment') != 'My intro']
            return result

        with patch.object(engine.Catalog, 'merged_grid', remove_intro):
            for decisions in (self.DECISION, {'a~b': {'action': 'merge', 'keeper': 'a'}}):
                with (
                    self.subTest(decisions=decisions),
                    self.assertRaisesRegex(ValueError, 'Independent verification failed: .*track a loses a manual cue'),
                ):
                    self.prepare('xml', decisions=decisions)
        self.assertEqual(list_exports(self.root / 'exports'), [])

    def test_the_readers_own_automatic_label_detection_decides(self):
        self.keeper_auto_memory_cue()
        with patch.object(export_verification, '_automatic', lambda c: False):
            with self.assertRaisesRegex(ValueError, 'Independent verification failed'):
                self.prepare('xml', decisions=self.DECISION)
        self.assertEqual(list_exports(self.root / 'exports'), [])

    def test_a_carried_grid_gives_the_slot_to_the_donors_automatic_cue_and_the_reader_checks_it(self):
        self.keeper_auto_cue()
        self.catalog.cues['b'].append(
            {'ID': 'cue-b-auto', 'ContentID': 'b', 'Kind': 1, 'InMsec': 1500, 'OutMsec': -1, 'Comment': '1.1Bars'}
        )
        decisions = {'a~b': {**self.DECISION['a~b'], 'prefer_auto': True}}
        result = self.prepare('xml', decisions=decisions)
        marks = [(m.get('Num'), m.get('Start'), m.get('Name')) for m in self.exported(result).findall('POSITION_MARK')]
        self.assertEqual(sorted(marks), [('0', '1.500', '1.1Bars'), ('1', '2.000', 'Label b')])
        self.assertEqual(result['validation']['independent_verification']['status'], 'passed')
        shutil.rmtree(result['directory'])
        real = engine.Catalog.merged_grid

        def empty_slot(catalog, pair, keeper, donor, out, *args, **options):
            result = real(catalog, pair, keeper, donor, out, *args, **options)
            out[:] = [c for c in out if c['Kind'] != 1]
            return result

        with patch.object(engine.Catalog, 'merged_grid', empty_slot):
            with self.assertRaisesRegex(ValueError, 'Independent verification failed: .*track a leaves a hot cue slot'):
                self.prepare('xml', decisions=decisions)

    def test_the_native_backup_refuses_a_carried_grid(self):
        for kind in ('pair', 'zip'):
            with (
                self.subTest(kind=kind),
                self.assertRaisesRegex(ValueError, r"carry a donor's beat grid on 1 staged keeper track \(Song a\)"),
            ):
                self.prepare(kind, decisions=self.DECISION)
        self.assertEqual(list_exports(self.root / 'exports'), [])


class TwoDonorExportTests(ExportFixture):
    """A keeper with two proven donors on different grids takes one grid, and the reader agrees which."""

    def setUp(self):
        super().setUp()
        with closing(mutable_copy(self.master)) as db:
            db.execute(
                'INSERT INTO djmdContent VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                (
                    'c',
                    'c-uuid',
                    'Song c',
                    'artist',
                    'album',
                    'genre',
                    'key',
                    100,
                    180,
                    12600,
                    0,
                    '2026-01-01',
                    'Private c',
                    0,
                    44100,
                    320,
                    'D:/Music/c.wav',
                    'D:/Music/c.wav',
                    0,
                    0,
                    0,
                    0,
                    1,
                    'old',
                    2000,
                ),
            )
            db.execute(
                'INSERT INTO djmdCue (ID,ContentID,ContentUUID,UUID,Kind,InMsec,OutMsec,Comment,Color,rb_local_deleted,'
                'rb_local_usn,rb_local_synced,updated_at,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                ('cue-c', 'c', 'c-uuid', 'cue-uuid-c', 3, 3000, -1, 'Label c', 0, 0, 0, 1, 'old', 'old'),
            )
            db.commit()
        self.write_backup()
        tree = etree.parse(str(self.xml))
        collection = tree.find('COLLECTION')
        collection.set('Entries', '3')
        donor = collection.find("TRACK[@TrackID='b']")
        donor.set('AverageBpm', '127.50')
        etree.SubElement(donor, 'TEMPO', Inizio='0.231', Bpm='127.50', Metro='4/4', Battito='1')
        third = etree.SubElement(
            collection,
            'TRACK',
            TrackID='c',
            Name='Song c',
            AverageBpm='126.00',
            Location='file://localhost/D:/Music/c.wav',
        )
        etree.SubElement(third, 'TEMPO', Inizio='0.462', Bpm='126.00', Metro='4/4', Battito='1')
        etree.SubElement(third, 'POSITION_MARK', Name='Label c', Type='0', Start='3.000', Num='2')
        tree.write(str(self.xml), encoding='utf-8')
        catalog = self.catalog
        catalog.cues['a'] = []
        catalog.cues['c'] = [
            {
                'ID': 'cue-c',
                'ContentID': 'c',
                'Kind': 3,
                'InMsec': 3000,
                'OutMsec': -1,
                'Comment': 'Label c',
                'representation': 'native',
            }
        ]
        catalog.tracks['c'] = {
            **catalog.tracks['b'],
            'track_id': 'c',
            'title': 'Song c',
            'rating': 0,
            'current_path': 'D:/Music/c.wav',
            'original_path': 'D:/Music/c.wav',
            'xml_location': 'file://localhost/D:/Music/c.wav',
        }
        for name, created in (('a', at(2022)), ('b', at(2023)), ('c', at(2024))):
            catalog.tracks[name].update(grid_sha256='pqtz-timing-v1:' + name, created_at=created, rating=0)
        catalog.pairs['a~c'] = {'a': 'a', 'b': 'c'}
        catalog.grid_relations = {'a~b': OFFSET, 'a~c': OFFSET}
        self.proofs = {pair: {**PROOF, 'sha256': pair.replace('~', '') * 32} for pair in ('a~b', 'a~c')}
        catalog.file_proofs = dict(self.proofs)

    def decisions(self, **second):
        return {
            'a~b': {'action': 'merge', 'keeper': 'a', 'grid': 'donor', 'file_proof': self.proofs['a~b']},
            'a~c': {'action': 'merge', 'keeper': 'a', 'grid': 'donor', 'file_proof': self.proofs['a~c'], **second},
        }

    def keeper_tempo(self, result):
        tree = etree.parse(str(Path(result['directory']) / 'edited-collection.xml'))
        keeper = tree.find(".//COLLECTION/TRACK[@TrackID='a']")
        return [t.get('Inizio') for t in keeper.findall('TEMPO')], keeper.get('AverageBpm')

    def test_the_first_proven_donor_gives_its_grid_unless_the_newest_donor_wins(self):
        result = self.prepare('xml', decisions=self.decisions())
        self.assertEqual(self.keeper_tempo(result), (['0.231'], '127.50'))
        self.assertEqual(result['validation']['independent_verification']['status'], 'passed')
        shutil.rmtree(result['directory'])
        result = self.prepare('xml', decisions=self.decisions(donor_rule='newest'))
        self.assertEqual(self.keeper_tempo(result), (['0.462'], '126.00'))
        self.assertEqual(result['validation']['independent_verification']['status'], 'passed')

    def test_the_last_cue_edit_decides_between_donors_in_the_export(self):
        # c was created later, but b's cue was edited last.
        self.catalog.cues['b'][0]['updated_at'] = '2025-06-01 10:00:00.000 +00:00'
        self.catalog.cues['c'][0]['updated_at'] = '2024-06-01 10:00:00.000 +00:00'
        decisions = self.decisions(donor_rule='newest')
        result = self.prepare('xml', decisions=decisions)
        # b's grid was carried first and c, edited earlier, does not replace it.
        self.assertEqual(self.keeper_tempo(result), (['0.231'], '127.50'))
        self.assertEqual(result['validation']['independent_verification']['status'], 'passed')
        shutil.rmtree(result['directory'])
        # The reader decides by the edit times on its own: a writer that goes by creation is blocked.
        real = engine.Catalog.merged_grid

        def by_creation(catalog, pair, keeper, donor, *args, **options):
            grid, warnings = real(catalog, pair, keeper, donor, *args, **options)
            return ({'track': 'c', 'reason': 'identical_files'}, warnings) if donor == 'c' else (grid, warnings)

        with patch.object(engine.Catalog, 'merged_grid', by_creation):
            with self.assertRaisesRegex(ValueError, 'Independent XML verification'):
                self.prepare('xml', decisions=decisions)

    def test_the_reader_blocks_the_wrong_donors_grid(self):
        real = engine.Catalog.merged_grid

        def last_donor(catalog, pair, keeper, donor, *args, **options):
            grid, warnings = real(catalog, pair, keeper, donor, *args, **options)
            return ({'track': 'c', 'reason': 'identical_files'}, warnings) if donor == 'c' else (grid, warnings)

        with patch.object(engine.Catalog, 'merged_grid', last_donor):
            with self.assertRaisesRegex(ValueError, 'Independent XML verification'):
                self.prepare('xml', decisions=self.decisions())
        self.assertEqual(list_exports(self.root / 'exports'), [])

    def test_a_stored_proof_the_catalog_no_longer_has_is_not_used(self):
        self.catalog.file_proofs = {'a~c': self.proofs['a~c']}
        result = self.prepare('xml', decisions=self.decisions())
        # b's proof is stale, so b keeps its cues on its own grid and the keeper keeps its grid.
        self.assertEqual(self.keeper_tempo(result), (['0.000'], None))
        self.assertEqual(result['validation']['independent_verification']['status'], 'passed')
        shutil.rmtree(result['directory'])
        # With the newest donor winning, c, the only donor still proven, gives its grid.
        result = self.prepare('xml', decisions=self.decisions(donor_rule='newest'))
        self.assertEqual(self.keeper_tempo(result), (['0.462'], '126.00'))
        self.assertEqual(result['validation']['independent_verification']['status'], 'passed')


class WorkspaceSettingTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        built = catalog(ratings=(3, 5, 0))
        built.metadata = {'name': 'fixture'}
        built.refresh_counts()
        self.session = {
            'id': 'c' * 32,
            'name': 'fixture',
            'metadata': built.metadata,
            'catalog': built,
            'decisions': {},
            'relocations': {},
            'events': [],
            'policy': 'newest',
            'backup_acknowledged': None,
            'held_pairs': {},
            'batches': [],
            'last_batch': [],
            'media_verifications': {},
            'export_target': 'auto',
        }
        for name, value in (
            ('DATA', self.root),
            ('sessions', {self.session['id']: self.session}),
            ('active', self.session['id']),
        ):
            patcher = patch.object(application, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.client = workspace_client(application)
        self.headers = {'X-Workbench-Token': application.TOKEN}

    def test_staging_takes_the_file_proof_from_the_workspace_not_the_request(self):
        stage = application.stage
        stage(self.session, 'd1~k', {'action': 'merge', 'keeper': 'k', 'file_proof': PROOF, 'rating_rule': 'highest'})
        self.assertNotIn('file_proof', self.session['decisions']['d1~k'])
        self.session['decisions'].clear()
        self.session['media_verifications']['d1~k'] = verified()
        stage(self.session, 'd1~k', {'action': 'merge', 'keeper': 'k', 'rating_rule': 'highest'})
        self.assertEqual(self.session['decisions']['d1~k']['grid'], 'donor')
        self.assertEqual(self.session['decisions']['d1~k']['file_proof'], PROOF)
        self.session['decisions'].clear()
        stage(self.session, 'd1~k', {'action': 'merge', 'keeper': 'k', 'grid': 'keeper', 'rating_rule': 'highest'})
        self.assertNotIn('file_proof', self.session['decisions']['d1~k'])
        self.session['media_verifications']['d1~k'] = verified(same=False)
        self.session['decisions'].clear()
        stage(self.session, 'd1~k', {'action': 'merge', 'keeper': 'k', 'rating_rule': 'highest'})
        self.assertNotIn('file_proof', self.session['decisions']['d1~k'])

    def test_the_staging_routes_ignore_a_proof_sent_by_the_page(self):
        forged = {**PROOF, 'sha256': 'a' * 64}
        response = self.client.post(
            '/api/decision',
            json={'pair': 'd1~k', 'action': 'merge', 'keeper': 'k', 'rating_rule': 'highest', 'file_proof': forged},
            headers=self.headers,
        )
        self.assertEqual(response.status_code, 200, response.json)
        self.assertNotIn('file_proof', self.session['decisions']['d1~k'])
        self.session['decisions'].clear()
        response = self.client.post('/api/bulk', json={'mode': 'ready', 'file_proof': forged}, headers=self.headers)
        self.assertEqual((response.status_code, response.json.get('count')), (200, 1), response.json)
        self.assertEqual(list(self.session['decisions']), ['d2~k'])
        self.assertNotIn('file_proof', self.session['decisions']['d2~k'])
        self.session['decisions'].clear()
        response = self.client.post(
            '/api/group/stage',
            json={'track_ids': ['k', 'd2'], 'keeper': 'k', 'file_proof': forged},
            headers=self.headers,
        )
        self.assertEqual((response.status_code, response.json.get('count')), (200, 1), response.json)
        self.assertNotIn('file_proof', self.session['decisions']['d2~k'])

    def views(self, pair='d1~k'):
        """The grid the inspector names, the staged result's and the one the export uses."""
        detail = self.client.get('/api/pair/' + pair).json
        _, results = decision_map(self.session['catalog'], self.session['decisions'])
        return detail['grid_choice']['k'], detail['staged_result']['grid'], results['k']['grid']

    def test_verifying_after_staging_brings_the_proof_into_the_staged_merge(self):
        application.stage(self.session, 'd1~k', {'action': 'merge', 'keeper': 'k', 'rating_rule': 'highest'})
        self.assertEqual(self.views(), ({'track': 'k', 'reason': 'no_proof'},) * 3)
        before = revision(self.session, self.root)
        with application.lock:
            application.record_verification(self.session, 'd1~k', verified())
        self.assertEqual(self.session['decisions']['d1~k']['file_proof'], PROOF)
        self.assertEqual(self.views(), ({'track': 'd1', 'reason': 'identical_files'},) * 3)
        self.assertNotEqual(revision(self.session, self.root), before)
        self.assertIn('Beat grid proof stored in the staged merge d1~k', [e['text'] for e in self.session['events']])

    def test_a_differing_verify_or_a_new_scan_takes_the_proof_out_of_the_staged_merge(self):
        with application.lock:
            application.record_verification(self.session, 'd1~k', verified())
        application.stage(self.session, 'd1~k', {'action': 'merge', 'keeper': 'k', 'rating_rule': 'highest'})
        self.assertEqual(self.views(), ({'track': 'd1', 'reason': 'identical_files'},) * 3)
        with application.lock:
            application.record_verification(self.session, 'd1~k', verified(same=False))
        self.assertNotIn('file_proof', self.session['decisions']['d1~k'])
        self.assertEqual(self.views(), ({'track': 'k', 'reason': 'no_proof'},) * 3)
        self.assertIn('Beat grid proof removed from the staged merge d1~k', [e['text'] for e in self.session['events']])
        with application.lock:
            application.record_verification(self.session, 'd1~k', verified())
        self.assertEqual(self.views(), ({'track': 'd1', 'reason': 'identical_files'},) * 3)
        with application.lock:
            application.clear_verifications(self.session)
        self.assertNotIn('file_proof', self.session['decisions']['d1~k'])
        self.assertEqual(self.views(), ({'track': 'k', 'reason': 'no_proof'},) * 3)

    def test_an_unticked_grid_stays_the_keepers_after_a_verify(self):
        application.stage(
            self.session, 'd1~k', {'action': 'merge', 'keeper': 'k', 'rating_rule': 'highest', 'grid': 'keeper'}
        )
        with application.lock:
            application.record_verification(self.session, 'd1~k', verified())
        self.assertNotIn('file_proof', self.session['decisions']['d1~k'])
        _, results = decision_map(self.session['catalog'], self.session['decisions'])
        self.assertEqual(results['k']['grid'], {'track': 'k', 'reason': 'not_requested'})

    def test_a_stored_proof_that_differs_from_the_catalogs_is_dropped(self):
        with application.lock:
            application.record_verification(self.session, 'd1~k', verified())
        application.stage(self.session, 'd1~k', {'action': 'merge', 'keeper': 'k', 'rating_rule': 'highest'})
        self.session['catalog'].file_proofs = {'d1~k': {**PROOF, 'sha256': 'a' * 64}}
        _, results = decision_map(self.session['catalog'], self.session['decisions'])
        self.assertEqual(results['k']['grid'], {'track': 'k', 'reason': 'no_proof'})

    def test_staging_rejects_unknown_or_competing_rules(self):
        for choice in (
            {'rating_rule': 'loudest'},
            {'donor_rule': 'oldest'},
            {'grid': 'other'},
            {'rating_rule': 'highest', 'prefer_rating': True},
        ):
            with self.subTest(choice=choice), self.assertRaises(ValueError):
                application.stage(self.session, 'd1~k', {'action': 'merge', 'keeper': 'k', **choice})
        self.assertEqual(self.session['decisions'], {})

    def test_the_pair_detail_shows_the_staged_result_and_its_rules(self):
        application.stage(self.session, 'd1~k', {'action': 'merge', 'keeper': 'k', 'rating_rule': 'highest'})
        detail = self.client.get('/api/pair/d1~k').json
        self.assertEqual(detail['staged_result']['rating'], 5)
        self.assertEqual(
            detail['staged_result']['decided'],
            [{'type': 'rating', 'rule': 'highest_rating', 'track': 'd1', 'value': 5}],
        )
        self.assertEqual(detail['staged_result']['grid'], {'track': 'k', 'reason': 'no_proof'})
        self.assertIsNone(self.client.get('/api/pair/d2~k').json['staged_result'])

    def test_the_cloud_first_setting_is_saved_with_the_workspace(self):
        self.assertTrue(application.summary(self.session)['cloud_first_keeper'])
        response = self.client.post('/api/policy', json={'cloud_first_keeper': False}, headers=self.headers)
        self.assertEqual(response.status_code, 200, response.json)
        job = response.json['job']
        for _ in range(200):
            status = self.client.get('/api/tasks/' + job).json
            if status['status'] != 'running':
                break
            time.sleep(0.02)
        self.assertEqual(status['status'], 'complete', status)
        self.assertFalse(self.session['cloud_first_keeper'])
        self.assertFalse(self.session['catalog'].cloud_first)
        self.assertEqual(self.session['policy'], 'newest')
        self.assertFalse(application.summary(self.session)['cloud_first_keeper'])
        rejected = self.client.post('/api/policy', json={'cloud_first_keeper': 'no'}, headers=self.headers)
        self.assertEqual(rejected.status_code, 400)

    def test_prepare_export_counts_and_releases_the_merges_that_carry_a_grid(self):
        from export_verification import planned_grids, require_native_merge_grids

        with application.lock:
            application.record_verification(self.session, 'd1~k', verified())
        application.stage(self.session, 'd1~k', {'action': 'merge', 'keeper': 'k', 'rating_rule': 'highest'})
        found = self.client.get('/api/merges/carried-grids').json
        self.assertEqual(found, {'count': 1, 'keepers': 1, 'titles': ['Song']})
        refused = self.client.post('/api/merges/keep-grid', json={'selection': 'other'}, headers=self.headers)
        self.assertEqual(refused.status_code, 400)
        events = len(self.session['events'])
        response = self.client.post('/api/merges/keep-grid', json={'selection': 'carried_grids'}, headers=self.headers)
        self.assertEqual((response.status_code, response.json['count']), (200, 1), response.json)
        choice = self.session['decisions']['d1~k']
        self.assertEqual(choice['grid'], 'keeper')
        self.assertNotIn('file_proof', choice)
        self.assertEqual(len(self.session['events']), events + 1)
        self.assertEqual(self.client.get('/api/merges/carried-grids').json['count'], 0)
        _, results = decision_map(self.session['catalog'], self.session['decisions'])
        require_native_merge_grids(
            self.session['catalog'],
            results,
            'zip',
            planned_grids(self.session['catalog'], self.session['decisions'], results),
        )
        # A later verify leaves the unticked grid alone.
        with application.lock:
            application.record_verification(self.session, 'd1~k', verified())
        self.assertEqual(self.session['decisions']['d1~k']['grid'], 'keeper')

    def test_toggling_the_cloud_first_setting_changes_the_workspace_revision(self):
        before = revision(self.session, self.root)
        self.session['cloud_first_keeper'] = False
        self.assertNotEqual(revision(self.session, self.root), before)


class CloudFirstReloadTests(unittest.TestCase):
    """#263: the setting comes back from state.json; a workspace saved without it keeps the suggestion on."""

    def load(self, saved):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        sid = 'd' * 32
        folder = root / sid
        folder.mkdir()
        metadata = {
            'name': 'Saved',
            'source': str(folder / 'catalog.sqlite3'),
            'zip_path': 'synthetic.zip',
            'xml_path': 'synthetic.xml',
            'pair_signature': 'fixed',
        }
        (folder / 'state.json').write_text(json.dumps({'id': sid, 'metadata': metadata, 'events': [], **saved}))
        loaded = SimpleNamespace(tracks={}, pairs={}, refresh_counts=lambda: None)
        with (
            patch.object(application, 'DATA', root),
            patch.object(application, 'sessions', {}),
            patch.object(application, 'active', None),
            patch.object(application, 'Catalog', return_value=loaded),
            patch.object(application, 'check_inputs', return_value={}),
            patch.object(application, 'enrich_usage'),
        ):
            application.load_session(metadata, sid, lambda *_: None)
            return application.sessions[sid], loaded

    def test_the_saved_setting_is_restored(self):
        session, loaded = self.load({'cloud_first_keeper': False})
        self.assertFalse(session['cloud_first_keeper'])
        self.assertFalse(loaded.cloud_first)

    def test_a_workspace_saved_without_the_setting_keeps_it_on(self):
        session, loaded = self.load({})
        self.assertTrue(session['cloud_first_keeper'])
        self.assertTrue(loaded.cloud_first)

    def test_saved_byte_comparisons_give_the_catalog_its_proofs(self):
        session, loaded = self.load({'media_verifications': {'d1~k': verified(), 'd2~k': verified('d2~k', same=False)}})
        self.assertEqual(loaded.file_proofs, {'d1~k': PROOF})


if __name__ == '__main__':
    unittest.main()

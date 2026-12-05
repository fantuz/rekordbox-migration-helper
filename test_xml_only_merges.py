"""Staged merges that carry XML-only cues are found and unstaged in one step."""

from collections import defaultdict
from pathlib import Path
from time import perf_counter
import json
import tempfile
import unittest
from unittest.mock import patch

import app as application
from engine import Catalog, decision_map
from export_verification import keeper_titles, require_native_merge_cues, xml_only_cue_merges
from test_support import workspace_client
from workspace_safety import revision


def native_cue(track, kind=1, start=1000):
    return {
        'ID': f'native:{track}:{kind}',
        'ContentID': track,
        'Kind': kind,
        'InMsec': start,
        'OutMsec': -1,
        'Comment': 'Intro',
        'representation': 'native',
    }


def xml_cue(track, kind=3, start=3500):
    return {
        'ID': f'xml:{track}:{kind}:{start / 1000:.3f}',
        'ContentID': track,
        'Kind': kind,
        'InMsec': start,
        'OutMsec': -1,
        'Comment': 'XML only',
        'representation': 'xml',
    }


class SyntheticCatalog:
    """Build a catalogue in memory. No backup, XML or audio file is opened."""

    def __init__(self):
        catalog = Catalog.__new__(Catalog)
        catalog.policy = 'newest'
        catalog.source_cue_conflicts = defaultdict(list)
        catalog.cues = defaultdict(list)
        catalog.tracks = {}
        catalog.pairs = {}
        catalog.metadata = {'name': 'Synthetic library', 'version': '7.0'}
        catalog.counts = {}
        catalog.descriptions = {}
        self.catalog = catalog

    def track(self, identity, *cues, native=True):
        self.catalog.tracks[identity] = {'track_id': identity, 'title': 'Song ' + identity, 'artist': 'DJ', 'rating': 0}
        self.catalog.cues[identity] = [*([native_cue(identity)] if native else []), *cues]

    def pair(self, keeper, donor):
        self.catalog.add_pair(keeper, donor, 1)
        return '~'.join(sorted((keeper, donor)))


def review_catalog():
    """Seven pairs. Four staged merges put an XML-only cue on their keeper, two do not, one pair is skipped."""
    build = SyntheticCatalog()
    build.track('k1')
    build.track('d1', xml_cue('d1'))
    build.track('k2', xml_cue('k2'))
    build.track('d2')
    build.track('k3')
    build.track('d3')
    build.track('k4')
    build.track('d4a')
    build.track('d4b', xml_cue('d4b'))
    # The donor's only cue comes from the XML and repeats the keeper's native cue, so the merge drops it.
    build.track('k5')
    build.track('d5', {**xml_cue('d5', kind=1, start=1000), 'Comment': 'Intro'}, native=False)
    build.track('k6', xml_cue('k6'))
    build.track('d6')
    groups = (
        ('donor_cue', 'k1', 'd1'),
        ('keeper_cue', 'k2', 'd2'),
        ('native', 'k3', 'd3'),
        ('group_first', 'k4', 'd4a'),
        ('group_second', 'k4', 'd4b'),
        ('repeated', 'k5', 'd5'),
        ('skipped', 'k6', 'd6'),
    )
    pairs = {name: build.pair(keeper, donor) for name, keeper, donor in groups}
    decisions = {pairs[name]: {'action': 'merge', 'keeper': keeper} for name, keeper, _ in groups}
    decisions[pairs['skipped']] = {'action': 'skip'}
    return build.catalog, pairs, decisions


class XmlOnlyCueMergeTests(unittest.TestCase):
    def setUp(self):
        self.catalog, self.pairs, self.decisions = review_catalog()
        self.affected = [self.pairs[name] for name in ('donor_cue', 'keeper_cue', 'group_first', 'group_second')]

    def refused(self, decisions):
        _, results = decision_map(self.catalog, decisions)
        try:
            require_native_merge_cues(self.catalog, results, 'pair')
        except ValueError as error:
            return str(error)
        return None

    def test_staged_merges_whose_keeper_receives_an_xml_only_cue_are_returned(self):
        found = xml_only_cue_merges(self.catalog, self.decisions)
        self.assertEqual(found, {'pairs': self.affected, 'keepers': ['k1', 'k2', 'k4']})

    def test_a_dropped_donor_cue_a_skipped_pair_and_native_cues_are_left_out(self):
        found = xml_only_cue_merges(self.catalog, self.decisions)
        for name in ('native', 'repeated', 'skipped'):
            self.assertNotIn(self.pairs[name], found['pairs'], name)

    def test_the_selection_and_the_export_refusal_name_the_same_keepers(self):
        message = self.refused(self.decisions)
        self.assertIn('XML-only cues on 3 staged keeper tracks (Song k1, Song k2, Song k4)', message)
        remaining = {
            pair: choice
            for pair, choice in self.decisions.items()
            if pair not in xml_only_cue_merges(self.catalog, self.decisions)['pairs']
        }
        self.assertIsNone(self.refused(remaining))
        self.assertEqual(xml_only_cue_merges(self.catalog, remaining), {'pairs': [], 'keepers': []})

    def test_every_merge_into_an_affected_keeper_is_returned(self):
        # Undoing only the second donor would leave a group that was never reviewed in that form.
        found = xml_only_cue_merges(self.catalog, self.decisions)
        self.assertIn(self.pairs['group_first'], found['pairs'])
        self.assertIn(self.pairs['group_second'], found['pairs'])

    def test_nothing_is_returned_without_decisions(self):
        self.assertEqual(xml_only_cue_merges(self.catalog, {}), {'pairs': [], 'keepers': []})

    def test_keeper_titles_are_single_lines_with_a_limit_and_fall_back_to_the_track_id(self):
        keepers = xml_only_cue_merges(self.catalog, self.decisions)['keepers']
        self.catalog.tracks['k2']['title'] = '  Spaced \n title  '
        self.catalog.tracks['k4']['title'] = ''
        self.assertEqual(keeper_titles(self.catalog, keepers, 2), ['Song k1', 'Spaced title'])
        self.assertEqual(keeper_titles(self.catalog, keepers, 5), ['Song k1', 'Spaced title', 'k4'])
        self.assertEqual(keeper_titles(self.catalog, ['unknown'], 5), ['unknown'])


class WorkspaceFixture(unittest.TestCase):
    def workspace(self, catalog, decisions):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.session = {
            'id': 'b' * 32,
            'name': catalog.metadata['name'],
            'metadata': catalog.metadata,
            'catalog': catalog,
            'decisions': decisions,
            'relocations': {},
            'events': [],
            'policy': 'newest',
            'backup_acknowledged': None,
            'held_pairs': {},
            'batches': [{'decisions': list(decisions), 'previous_held': {}}],
            'last_batch': list(decisions),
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
        writes = patch.object(application, 'persist', wraps=application.persist)
        self.persist = writes.start()
        self.addCleanup(writes.stop)

    def saved(self):
        return json.loads((self.root / self.session['id'] / 'state.json').read_text(encoding='utf-8'))

    def undo(self, body, **kwargs):
        return self.client.post('/api/merges/undo', json=body, headers=kwargs.pop('headers', self.headers), **kwargs)


class XmlOnlyCueMergeRouteTests(WorkspaceFixture):
    def setUp(self):
        catalog, self.pairs, decisions = review_catalog()
        self.workspace(catalog, decisions)
        self.affected = [self.pairs[name] for name in ('donor_cue', 'keeper_cue', 'group_first', 'group_second')]
        self.unrelated = {
            self.pairs[name]: dict(self.session['decisions'][self.pairs[name]])
            for name in ('native', 'repeated', 'skipped')
        }

    def test_read_route_reports_the_count_and_keeper_titles(self):
        response = self.client.get('/api/merges/xml-only-cues')
        self.assertEqual(response.status_code, 200, response.json)
        self.assertEqual(response.json, {'count': 4, 'keepers': 3, 'titles': ['Song k1', 'Song k2', 'Song k4']})
        self.persist.assert_not_called()

    def test_read_route_reports_nothing_without_xml_only_cues(self):
        for pair in self.affected:
            self.session['decisions'].pop(pair)
        response = self.client.get('/api/merges/xml-only-cues')
        self.assertEqual(response.json, {'count': 0, 'keepers': 0, 'titles': []})

    def test_read_route_needs_a_loaded_workspace(self):
        with patch.object(application, 'active', None):
            response = self.client.get('/api/merges/xml-only-cues')
        self.assertEqual((response.status_code, response.json['error']), (400, 'Load a backup and XML first'))

    def test_undo_removes_exactly_the_affected_merges_in_one_state_write(self):
        response = self.undo({'selection': 'xml_only_cues'})
        self.assertEqual(response.status_code, 200, response.json)
        self.assertEqual((response.json['count'], response.json['not_staged']), (4, 0))
        self.assertEqual(self.session['decisions'], self.unrelated)
        self.persist.assert_called_once()
        self.assertEqual(self.saved()['decisions'], self.unrelated)
        self.assertEqual([event['text'] for event in self.session['events']], ['Unstaged 4 merges with XML-only cues'])
        summary = response.json['session']
        self.assertEqual((summary['staged'], summary['skipped']), (2, 1))
        self.assertEqual(summary['revision'], revision(self.session, self.root))
        self.assertEqual(response.headers['X-Workbench-Revision'], summary['revision'])
        # The export refusal and the notice have nothing left to report.
        self.assertEqual(self.client.get('/api/merges/xml-only-cues').json['count'], 0)
        _, results = decision_map(self.session['catalog'], self.session['decisions'])
        require_native_merge_cues(self.session['catalog'], results, 'pair')

    def test_undo_with_nothing_to_unstage_writes_nothing(self):
        for pair in self.affected:
            self.session['decisions'].pop(pair)
        response = self.undo({'selection': 'xml_only_cues'})
        self.assertEqual(response.status_code, 200, response.json)
        self.assertEqual((response.json['count'], response.json['not_staged']), (0, 0))
        self.assertEqual(response.json['session']['staged'], 2)
        self.assertEqual(self.session['decisions'], self.unrelated)
        self.assertEqual(self.session['events'], [])
        self.persist.assert_not_called()
        empty = self.undo({'pairs': []})
        self.assertEqual((empty.status_code, empty.json['count']), (200, 0))
        self.persist.assert_not_called()

    def test_explicit_pairs_undo_only_the_listed_staged_merges(self):
        before = dict(self.session['decisions'])
        listed = [
            self.pairs['donor_cue'],
            self.pairs['native'],
            self.pairs['skipped'],
            'missing~pair',
            self.pairs['native'],
        ]
        response = self.undo({'pairs': listed})
        self.assertEqual(response.status_code, 200, response.json)
        # A skipped pair and an unknown pair are not staged merges. A repeated identifier counts once.
        self.assertEqual((response.json['count'], response.json['not_staged']), (2, 2))
        expected = {pair: choice for pair, choice in before.items() if pair not in listed[:2]}
        self.assertEqual(self.session['decisions'], expected)
        self.assertEqual(self.session['decisions'][self.pairs['skipped']], {'action': 'skip'})
        self.persist.assert_called_once()
        self.assertEqual(
            [event['text'] for event in self.session['events']],
            ['Unstaged 2 selected merges; 2 listed pairs had no staged merge'],
        )
        self.assertEqual(self.client.get('/api/merges/xml-only-cues').json['count'], 3)

    def test_explicit_pairs_that_are_not_staged_change_nothing(self):
        before = dict(self.session['decisions'])
        response = self.undo({'pairs': ['missing~pair', self.pairs['skipped']]})
        self.assertEqual((response.status_code, response.json['count'], response.json['not_staged']), (200, 0, 2))
        self.assertEqual(self.session['decisions'], before)
        self.persist.assert_not_called()

    def test_undo_refuses_an_unclear_selection(self):
        before = dict(self.session['decisions'])
        for body in (
            {},
            {'selection': 'everything'},
            {'selection': 'xml_only_cues', 'pairs': [self.pairs['native']]},
            {'pairs': self.pairs['native']},
            {'pairs': [self.pairs['native'], 7]},
            ['selection'],
        ):
            response = self.undo(body)
            self.assertEqual(response.status_code, 400, body)
            self.assertIn('Choose', response.json['error'])
        self.assertEqual(self.session['decisions'], before)
        self.persist.assert_not_called()

    def test_undo_is_bound_to_the_reviewed_workspace_revision(self):
        before = dict(self.session['decisions'])
        raw = application.app.test_client()
        current = revision(self.session, self.root)
        body = {'selection': 'xml_only_cues'}
        cases = (
            ({}, 403),
            ({'X-Workbench-Token': application.TOKEN}, 409),
            ({'X-Workbench-Token': application.TOKEN, 'X-Workbench-Workspace': self.session['id']}, 409),
            ({**self.headers, 'X-Workbench-Workspace': self.session['id'], 'X-Workbench-Revision': 'stale'}, 409),
            ({**self.headers, 'X-Workbench-Workspace': 'c' * 32, 'X-Workbench-Revision': current}, 409),
        )
        for headers, status in cases:
            response = raw.post('/api/merges/undo', json=body, headers=headers)
            self.assertEqual(response.status_code, status, headers)
            if status == 409:
                self.assertEqual(response.json['conflict'], 'workspace')
        self.assertEqual(self.session['decisions'], before)
        self.assertEqual(self.session['events'], [])
        self.persist.assert_not_called()
        # A decision made in another tab changes the revision this client reviewed.
        self.session['decisions'].pop(self.pairs['native'])
        stale = raw.post(
            '/api/merges/undo',
            json=body,
            headers={**self.headers, 'X-Workbench-Workspace': self.session['id'], 'X-Workbench-Revision': current},
        )
        self.assertEqual((stale.status_code, stale.json['conflict']), (409, 'workspace'))
        self.assertEqual(len(self.session['decisions']), len(before) - 1)
        accepted = raw.post(
            '/api/merges/undo',
            json=body,
            headers={
                **self.headers,
                'X-Workbench-Workspace': self.session['id'],
                'X-Workbench-Revision': revision(self.session, self.root),
            },
        )
        self.assertEqual((accepted.status_code, accepted.json['count']), (200, 4))

    def test_a_failed_state_write_restores_the_staged_merges(self):
        before = dict(self.session['decisions'])
        self.persist.side_effect = OSError('disk full')
        with self.assertLogs(application.app.logger, 'ERROR'):
            response = self.undo({'selection': 'xml_only_cues'})
        self.assertEqual(response.status_code, 500)
        self.assertEqual(self.session['decisions'], before)
        self.assertEqual(self.session['events'], [])


class LargeWorkspaceUndoTests(WorkspaceFixture):
    STAGED = 14_000
    AFFECTED = 300

    def setUp(self):
        build = SyntheticCatalog()
        decisions = {}
        step = self.STAGED // self.AFFECTED
        for number in range(self.STAGED):
            keeper, donor = f'{number:05d}k', f'{number:05d}d'
            build.track(keeper)
            build.track(donor, *([xml_cue(donor)] if number % step == 0 and number // step < self.AFFECTED else []))
            decisions[build.pair(keeper, donor)] = {
                'action': 'merge',
                'keeper': keeper,
                'prefer_auto': False,
                'prefer_rating': False,
            }
        self.workspace(build.catalog, decisions)

    def test_three_hundred_of_fourteen_thousand_merges_are_unstaged_by_one_request(self):
        self.assertEqual(self.client.get('/api/merges/xml-only-cues').json['count'], self.AFFECTED)
        started = perf_counter()
        response = self.undo({'selection': 'xml_only_cues'})
        elapsed = perf_counter() - started
        self.assertEqual(response.status_code, 200, response.json)
        self.assertEqual(response.json['count'], self.AFFECTED)
        self.assertEqual(response.json['session']['staged'], self.STAGED - self.AFFECTED)
        self.persist.assert_called_once()
        self.assertEqual(len(self.saved()['decisions']), self.STAGED - self.AFFECTED)
        # One decision request took about 0.25 s at this size, so 300 of them took over a minute.
        self.assertLess(elapsed, 5, f'{elapsed:.2f} s')


if __name__ == '__main__':
    unittest.main()

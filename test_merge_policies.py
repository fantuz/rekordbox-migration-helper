"""Merge policies: the donor's grid for byte-identical files, conflict rules and the cloud-first keeper (#255, #263)."""

from collections import defaultdict
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from lxml import etree

import app as application
from engine import Catalog, decision_map, export_xml
from file_workflow import list_exports
from test_asset_formats import anlz_file, pqtz_section
from test_export_verification import ExportFixture
import test_export_verification as export_tests
from test_support import workspace_client

PROOF = 'f' * 64
OFFSET = {'kind': 'offset', 'ms': 231, 'percent': 50}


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
        **extra,
    }


def catalog(
    keeper_cues=(),
    first_cues=(cue('d1'),),
    second_cues=(),
    grids=('k', 'd1', 'd2'),
    created=('2022-01-01', '2023-01-01', '2024-01-01'),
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
        self.assertIn({'type': 'grid', 'rule': 'newest_donor', 'track': 'd2'}, newest['decided'])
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
        self.assertIn({'type': 'cue_slot', 'rule': 'newest_donor', 'kind': 1, 'track': 'd2'}, merged['decided'])

    def test_an_older_donor_loses_the_slot_to_a_newer_one_staged_before_it(self):
        built = catalog(
            first_cues=[cue('d1', start=10000)], second_cues=[cue('d2', start=20000)], grids=('g', 'g', 'g')
        )
        result = built.merge(built.pairs['d2~k'], 'k', donor_rule='newest')
        result['donors'] = ['d2']
        merged = built.merge(built.pairs['d1~k'], 'k', accumulated=result, donor_rule='newest')
        self.assertEqual(merged['conflicts'], [])
        self.assertEqual([c['InMsec'] for c in merged['cues']], [20000])
        self.assertIn({'type': 'cue_slot', 'rule': 'newest_donor', 'kind': 1, 'track': 'd2'}, merged['decided'])

    def test_newest_donor_decides_a_label_between_donors(self):
        built, merged = self.staged_pair(cue('d1', label='Old'), cue('d2', label='New'), donor_rule='newest')
        self.assertEqual([(c['InMsec'], c['Comment']) for c in merged['cues']], [(32000, 'New')])
        self.assertIn({'type': 'cue_label', 'rule': 'newest_donor', 'kind': 1, 'track': 'd2'}, merged['decided'])

    def test_the_keepers_own_cue_and_unknown_creation_times_stay_held(self):
        built = catalog(keeper_cues=[cue('k', start=5000)], first_cues=[cue('d1', start=10000)], grids=('g', 'g', 'g'))
        merged = built.merge(built.pairs['d1~k'], 'k', donor_rule='newest')
        self.assertEqual(merged['conflicts'][0]['type'], 'cue_slot')
        built = catalog(
            first_cues=[cue('d1', start=10000)],
            second_cues=[cue('d2', start=20000)],
            grids=('g', 'g', 'g'),
            created=('2022-01-01', None, '2024-01-01'),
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
        with self.assertRaisesRegex(ValueError, 'conflicts'):
            decision_map(built, {**decisions, 'd2~k': {'action': 'merge', 'keeper': 'k'}})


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

    def test_the_native_backup_refuses_a_carried_grid(self):
        for kind in ('pair', 'zip'):
            with (
                self.subTest(kind=kind),
                self.assertRaisesRegex(ValueError, r"carry a donor's beat grid on 1 staged keeper track \(Song a\)"),
            ):
                self.prepare(kind, decisions=self.DECISION)
        self.assertEqual(list_exports(self.root / 'exports'), [])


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
        stage(
            self.session, 'd1~k', {'action': 'merge', 'keeper': 'k', 'file_proof': 'forged', 'rating_rule': 'highest'}
        )
        self.assertNotIn('file_proof', self.session['decisions']['d1~k'])
        self.session['decisions'].clear()
        self.session['media_verifications']['d1~k'] = {'same_file_bytes': True, 'sha256': {'x': PROOF}}
        stage(self.session, 'd1~k', {'action': 'merge', 'keeper': 'k', 'rating_rule': 'highest'})
        self.assertEqual(self.session['decisions']['d1~k']['grid'], 'donor')
        self.assertEqual(self.session['decisions']['d1~k']['file_proof'], PROOF)
        self.session['decisions'].clear()
        stage(self.session, 'd1~k', {'action': 'merge', 'keeper': 'k', 'grid': 'keeper', 'rating_rule': 'highest'})
        self.assertNotIn('file_proof', self.session['decisions']['d1~k'])
        self.session['media_verifications']['d1~k'] = {'same_file_bytes': False, 'sha256': {'x': PROOF, 'y': 'e' * 64}}
        self.session['decisions'].clear()
        stage(self.session, 'd1~k', {'action': 'merge', 'keeper': 'k', 'rating_rule': 'highest'})
        self.assertNotIn('file_proof', self.session['decisions']['d1~k'])

    def test_a_byte_comparison_updates_the_grid_the_inspector_names(self):
        catalog = self.session['catalog']
        self.assertEqual(catalog.descriptions['d1~k']['grid_choice']['k'], {'track': 'k', 'reason': 'no_proof'})
        self.session['media_verifications']['d1~k'] = {'same_file_bytes': True, 'sha256': {'x': PROOF}}
        application.refresh_file_proofs(self.session, ['d1~k'])
        self.assertEqual(catalog.file_proofs, {'d1~k': PROOF})
        self.assertEqual(catalog.descriptions['d1~k']['grid_choice']['k'], {'track': 'd1', 'reason': 'identical_files'})
        # A new media scan clears the comparisons, and with them the proof.
        self.session['media_verifications'] = {}
        application.refresh_file_proofs(self.session, ['d1~k'])
        self.assertEqual(catalog.descriptions['d1~k']['grid_choice']['k'], {'track': 'k', 'reason': 'no_proof'})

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
            import time

            time.sleep(0.02)
        self.assertEqual(status['status'], 'complete', status)
        self.assertFalse(self.session['cloud_first_keeper'])
        self.assertFalse(self.session['catalog'].cloud_first)
        self.assertEqual(self.session['policy'], 'newest')
        self.assertFalse(application.summary(self.session)['cloud_first_keeper'])
        rejected = self.client.post('/api/policy', json={'cloud_first_keeper': 'no'}, headers=self.headers)
        self.assertEqual(rejected.status_code, 400)


if __name__ == '__main__':
    unittest.main()

"""#246: the USB deck-compatibility models stay the same as Recordbox's, offline.

``test_fixtures/usb-deck-compatibility.json`` records each model, the catalog it reads and the source,
and pins the digest of Recordbox's two lists at a recorded commit. The fixture tests work offline.
Linux CI also checks the pinned Recordbox source file. With
``LIBRARY_WORKBENCH_RECORDBOX_CHECKOUT`` set to a Recordbox checkout, the lists are also read from its
source and compared with the pinned digest; see docs/USB-EXPORT-INTEGRITY.md for the update steps.
"""

from contextlib import closing
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import prolink_integrity as integrity
from test_asset_formats import extended_cue_file
from test_prolink_integrity import example
import usb_export_evidence as evidence

FIXTURE = Path(__file__).resolve().parent / 'test_fixtures' / 'usb-deck-compatibility.json'
CHECKOUT = 'LIBRARY_WORKBENCH_RECORDBOX_CHECKOUT'
CATALOGS = ('classic', 'one_library')


def load():
    return json.loads(FIXTURE.read_text(encoding='utf-8'))


def table(fixture):
    """{'classic': [...], 'one_library': [...]} from the fixture's rows."""
    return {catalog: [row['model'] for row in fixture['rows'] if row['catalog'] == catalog] for catalog in CATALOGS}


def digest(lists):
    canonical = {catalog: sorted(lists[catalog]) for catalog in CATALOGS}
    return sha256(json.dumps(canonical, separators=(',', ':'), sort_keys=True).encode('utf-8')).hexdigest()


def rust_lists(text, names=('CLASSIC_MODELS', 'ONE_LIBRARY_MODELS')):
    """The model names of Recordbox's two `const NAME: &[&str] = &[...];` lists; comment lines are skipped."""
    found = {}
    for catalog, name in zip(CATALOGS, names):
        match = re.search(r'const\s+' + name + r'\s*:\s*&\[&str\]\s*=\s*&\[(.*?)\];', text, re.S)
        if match is None:
            raise ValueError('Recordbox no longer declares ' + name)
        found[catalog] = re.findall(r'"([^"\\]+)"', re.sub(r'(?m)^\s*//.*$', '', match[1]))
    return found


class FixtureTests(unittest.TestCase):
    def setUp(self):
        self.fixture = load()

    def test_every_row_names_one_catalog_and_a_source(self):
        models = [row['model'] for row in self.fixture['rows']]
        self.assertEqual(len(models), len(set(models)), 'a model is listed twice')
        for row in self.fixture['rows']:
            with self.subTest(model=row['model']):
                self.assertIn(row['catalog'], CATALOGS)
                self.assertTrue(row['source'].startswith('https://'))
                self.assertLessEqual(set(row), {'model', 'catalog', 'source', 'firmware', 'note'})

    def test_the_rows_are_the_recorded_recordbox_lists(self):
        recorded = self.fixture['recordbox']
        self.assertRegex(recorded['checked_at_commit'], r'^[0-9a-f]{40}$')
        self.assertEqual(
            digest(table(self.fixture)),
            recorded['digest'],
            'The fixture rows no longer match the Recordbox lists recorded by their digest. '
            'Update the rows, the commit and the digest together, as docs/USB-EXPORT-INTEGRITY.md describes.',
        )

    def test_linux_source_comparison_uses_the_recorded_revision(self):
        workflow = FIXTURE.parents[1] / '.github/workflows/check-and-package.yml'
        if not workflow.exists():
            self.skipTest('The source archive excludes workflows')
        source = workflow.read_text(encoding='utf-8')
        recorded = self.fixture['recordbox']
        checkout = next(step for step in source.split('\n      - ') if 'repository: fantuz/recordbox' in step)
        self.assertIn('ref: ' + recorded['checked_at_commit'], checkout)
        self.assertIn('sparse-checkout: ' + recorded['file'], checkout)
        self.assertIn(CHECKOUT + ': ${{ github.workspace }}/.ci-recordbox', source)

    def test_workbench_lists_the_same_models_as_the_fixture(self):
        expected = table(self.fixture)
        self.assertEqual(sorted(evidence.CLASSIC_MODELS), sorted(expected['classic']))
        self.assertEqual(sorted(evidence.ONE_LIBRARY_MODELS), sorted(expected['one_library']))
        self.assertEqual(len(evidence.CLASSIC_MODELS), len(set(evidence.CLASSIC_MODELS)))
        self.assertEqual(len(evidence.ONE_LIBRARY_MODELS), len(set(evidence.ONE_LIBRARY_MODELS)))

    def test_the_report_claims_exactly_the_fixture_models_and_never_playback(self):
        expected = table(self.fixture)
        # None represents an older schema 1 helper without optional OneLibrary fields.
        for kind, classic, one, unreadable, expected_classic, expected_one in (
            ('classic', True, None, False, 'inspected', 'absent'),
            ('classic', False, None, False, 'inspection_failed', 'absent'),
            ('one_library', False, None, False, 'absent', 'present_unchecked'),
            ('one_library', False, True, False, 'absent', 'inspected'),
            ('both', True, None, False, 'inspected', 'present_unchecked'),
            ('both', True, False, False, 'inspected', 'present_unchecked'),
            ('both', True, False, True, 'inspected', 'inspection_failed'),
            ('both', False, True, False, 'inspection_failed', 'inspected'),
            ('both', True, True, False, 'inspected', 'inspected'),
            ('none', False, None, False, 'absent', 'absent'),
        ):
            with self.subTest(kind=kind, classic=classic, one=one, unreadable=unreadable):
                data = example(kind=kind, classic=classic, severity='warning' if classic else 'error')
                if one is not None:
                    data.update(one_library_inspected=one, one_library_tracks=1 if one else 0, one_library_playlists=0)
                if unreadable:
                    data['findings'] = [dict(severity='warning', code='one_library_unreadable', message='Unreadable')]
                decoded = integrity.decode_report(json.dumps(data).encode(), 0 if classic else 1, True)
                report = evidence.deck_compatibility(decoded)
                self.assertEqual(report['classic']['status'], expected_classic)
                self.assertEqual(report['one_library']['status'], expected_one)
                self.assertEqual(sorted(report['classic']['models']), sorted(expected['classic']))
                self.assertEqual(sorted(report['one_library']['models']), sorted(expected['one_library']))
                for catalog in CATALOGS:
                    self.assertNotIn('XDJ-1000MK3', report[catalog]['models'])
                self.assertFalse(report['hardware_playback_verified'])

    def test_empty_catalog_cue_table_does_not_determine_sidecar_evidence(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        catalog = root / 'PIONEER/rekordbox/exportLibrary.db'
        catalog.parent.mkdir(parents=True)
        linked = root / 'PIONEER/USBANLZ/P001/ANLZ0000.EXT'
        linked.parent.mkdir(parents=True)
        linked.write_bytes(extended_cue_file(b''))
        # A synthetic association, not a native database. Only the test knows which track owns this cue.
        with closing(sqlite3.connect(catalog)) as db:
            db.execute('CREATE TABLE content (id INTEGER, analysis_path TEXT)')
            db.execute('CREATE TABLE cue (track_id INTEGER)')
            db.execute('INSERT INTO content VALUES (1, ?)', (linked.relative_to(root).as_posix(),))
            db.commit()
            self.assertEqual(db.execute('SELECT count(*) FROM cue').fetchone(), (0,))
        before = catalog.read_bytes()

        def check(requested):
            data = example(kind='one_library', checked=requested, classic=False, severity='error')
            data.update(one_library_inspected=True, one_library_tracks=1, one_library_playlists=0)
            data['findings'][0]['code'] = 'classic_catalog_missing'
            decoded = integrity.decode_report(json.dumps(data).encode(), 1, requested)
            with patch.object(integrity, 'checked_helper'), patch.object(integrity, '_run', return_value=decoded):
                report = integrity.check_export(root, requested, (), lambda *_: None)
            self.assertEqual(report['deck_compatibility']['one_library']['status'], 'inspected')
            self.assertFalse(report['deck_compatibility']['hardware_playback_verified'])
            self.assertEqual(report['file_evidence']['classic_audio']['status'], 'not_checked')
            cues = report['file_evidence']['cue_sidecars']
            self.assertEqual(cues['scope'], 'unlinked_usb_analysis_files')
            return cues

        self.assertEqual(check(False)['status'], 'not_checked')
        present = check(True)
        self.assertEqual((present['status'], present['files_with_verified_entries']), ('entries_found', 1))
        linked.rename(linked.with_name('ANLZ0001.EXT'))
        self.assertEqual(check(True), present)  # An unrelated file yields exactly the same volume-level evidence.
        linked.with_name('ANLZ0001.EXT').unlink()
        self.assertEqual(check(True)['status'], 'no_sidecars_found')
        self.assertEqual(catalog.read_bytes(), before)

    def test_original_xdj_1000_is_independent_of_the_mk2_source(self):
        rows = {row['model']: row for row in self.fixture['rows']}
        self.assertEqual(rows['XDJ-1000']['catalog'], 'classic')
        self.assertEqual(rows['XDJ-1000']['source'], 'https://www.pioneerdj.com/en/news/2014/xdj-1000/')
        self.assertNotEqual(rows['XDJ-1000']['source'], rows['XDJ-1000MK2']['source'])

    def test_the_original_cdj_3000_stays_on_the_device_library_with_its_firmware_note(self):
        rows = {row['model']: row for row in self.fixture['rows']}
        self.assertEqual(rows['CDJ-3000']['catalog'], 'classic')
        self.assertEqual(rows['CDJ-3000X']['catalog'], 'one_library')
        self.assertIn('3.22', rows['CDJ-3000']['firmware'])
        self.assertIn('withdrawn', rows['CDJ-3000']['firmware'])
        self.assertIn('3.30 prioritizes OneLibrary', rows['CDJ-3000']['firmware'])


class RecordboxSourceTests(unittest.TestCase):
    SAMPLE = """
const CLASSIC_MODELS: &[&str] = &[
    "CDJ-2000",
    // A comment with "quotes" and a link: https://example.test/a
    "XDJ-1000",
];
const ONE_LIBRARY_MODELS: &[&str] = &["CDJ-3000X", "XDJ-AZ"];
"""

    def test_the_rust_lists_are_read_without_their_comments(self):
        self.assertEqual(
            rust_lists(self.SAMPLE), {'classic': ['CDJ-2000', 'XDJ-1000'], 'one_library': ['CDJ-3000X', 'XDJ-AZ']}
        )
        with self.assertRaisesRegex(ValueError, 'ONE_LIBRARY_MODELS'):
            rust_lists(self.SAMPLE.replace('ONE_LIBRARY_MODELS', 'RENAMED'))

    def test_the_digest_ignores_order_but_not_a_moved_or_added_model(self):
        lists = rust_lists(self.SAMPLE)
        reordered = {'classic': lists['classic'][::-1], 'one_library': lists['one_library']}
        self.assertEqual(digest(lists), digest(reordered))
        moved = {'classic': ['CDJ-2000'], 'one_library': ['XDJ-1000', 'CDJ-3000X', 'XDJ-AZ']}
        self.assertNotEqual(digest(lists), digest(moved))
        self.assertNotEqual(digest(lists), digest({**lists, 'classic': [*lists['classic'], 'CDJ-850']}))

    @unittest.skipUnless(os.environ.get(CHECKOUT), 'Set ' + CHECKOUT + ' to a Recordbox checkout to compare live')
    def test_a_recordbox_checkout_still_has_the_pinned_lists(self):
        recorded = load()['recordbox']
        source = Path(os.environ[CHECKOUT]).expanduser() / recorded['file']
        lists = rust_lists(source.read_text(encoding='utf-8'))
        self.assertEqual(
            digest(lists),
            recorded['digest'],
            'Recordbox now lists classic %s and OneLibrary %s (digest %s). Update the fixture rows with sources, '
            'usb_export_evidence.py and the recorded commit and digest.'
            % (sorted(lists['classic']), sorted(lists['one_library']), digest(lists)),
        )


if __name__ == '__main__':
    unittest.main()

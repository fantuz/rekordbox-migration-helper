"""#246: the USB deck-compatibility models stay the same as Recordbox's, offline.

``test_fixtures/usb-deck-compatibility.json`` records each model, the catalog it reads and the source,
and pins the digest of Recordbox's two lists at a recorded commit. The fixture tests work offline.
Linux CI also checks the pinned Recordbox source file. With
``LIBRARY_WORKBENCH_RECORDBOX_CHECKOUT`` set to a Recordbox checkout, the lists are also read from its
source and compared with the pinned digest; see docs/USB-EXPORT-INTEGRITY.md for the update steps.
"""

from hashlib import sha256
import json
import os
from pathlib import Path
import re
import unittest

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
        for kind in ('classic', 'one_library', 'both', 'none'):
            with self.subTest(kind=kind):
                report = evidence.deck_compatibility(example(kind=kind, classic=kind in ('classic', 'both')))
                self.assertEqual(sorted(report['classic']['models']), sorted(expected['classic']))
                self.assertEqual(sorted(report['one_library']['models']), sorted(expected['one_library']))
                self.assertFalse(report['hardware_playback_verified'])
                # Older helpers report detection alone, without evidence of inspection.
                self.assertNotEqual(report['one_library']['status'], 'inspected')

    def test_the_original_cdj_3000_stays_on_the_device_library_with_its_firmware_note(self):
        rows = {row['model']: row for row in self.fixture['rows']}
        self.assertEqual(rows['CDJ-3000']['catalog'], 'classic')
        self.assertEqual(rows['CDJ-3000X']['catalog'], 'one_library')
        self.assertIn('3.22', rows['CDJ-3000']['firmware'])
        self.assertIn('withdrawn', rows['CDJ-3000']['firmware'])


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

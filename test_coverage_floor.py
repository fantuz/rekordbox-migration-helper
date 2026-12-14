"""#252: line and branch coverage are checked against their own floors."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent / 'packaging'))
import coverage_floor  # noqa: E402


def report(lines, statements, branches, total_branches):
    return {
        'totals': {
            'covered_lines': lines,
            'num_statements': statements,
            'covered_branches': branches,
            'num_branches': total_branches,
        }
    }


class CoverageFloorTests(unittest.TestCase):
    def run_with(self, value):
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'coverage.json'
            path.write_text(json.dumps(value), encoding='utf-8')
            with patch.dict('os.environ', {'GITHUB_STEP_SUMMARY': str(Path(folder) / 'summary.md')}):
                code = coverage_floor.main(['coverage_floor.py', str(path)])
                written = (Path(folder) / 'summary.md').read_text(encoding='utf-8')
        return code, written

    def test_both_figures_are_published_and_pass_above_their_floors(self):
        code, written = self.run_with(report(950, 1000, 850, 1000))
        self.assertEqual(code, 0)
        self.assertIn('Line coverage 95.0%', written)
        self.assertIn('branch coverage 85.0%', written)

    def test_either_figure_below_its_floor_fails(self):
        self.assertEqual(self.run_with(report(500, 1000, 900, 1000))[0], 1)
        self.assertEqual(self.run_with(report(990, 1000, 100, 1000))[0], 1)

    def test_the_line_floor_comes_from_pyproject(self):
        self.assertGreaterEqual(coverage_floor.line_floor(), 89)


if __name__ == '__main__':
    unittest.main()

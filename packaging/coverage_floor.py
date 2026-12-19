"""Check the unit suite's line and branch coverage against their floors and publish both (#252).

Usage: python packaging/coverage_floor.py ci-output/coverage.json

The suite runs with branch measurement. ``coverage report --fail-under`` would compare the
combined figure, so the line floor (``fail_under`` in pyproject.toml) and the branch floor
below are checked here separately.
"""

import json
import os
from pathlib import Path
import sys
import tomllib

ROOT = Path(__file__).resolve().parents[1]
# Measured at 82.6% for 1.10.0 on Linux (82.1% at 1.9.0); raise it as tests are added, never lower it.
BRANCH_FLOOR = 82.0


def totals(report):
    """(line percent, branch percent or None) from a ``coverage json`` report."""
    data = report['totals']
    lines = 100.0 * data['covered_lines'] / data['num_statements'] if data['num_statements'] else 100.0
    branches = data.get('num_branches')
    branch = 100.0 * data['covered_branches'] / branches if branches else None
    return lines, branch


def line_floor():
    config = tomllib.loads((ROOT / 'pyproject.toml').read_text(encoding='utf-8'))
    return float(config['tool']['coverage']['report']['fail_under'])


def main(argv):
    lines, branch = totals(json.loads(Path(argv[1]).read_text(encoding='utf-8')))
    floor = line_floor()
    text = f'Line coverage {lines:.1f}% (floor {floor:.0f}%)' + (
        f'; branch coverage {branch:.1f}% (floor {BRANCH_FLOOR:.0f}%)'
        if branch is not None
        else '; branches not measured'
    )
    print(text)
    summary = os.environ.get('GITHUB_STEP_SUMMARY')
    if summary:
        with open(summary, 'a', encoding='utf-8') as stream:
            stream.write('\n**' + text + '**\n')
    failed = lines < floor or (branch is not None and branch < BRANCH_FLOOR)
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))

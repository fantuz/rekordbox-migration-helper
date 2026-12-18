# Contributing

Start with the [engineering agreement](docs/development-practices.md) for
read-only analysis, staged decisions and verified exports. Coding agents also read
`AGENTS.md` in the source checkout.

Use a focused branch and pull request. GitHub runs source/property tests, native packaging, dependency checks and real-browser language checks. A release builds only after its validation gates pass. Plain version tags publish stable/latest releases; alpha/beta/rc versions remain previews.

For local development use Python 3.13 or newer, `requirements.txt` and `requirements-test.txt`; run `python -m unittest discover -v`. Browser checks additionally use `requirements-browser.txt` and `python -m playwright install chromium`, then `python packaging/check_browser_languages.py --browser chromium --output ci-output/languages`. Native packaging requires its target platform or the documented Windows cross-build tooling. The app serves its pages with a strict Content-Security-Policy, so keep every script in a file under `static/`, with no inline `<script>`, `on…=` handler, `javascript:` address or `eval`. The browser checks fail on any policy violation (`packaging/ui_policy.py`); they replace Playwright's `wait_for_function`, which would need `eval`, with an equivalent that the policy allows.

CI runs the unit suite through `python packaging/run_unit_suite.py -v`, which takes the same arguments as `python -m unittest` and gives the same output and exit status. If one test, or the fixtures between two tests, runs for more than two minutes, or the process has not exited two minutes after the last test, for example because a test left a thread running, it prints the stack of every thread and exits with status 1, instead of waiting until the job limit cancels the run without a trace. Use it locally when a test seems to hang: `python packaging/run_unit_suite.py -v test_playback_preview`. Set `LIBRARY_WORKBENCH_TEST_TIMEOUT` to another number of seconds, or to `0` to turn the limit off, for example while stepping through a test in a debugger.

The Linux source check runs `python -m ruff check .` with the rules in `pyproject.toml`: syntax errors, unused or undefined names, and a function defined in a loop that reads the loop variable when it runs later. Run it before pushing; `python -m ruff check --fix .` removes unused imports. Layout is checked only for the files listed in `packaging/formatted-python.txt`, which are kept in `python -m ruff format` layout. List a new module there when you create it. An existing module joins in a commit that only reformats it, recorded in `.git-blame-ignore-revs`; the rest of the code is not reformatted.

The Linux source check measures the line coverage of the unit suite and fails below the floor in `pyproject.toml` (`fail_under`). The floor sits just under the measured value; raise it when coverage rises, and do not lower it to make a change pass. To measure locally, run `python -m coverage run packaging/run_unit_suite.py` and then `python -m coverage report --sort=cover`. The run's summary page lists the least covered modules, and `coverage.json` is in the source-validation artifact.

Use synthetic fixtures. Do not commit personal libraries, database exports, audio, cloud credentials or working data. Describe reproduction steps with a small generated example when possible. Report vulnerabilities through [SECURITY.md](SECURITY.md).

For real-server workflow integrity checks, run `python packaging/check_workflow_integrity.py --output ci-output/workflow-integrity` after installing the browser requirements and Chromium. This test uses disposable synthetic snapshots and real HTTP/SQLite operations: save an edit, reject a competing stale tab, isolate edits by snapshot scope, restart the server, download and verify public exports, and reset the edit across another restart. It verifies captured snapshots remain unchanged. The output includes a JSON report, browser trace and downloaded artifacts; failures also capture screenshots. CI runs this check in its Chromium job. In environments where `/tmp` and the checkout cannot exchange files using atomic rename, create `.data/tmp` and set `TMPDIR` to its absolute path before running browser checks.

That workflow also exercises Formats & STEMS and Native source insights with generated binary layouts: structure checks, checksum distinctions, combined filters/downloads, saved-report reload, native track evidence and mobile controls. Synthetic generators live in `test_asset_formats.py` and `test_source_insights.py`; do not replace them with private exports or model files. Missing external fixtures must not silently count as successful coverage.

Bubble checks retain `bubble-navigation-diagnostics.json` and `bubble-navigation-trace.zip`, with a screenshot on failure. Compare the requested and returned view, loading state, focus, pointer targets and bounded response history before changing a navigation assertion. The checks use generated snapshots; preserve that isolation when reproducing a failure.

Diagnostic artifact names end in `-attempt-N` so a rerun preserves earlier outputs. Successful jobs retained by a partial rerun can still have an earlier attempt number. This naming applies to future runs using the updated workflow; rerunning an older source uses its original workflow. Package-producing all-job reruns retain the existing fixed-name package/proof contracts and can still encounter name collisions. Do not delete or overwrite earlier outputs to resolve them.

Translations belong in the shared [interface catalogue](static/locales.json). Follow the [localization guide](docs/LOCALIZATION.md), preserve placeholders and technical identifiers, and check both live and offline interfaces. Native-speaker corrections are welcome. Full project documentation and legal policies remain English unless a separately reviewed translation is added.

For input-format changes, include a regression that exercises actual parsing/writing and confirms source preservation. Document unsupported cases rather than silently replacing characters or guessing a format. Read [Unicode/input checks](docs/UNICODE-INPUTS.md) and [compatibility](docs/COMPATIBILITY.md).

Contributions are provided under the project's existing MIT license. Third-party terms remain separate.

## Keep the feature inventory current

The README **Feature inventory** is the reusable factual summary of the software. In the same PR as a user-visible addition, removal or behavior change, update its relevant bullets and detailed guide. State input requirements and draft compatibility limits. Do not describe a roadmap item as implemented. Update screenshots when the main workflow changes visibly, using synthetic data and the GitHub browser checks; never publish personal libraries or audio.

# Library Workbench engineering practices

This agreement applies to contributors, maintainers and coding agents. Use it for
planning and review. Record any exception, its reason, the risk and how to verify
the alternative in the PR.

## Project profile

Library Workbench prepares and compares copies of DJ libraries. Keep the path
from captured evidence to a proposed change, an approved edit and a verified
export visible. A DJ must be able to inspect a library without granting
permission to modify it.

- **Protect the source.** Keep the Source analyzer read-only. For transformed
  exports use a [backup ZIP and collection XML](INPUTS-AND-RESTORE.md) from
  the same library state. Preserve the originals and captured snapshots.
  Keep decisions in the workspace, scoped to the right snapshot and revision.
  Reject a stale second tab before it can overwrite newer decisions.
- **Distinguish absence from uncertainty.** A disconnected volume, unreadable
  directory, cloud placeholder or untested mapping cannot establish that
  audio is missing. Keep [local file checks](CLOUD-FILE-HEALTH.md) free of
  cloud requests and audio reads. Require positive evidence before offering
  [cleanup](COLLECTION-CLEANUP.md). Matching names and sizes alone cannot
  establish file identity.
- **Verify exports independently.** Freeze expectations before writing. Keep
  `export_verification.py` independent of writer output. Check surviving
  IDs, repeated playlist entries in order, cue positions and colours, grids,
  untouched database rows and archive members. Block incompatible native
  exports, including staged merges with XML-only cues. Explain which decisions
  can be unstaged and when separate XML export remains available.
- **Keep changes explicit.** For [OneTagger reports](ONETAGGER-RESULTS.md),
  open files through the saved selection. Recheck mapping revision, tags and
  file state before committing selected fields. Import only starts a review.
  The integrated CLI works on copies. Require separate confirmation and
  backups for audio replacement. Preserve the backup map after interruption
  and report files whose replacement status is uncertain.

## Checks for this project

Run from the repository root in a Python 3.13 or newer virtual environment.
Pick the test groups that exercise the change.

```sh
python -m pip install -r requirements.txt -r requirements-test.txt
python -m ruff check .
python packaging/run_unit_suite.py -v test_export_verification test_xml_only_merges
python packaging/run_unit_suite.py -v test_onetagger_results test_onetagger_recovery
python packaging/run_unit_suite.py -v test_document_index
python packaging/check_english.py --output ci-output
```

Follow [the contributor guide](../CONTRIBUTING.md) for selective formatting,
coverage and browser setup. Keep scripts under `static/`, respect the
loopback action token and strict content security policy, and test shared
translations in live and offline views. For workflow changes, install
`requirements-browser.txt` and Playwright Chromium, then run
`python packaging/check_workflow_integrity.py --output ci-output/workflow-integrity`.
Test competing edits, restart, export and reset with synthetic snapshots.

## Evidence and delivery

Compare [33,000 and 100,000 track workloads](PERFORMANCE.md) on equivalent
runners. Separate the cold query, subsequent pages, peak allocations and
graph rebuilds. Test memory exhaustion and clean shutdown with an empty
cache. Avoid decoding a whole snapshot to read one key or rewriting an
entire database to clear cached rows.

Use [Workbench PR checks and security gates](REPOSITORY-SAFEGUARDS.md).
[Independent verification](EXPORT-VERIFICATION.md) establishes structural
agreement. Native ZIP restoration remains experimental. Qualify restoration
in an isolated target library with sync paused and a separate backup,
recording the rekordbox version, OS, media resolution, cues and playback.

For a [release](RELEASING.md), check the dated changelog against `VERSION`
with `python packaging/prepare_release.py --check-notes`. An increasing
version merged to `main` can trigger publication. Confirm the validated
Windows portable and Setup packages, Linux portable and source archives,
both Mac ZIPs and their signature report. Verify both ZIP digests before
promoting the generated cask.

## From a request to a review

1. Check the existing issue, open PRs, local changes and current `main`.
   Name the affected boundary, expected result and recovery plan. Protect
   unfinished edits. Reproduce a defect with the smallest shareable fixture
   and keep a regression that fails on the previous behavior.
2. Use one focused branch and PR per requested change in this repository.
   Keep an integrated request in reviewable commits. Reuse an existing PR
   when asked. Preserve history and never push directly to `main`.
3. Run the focused tests, relevant lint and `git diff --check`. When remote
   work is authorized, commit and push the first coherent tested change
   and open a draft PR. Save the branch, URL and exact head SHA. If blocked,
   retain a local patch or bundle and explain what prevented the push.
4. Keep related issues current within the agreed scope. Record what is fixed,
   outstanding criteria and a follow-up owner or issue. Close only after
   merge and verified acceptance, with authorization. Keep a partial fix open
   or link the explicitly agreed narrower follow-up.

## Safe changes and useful measurements

- Follow [the security policy](../SECURITY.md). Keep unresolved exploit details,
  reproductions, credentials, private inputs and identifying logs out of
  public reports. Use synthetic or approved fixtures, record provenance
   and review license terms before redistribution. Add a boundary regression
   for security fixes and keep sensitive reproductions private.
- Bound individual inputs and total queued or concurrent work. Reserve
  capacity before allocating. Test the limit and one over, a timeout,
  cancellation and failure. Confirm resources return to baseline, including
  workers, file handles, temporary files and reservations.
- Compare a retained release or commit on the same fixture, toolchain and
  hardware. Record workload, duration, warm-up, median and tail or range,
  failures and correctness alongside speed. Use small local probes and
  reproducible CI runs for broad comparisons. Retain sanitized raw results.
- Keep user-facing defaults, examples, errors, recovery and support claims
  aligned with the behavior. For interface changes check keyboard access,
  narrow layouts and unavailable or stale state. Update the [changelog](../CHANGELOG.md) for changes users will notice.

## Review and release gates

- Use GitHub Actions for the broader matrix. Check that each required job
  covers the current head or its current proposed merge with the target.
  After a branch update, recheck the revision, results and review threads.
  Require passing results before merge. Explain missing, skipped or blocked
  checks. Diagnose failures before retrying only affected jobs. Keep the
  original failure and the retest. Batch related changes before expensive
  platform builds, especially on scarce macOS runners.
- For guidance-only edits, check links, examples, entry points and the PR
  template. The [guidance check](../.github/workflows/practice-links.yml)
  checks those files for structure and local references. Reviewers verify
  the substance. An editorial change grants no new product qualification.
- Review the complete diff against the current base. Resolve unexpected
  deletions, dependency changes and conflicts. Preserve both histories
  when supported. After an authorized merge compare the landed tree and
  intended changes against the reviewed revision and any intervening work.
- Merge, version, tag and publish only within the request and after the
  applicable gates pass. Check automatic release triggers first. Use
  least-privilege jobs and immutable action revisions. Tie verified artifacts
  to the tag commit, check published hashes and install or upgrade on the
  claimed targets. Preserve existing published bytes and report gaps.

## Evidence to leave behind

Record the tested SHA, environment, command or fixture, expected result,
actual result and remaining limits. Distinguish review, automated tests,
replay, packaged execution and real operation. A sustained-load claim
needs a duration, workload and failure criteria. Mark unrun checks
**NOT RUN** with a reason. Link the issue, CI result or sanitized record.

### Example acceptance test

Reopen a staged edit after a second tab submitted a stale revision. Compare source
hashes and the exported playlist order, including repeated tracks.

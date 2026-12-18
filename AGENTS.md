# Library Workbench instructions for coding agents

Before editing, read [the engineering agreement](docs/development-practices.md),
[CONTRIBUTING.md](CONTRIBUTING.md) and the specific guide for the code being
changed. Read [SECURITY.md](SECURITY.md) for private reporting. Check for local
instructions in the affected directory.

- Use synthetic copies. Preserve captured snapshots, original media and cloud
  placeholders. Bind edits to the selected library and revision. Check [export
  verification](docs/EXPORT-VERIFICATION.md) independently of the writer.
- Reconfirm destructive operations at the appropriate boundary. Require separate
  approval and backups for audio replacement. Preserve loopback protections,
  offline functionality and translation placeholders.

## Working branch and verification

- Preserve user edits and data. Branch from the current `main` for new work. Reuse
  the requested PR and keep unrelated changes out.
- Once focused checks pass, checkpoint authorized repository work in a draft PR.
  Report branch, PR, head SHA and checks. Keep local-only or review-only work
  within the requested scope.
- Prove the failure case and recovery. Run focused tests and lint locally, follow
  CI for the current revision and distinguish blocked, skipped and verified
  results.
- Update documentation with behavior changes. Merge, publish, tag, bump versions,
  close issues or change repository settings only when authorized by the current
  request.

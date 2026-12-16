---
ledger: [platform.backup_restore]
---
# Backup and restore
Backup and restore of DataObs durable state uses Elasticsearch snapshots. The procedure is an operator procedure run with scripts. v1.0.0 exposes no API endpoint that performs recovery actions ([known limitations](https://github.com/Jagadeeshck/DataObs/blob/main/docs/release/known-limitations.md)).

## Evidence status
--8<-- "docs-site/generated/capability-platform.backup_restore.md"

The supported-platform evidence records a bounded restore-to-clean-environment drill. It does **not** measure or claim an RPO or RTO. `docs/operations/recovery-objectives.yaml` has `rpo: null`, `rto: null` and no observations. A duration measured in a drill is not a recovery objective.

!!! warning "Hosted destructive restore evidence"
    The repository states that a retained hosted destructive backup/restore report is the mandatory result and that, until it exists for an exact commit, backup/restore is implemented and locally validated where tests pass, pending hosted validation. Read the ledger row above for the current state and do not infer more.

## What is and is not backed up
- Included: `dataobs-*` indices (including migration state) and `logs-dataobs.*` append-only streams.
- Excluded: cluster-global state, external provider state, OIDC configuration and secrets, Kubernetes Secrets, transient memory, container filesystems and third-party systems.
- Operators provision a snapshot repository suited to their Elasticsearch deployment. The filesystem repository is for test and CI only. Credentials come from Elasticsearch configuration or environment, never command arguments or repository files.

## Procedure
1. Quiesce or fence writers and record the exact terminal migration.
2. Run `scripts/operations/backup_dataobs.py`. It checks connectivity and the terminal migration, waits for the named snapshot, scans in-scope documents for secrets and writes a manifest (`--manifest`) and a redaction-safe report.
3. Test restores only in an isolated recovery cluster.
4. Run `scripts/operations/restore_dataobs.py`, then run migrations forward if the restoring binary has a newer compatible terminal migration.
5. Verify document counts, tenant fixtures, cross-tenant denial, append-only streams, projections, aliases and application reads before reopening writers.

Restore never downgrades mappings or edits a released migration. A snapshot newer than the running binary's terminal migration must not be opened.

## Restore guards
`restore_dataobs.py` refuses, with exit code 2 and no cluster change: wildcard or comma-joined selections, names that are not registered DataObs resources or are absent from the snapshot, and any restore that would replace an existing index or data stream. Replacing existing targets needs `--allow-overwrite <snapshot-id>` with an id equal to `--snapshot`. Prefer an isolated recovery cluster and fence writers first.

## Reading the report
`redaction_status` is measured: `fail` when anything matched (no snapshot is created for a document match), `unknown` when the scan was skipped, capped or covered nothing, otherwise `pass`. A `pass` with 0 known secret values only means no built-in pattern matched.

## Two overlapping source files
The repository has `docs/operations/backup-and-restore.md` (the beta contract and script behavior) and `docs/operations/backup-restore.md` (the destructive certification harness description). This page follows the first and summarizes the second.

## Runbooks
- Stale backup or restore rehearsal: [`backup-stale.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/backup-stale.md)
- Restore verification failure: [`restore-verification-failure.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/restore-verification-failure.md)
- Full contract: [`backup-and-restore.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/backup-and-restore.md)

## Evidence gaps
- No retained hosted destructive restore run is described in the sources for this page: unverified here, check the ledger.
- No RPO, RTO or backup SLO objective (the `backup-protection` SLO has no objective value).

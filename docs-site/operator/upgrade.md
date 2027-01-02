# Upgrade

!!! warning "Evidence"
    The supported upgrade paths are **v1.0.0 -> v1.0.1** (hosted upgrade certification `team-0-upgrade-certification-v1.yml` run 50140607914 on the v1.0.1 release commit `57252e5d`) **v1.0.1 -> v1.0.2** (run 50743680735 on the v1.0.2 release commit `5cf59e95`) and **v1.0.2 -> v1.0.3** (run 53200439741 on the v1.0.3 release commit `f0eb0524`). Each run installed the released predecessor by its pinned digests and ran `helm upgrade`, with data, auth and tenant isolation checked. The first two runs also rolled back and re-upgraded. v1.0.2 -> v1.0.3 is forward-only: rollback to v1.0.2 is blocked by migrations 0042 and 0043 (see below). No other path is supported and a path that skips a release has no direct certification; upgrade one release at a time. Rollback covers Kubernetes resources only; Elasticsearch migrations are never reversed. To install v1.0.0 from a private registry, apply the pull-secret workaround in Known limitations first. See `docs/release/upgrade-policy.yaml`. <!-- claim: docs/release/upgrade-policy.yaml current_evidence (run 53200439741) -->

## Procedure

From [`docs/operations/dataobs-upgrade-runbook.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/dataobs-upgrade-runbook.md) and [`docs/production/kubernetes-upgrades.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/production/kubernetes-upgrades.md):

1. Run the compatibility gate and the readiness preflight. Stop on every blocker or unknown required fact.
2. Create and validate a recent backup of the external Elasticsearch.
3. Enter maintenance. Render the new image digest pins and run `helm upgrade`.
4. The pre-upgrade migration hook must succeed before workloads change. Migrations are forward-only.
5. Verify the terminal migration, readiness, smoke evidence and known issues.
6. Record exact-SHA evidence and leave maintenance. Retain Job logs and diagnostics before cleanup.

## Forward-only upgrades
Upgrading from v1.0.2 to v1.0.3 adds migrations 0042 and 0043 and is forward-only: rollback is blocked by the migrations (`blocked_by_migration`). After `helm rollback` the v1.0.2 pods report `unknown_orphaned_applied_ids` and `/readyz` returns 503 until the two records are removed from `dataobs-system-migrations-v1`. The certification (run 53200439741) records the rollback and re-upgrade stages as not applicable. Take a snapshot before upgrading. Manual recovery is in [Known limitations](known-limitations.md#forward-only-upgrade-from-v102-rollback-is-blocked-by-migrations).

## Notice: migration Job does not run on `helm upgrade` (v1.0.0 to v1.0.2 charts)
This is an operator notice, not a security advisory. The v1.0.0, v1.0.1 and v1.0.2 charts (and the v0.1.0 pre-release chart) annotate the migration Job with an unquoted `pre-install,pre-upgrade` in a YAML flow mapping, so Helm registers only `pre-install`. The Job does not run on `helm upgrade`. It affects a `helm upgrade` to one of those charts when the chart carries newer Elasticsearch migrations than the installed release. An upgrade to the v1.0.3 chart, a fresh install, and an upgrade with no new migrations are not affected. `terminalMigration` is 0041 at v1.0.0, v1.0.1 and v1.0.2 and 0043 at v1.0.3, so v1.0.3 is the first v1.0.x release that adds migrations. The only released path that could have hit it is v0.1.0 (terminal 0033) to a v1.0.x chart, and this notice does not establish that anyone used it.

- **Symptom:** no migration Job is created, the new API pods fail `/readyz` (503), the rollout ends with "Progress deadline exceeded", and `dataobs-system-migrations-v1` lacks the new migration ids.
- **Check:** compare the ids in `dataobs-system-migrations-v1` with `migrationJob.terminalMigration` of the running chart. They should match.
- **Fix:** upgrade to the v1.0.3 chart (snapshot first; the path is forward-only). If you are stuck on an older chart, run `python -m packages.elastic_store.cli apply` (the command the migration Job runs) in the API image of the target release with the same Elasticsearch settings, then confirm the ids and `/readyz` 200.
## Readiness check

`GET /api/v1/platform/upgrade-readiness?target=<SemVer>` (permission `platform_operations:read`) and `bin/dataobs upgrade check --target <SemVer>` return `ready` only if every check and retained certification evidence is present. Missing state yields `unknown` or `blocked`. The returned plan is advisory and never executes an upgrade (`docs/operations/upgrade-readiness.md`).

## What to expect

- Readiness fails closed on absent platform, migration, backup and restore, known-issue, configuration, rollback or exact-SHA evidence.
- The release evidence records a rolling restart and a `helm rollback` of the same chart version. It does not record an upgrade from an earlier release.

See also [Rollback](rollback.md).

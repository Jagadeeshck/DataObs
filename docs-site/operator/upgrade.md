# Upgrade

!!! warning "Evidence"
    There is no supported predecessor release and no retained successful upgrade certification. Upgrade evidence for v1.0.0 is same-version only (`upgrade_source: null`). No upgrade path is labelled supported and there is no N-1 guarantee. See `docs/release/upgrade-policy.md`.

## Procedure

From [`docs/operations/dataobs-upgrade-runbook.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/dataobs-upgrade-runbook.md) and [`docs/production/kubernetes-upgrades.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/production/kubernetes-upgrades.md):

1. Run the compatibility gate and the readiness preflight. Stop on every blocker or unknown required fact.
2. Create and validate a recent backup of the external Elasticsearch.
3. Enter maintenance. Render the new image digest pins and run `helm upgrade`.
4. The pre-upgrade migration hook must succeed before workloads change. Migrations are forward-only.
5. Verify the terminal migration, readiness, smoke evidence and known issues.
6. Record exact-SHA evidence and leave maintenance. Retain Job logs and diagnostics before cleanup.

## Readiness check

`GET /api/v1/platform/upgrade-readiness?target=<SemVer>` (permission `platform_operations:read`) and `bin/dataobs upgrade check --target <SemVer>` return `ready` only if every check and retained certification evidence is present. Missing state yields `unknown` or `blocked`. The returned plan is advisory and never executes an upgrade (`docs/operations/upgrade-readiness.md`).

## What to expect

- Readiness fails closed on absent platform, migration, backup and restore, known-issue, configuration, rollback or exact-SHA evidence.
- The release evidence records a rolling restart and a `helm rollback` of the same chart version. It does not record an upgrade from an earlier release.

See also [Rollback](rollback.md).

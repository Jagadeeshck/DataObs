# Upgrade

!!! warning "Evidence"
    The only supported upgrade path is **v1.0.0 -> v1.0.1**, certified in place by the hosted upgrade certification `team-0-upgrade-certification-v1.yml` run 50140607914 on the v1.0.1 release commit `57252e5d`: install of the released v1.0.0 by its pinned digests, `helm upgrade` to v1.0.1, rollback to v1.0.0 and re-upgrade, with data, auth and tenant isolation checked. No other path is supported and there is no N-1 guarantee beyond it. Rollback covers Kubernetes resources only; Elasticsearch migrations are never reversed. To install v1.0.0 from a private registry, apply the pull-secret workaround in Known limitations first. See `docs/release/upgrade-policy.yaml`. <!-- claim: docs/release/upgrade-policy.yaml current_evidence (run 50140607914) -->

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

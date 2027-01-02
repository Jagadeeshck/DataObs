# Rollback

!!! danger "Helm rollback does not roll back Elasticsearch"
    `helm rollback` restores Kubernetes manifests and image configuration. It does not roll back Elasticsearch schema or data. Existing migrations are forward-only and immutable. Before rolling back, confirm the older application is compatible with the migrated schema.

## Policy

From `docs/release/rollback-policy.md`: rollback states are `supported`, `application_only`, `blocked_by_migration`, `blocked_by_configuration`, `not_applicable` and `unvalidated`. Image rollback never proves system rollback. A rollback barrier is reported before upgrade. Destructive reverse migrations are never automatic.

For v1.0.0 the first-release classification is `rollback_not_applicable_first_release`. Unknown historical migration metadata remains `unvalidated`.

## What evidence exists

The supported-platform evidence records a `helm rollback` to the pre-upgrade revision of the same chart version. It covers Kubernetes resources only. It is not a rollback from a newer release to v1.0.0.

## Forward-only upgrades
When an upgrade adds migrations the path is `blocked_by_migration`. Upgrading from v1.0.2 to v1.0.3 is one (upgrade certification run 53200439741): v1.0.2 does not become ready after `helm rollback` because 0042 and 0043 are stored but unknown to it. See [Known limitations](known-limitations.md#forward-only-upgrade-from-v102-rollback-is-blocked-by-migrations) for the snapshot-first manual recovery.

## If a migration fails

Retain the migration Job logs. Do not edit a released migration. See [`docs/operations/elasticsearch-migrations.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/elasticsearch-migrations.md). See [Troubleshooting](troubleshooting.md) for the migration-failure runbook.

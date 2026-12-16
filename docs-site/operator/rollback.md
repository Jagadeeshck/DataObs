# Rollback

!!! danger "Helm rollback does not roll back Elasticsearch"
    `helm rollback` restores Kubernetes manifests and image configuration. It does not roll back Elasticsearch schema or data. Existing migrations are forward-only and immutable. Before rolling back, confirm the older application is compatible with the migrated schema.

## Policy

From `docs/release/rollback-policy.md`: rollback states are `supported`, `application_only`, `blocked_by_migration`, `blocked_by_configuration`, `not_applicable` and `unvalidated`. Image rollback never proves system rollback. A rollback barrier is reported before upgrade. Destructive reverse migrations are never automatic.

For v1.0.0 the first-release classification is `rollback_not_applicable_first_release`. Unknown historical migration metadata remains `unvalidated`.

## What evidence exists

The supported-platform evidence records a `helm rollback` to the pre-upgrade revision of the same chart version. It covers Kubernetes resources only. It is not a rollback from a newer release to v1.0.0.

## If a migration fails

Retain the migration Job logs. Do not edit a released migration. See [`docs/operations/elasticsearch-migrations.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/elasticsearch-migrations.md). A dedicated migration-failure runbook exists in the repository (`docs/operations/`) and will be summarized in a later page of this guide.

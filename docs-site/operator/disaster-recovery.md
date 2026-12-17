---
ledger: [platform.backup_restore, platform.environment_tenant_multicluster_lifecycle_v1]
---
# Disaster recovery
Disaster recovery for DataObs is a set of operator runbooks. The only evidence level recorded in the supported-platform profile is `bounded_restore_drill`: a restore to a clean environment. There is no measured RPO or RTO and no RPO/RTO claim. Failover and high-availability behavior are not validated.

## Evidence status
--8<-- "docs-site/generated/capability-platform.backup_restore.md"
--8<-- "docs-site/generated/capability-platform.environment_tenant_multicluster_lifecycle_v1.md"

## Disaster recovery runbook
Source: [`disaster-recovery.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/disaster-recovery.md).

- **Detect:** a declared incident, dependency validation, or loss of registered DataObs resources.
- **Prechecks:** confirm the exact release SHA, environment, scoped target, security mode and current migration state.
- **Mitigate:** use a clean target, the correct release and a scoped snapshot. Record every manual timestamp and verify all state.
- **Verify:** `/livez`, `/readyz`, API and worker smoke, tenant isolation, release identity, checkpoints, alerts and report checksums.
- **Never:** wildcard deletion, restoring unrelated indices, exposing credentials, or claiming a stronger rehearsal class than was run.

## Platform failover
Source: [`platform-failover.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/platform-failover.md).

- Build a manual plan and verify recovery target, backup/restore, release and migration, OIDC, Elasticsearch, secrets, ingress/DNS, telemetry and tenant scope. There is no automatic DNS handling in v1.
- Production, destructive, promotion, rollback and failover actions need the privileged approval contract and a change reference. The requester cannot self-approve destruction.
- Execution is declarative and idempotent (`Idempotency-Key`, `If-Match`). The API accepts no shell, kubectl or Terraform target.

## High availability and failure domains
Source: [`ha-failure-domain.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/ha-failure-domain.md). Validate replicas, PodDisruptionBudgets, topology spread and zones against the profile. Inject failures only in disposable targets. Singleton takeover remains unvalidated without lease evidence. The only profile with release evidence is `non-ha`.

## Evidence gaps
- Multi-node, multi-zone, HA, cloud, cross-cluster and cross-region topologies are not covered by release evidence ([known limitations](known-limitations.md)).
- DR procedures contain manual and operator boundaries.

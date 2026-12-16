---
ledger: [platform.environment_tenant_multicluster_lifecycle_v1, platform.tenancy]
---
# Tenant lifecycle
Tenants are onboarded, suspended and offboarded through lifecycle plans. The Platform Operations area of the Console shows fleet and tenant inventories. See [Administration and access](../user-guide/administration-and-access.md).

## Evidence status
--8<-- "docs-site/generated/capability-platform.environment_tenant_multicluster_lifecycle_v1.md"
--8<-- "docs-site/generated/capability-platform.tenancy.md"

## Common rules
Production, destructive, promotion, rollback and failover actions need the privileged approval contract and a change reference. A requester cannot self-approve destruction. Execution is declarative and idempotent (`Idempotency-Key`, `If-Match`). The API accepts no shell, kubectl or Terraform target. The API paths live under `/api/v1/platform/tenants`.

## Onboarding
Request with owner, region, profiles and external initial administrators. Approve, place deterministically, bootstrap DataObs-owned state, validate isolation, backup and telemetry, then activate. Source: [`tenant-onboarding.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/tenant-onboarding.md).

## Suspension
Freeze tenant access and ingestion while preserving authentication, authorization, retention and evidence. Verify denial for the tenant and continued access for others. Resume with optimistic concurrency. Source: [`tenant-suspension.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/tenant-suspension.md).

## Offboarding
Suspend first. Run an inventory in dry-run, assess holds, verify a backup, obtain independent privileged approval, delete tenant-scoped resources, verify scope and retain evidence. The Console offers an **Offboarding preview** that performs only the preview and never begins deletion. Immediate tenant deletion is prohibited. Source: [`tenant-offboarding.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/tenant-offboarding.md).

## Evidence gaps
- Multi-cluster and multi-zone behavior has no release evidence ([known limitations](known-limitations.md)).
- Tenant isolation was exercised in the `ephemeral-ci` profile only.

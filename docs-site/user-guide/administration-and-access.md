---
ledger: [platform.iam, platform.tenancy, platform.environment_tenant_multicluster_lifecycle_v1]
---
# Administration and access

The Administration area shows who you are, which access applies, role bindings, access audit and platform operations for operators.

## Routes

| Route | What it opens |
|---|---|
| `/administration` | Administration. Needs `iam:read`. |
| `/administration/my-access` | My access. Needs `auth:read`. |
| `/administration/access` | Role bindings. Needs `iam:read`. |
| `/administration/access/new` | Create role binding. Needs `iam:write`. |
| `/administration/access/:bindingId` | One role binding. |
| `/administration/audit` | Access audit. Needs `audit:read`. |
| `/administration/system` | System information. |
| `/administration/preferences` | Console preferences. |
| `/administration/platform` | Platform Operations. Needs `platform_operations:read`. |
| `/administration/platform/supportability` | Platform Supportability. |
| `/administration/platform/readiness` | Operational Readiness. |
| `/administration/platform/upgrades` | Upgrades and Compatibility. |

## My access

Use **My access** to see the trusted principal and scope. If data is unavailable, keep the request ID for support. Do not paste tokens, cookies, raw claims or identity-provider secrets into tickets.

## Role bindings

Users with `iam:read` can see tenant-bounded bindings. `iam:write` is needed to create or revoke. Creation is review-first and offers canonical roles and the trusted scope only. Revocation needs explicit confirmation and is never retried automatically. Removing the last administrator for a scope is refused by the backend, and the Console has no bypass.

## What bindings do

In v1.0.0 request authorization uses identity-provider claims only. Role bindings are stored but inert. Standing privileged roles are governed by the identity provider. See [Privileged access](../operator/privileged-access.md).

## Platform Operations

Authorized operators open Admin and then Platform Operations to see fleet, lifecycle inventories, configuration drift and capacity validation. Inventory links open Environment, Installation, Cluster and Tenant metadata views. Tenant 360 offers an **Offboarding preview** that only reads the preview and never starts deletion. Lifecycle and health are separate. Unknown stays unknown. A partial-evidence banner names unavailable providers while other sections keep working. There is no fleet-entity global search.

## Effective access

An effective-access API that explains how roles, bindings and grants combine is described as pending in the source.

## Evidence status

The table shows the capability-ledger state and validation for this area. `functional_unvalidated` means the code exists and has not passed the validation the ledger requires. See [Evidence states](../concepts/evidence-states.md). A validation dimension marked `defined_not_run` or `missing` is not a pass.

--8<-- "docs-site/generated/capability-platform.iam.md"

--8<-- "docs-site/generated/capability-platform.tenancy.md"

--8<-- "docs-site/generated/capability-platform.environment_tenant_multicluster_lifecycle_v1.md"

## Evidence gaps

- Role bindings do not change effective authority in v1.0.0, so a binding you create here does not grant access by itself.
- The effective-access explanation API is not implemented according to its source document.
- Audit page contents: not documented in source: unverified.

## Sources

[`docs/operations/administration-console.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/administration-console.md), [`docs/security/effective-access.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/security/effective-access.md), [`docs/product/platform-operations-console.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/product/platform-operations-console.md), [`docs/release/known-limitations.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/release/known-limitations.md), [`ui/dataobs-console/src/app/routes.ts`](https://github.com/Jagadeeshck/DataObs/blob/main/ui/dataobs-console/src/app/routes.ts)

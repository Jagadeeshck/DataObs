# Tenancy and environments

DataObs is multi-tenant. Every query and write is scoped to a tenant and an environment.

- The API reads authorization from the validated token claim `dataobs_access`. Each entry is a tenant id string or an object such as `{"tenant_id": "tenant-a", "environments": ["production"]}` (`docs/security/oidc-configuration.md`).
- `X-DataObs-Tenant` and `X-DataObs-Environment` select among the allowed pairs. They are never credentials (`docs/security/tenant-enforcement.md`).
- Repository queries filter by the resolved context and writes stamp it. Ids and cursors remain bound to tenant and environment.
- Cross-tenant access is denied.

Authorization uses claims from the identity provider. Role bindings stored through `/api/v1/iam/role-bindings` do not change effective authority in v1.0.0 (see [known limitations](https://github.com/Jagadeeshck/DataObs/blob/main/docs/release/known-limitations.md), SEC-PRIV-001 and SEC-PRIV-002). Privileged roles are governed by identity provider group membership, with time-boxed approved elevation on top.

Tenant isolation is exercised in the `ephemeral-ci` profile by an adversarial multi-tenant phase. No isolation claim is made for other profiles. Other detail: [`docs/security/tenant-authorisation.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/security/tenant-authorisation.md).

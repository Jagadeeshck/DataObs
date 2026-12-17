---
ledger: [platform.iam]
---
# Privileged access and break-glass
DataObs authorizes requests from identity-provider claims only. Role bindings are stored but inert for request authorization, and standing privileged roles are governed by the identity provider. v1.0.0 adds time-boxed, independently approved just-in-time elevation and break-glass access on top. Sources: [`break-glass-access.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/security/break-glass-access.md) and [known limitations](https://github.com/Jagadeeshck/DataObs/blob/main/docs/release/known-limitations.md).

## Evidence status
--8<-- "docs-site/generated/capability-platform.iam.md"

The break-glass policy states that hosted proof is pending. The release notes state that hosted evidence for the privileged-access controls is part of the release certification run. Verify against [Capability status](../status/status-by-area.md) before relying on either statement.

## Lifecycle
Break-glass (`kind=break_glass`) and privileged-role elevation (`kind=privileged_role`) share one state machine:

`requested -> approved -> active -> expired | revoked`, plus `rejected`, and for an activated break-glass grant `review_required -> closed`.

API families: `/api/v1/iam/break-glass/requests` and `/api/v1/iam/privileged-access/requests`. `Idempotency-Key` is required on create and `If-Match` on every verb. Tenant and environment come from the validated request context, not the body.

## Rules
- A request is for one tenant and environment, needs an incident or change reference, and lasts at most two hours. Privileged-role elevation lasts at most eight hours (default four).
- Approve, reject, revoke, review and close need the `privileged_access_approver` role. The approver must differ from the requester. `risk=critical` and any `platform_admin` elevation need two distinct approvers. Only the requester activates.
- Approve and activate need an accepted `acr` and an `auth_time` no older than ten minutes. A missing claim is denied with 403 `strong_auth_required`. There is no fallback.
- An ended break-glass grant moves to `review_required`. A different reviewer must review within 24 hours, then close. An overdue review blocks new break-glass requests by that requester (409 `review_overdue`).
- Elevation never confers `break_glass:*`, `privileged_operations:approve` or `credentials:approve`.
- Fail closed: if the grant store or audit write is unavailable, request, approve, activate and use return 503. Revoke, reject, review and close always apply. When their audit write fails the response is 503 `audit_unavailable` and `/readyz` reports `security_audit: degraded` until retained events are flushed.

## When the identity provider is down
DataObs has no authentication backdoor. Emergency access during an identity-provider outage goes through the external identity-provider and Kubernetes operator procedures. See [`identity-provider-outage.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/identity-provider-outage.md).

## Last administrator
Last-administrator protection is a backend safety control. The Console shows "This binding cannot be removed because it would remove the last administrator for this scope." There is no browser bypass. Establish another valid administrator through the reviewed IAM process, confirm it is active in the same scope, and submit a new operation. Source: [`last-administrator-recovery.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/last-administrator-recovery.md).

## Runbooks and permissions
- [`break-glass-access.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/break-glass-access.md), [`break-glass-review.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/break-glass-review.md), [`break-glass-revocation.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/break-glass-revocation.md)
- [Role-permission matrix](https://github.com/Jagadeeshck/DataObs/blob/main/docs/security/role-permission-matrix.md). The executable registry is `src/security/roles.py`. Unknown roles and unmapped groups grant nothing.

## Evidence gaps
- Wiring the role-binding resolver into the request path is listed as a later item in the known limitations.
- The effective-access API is described as pending in [`effective-access.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/security/effective-access.md).

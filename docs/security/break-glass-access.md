# Break-glass security policy

A valid OIDC principal requests narrowly allowlisted access for one tenant and environment, a meaningful incident/change reference, and at most two hours (privileged-role elevation: at most eight hours, default four). Distinct authorized approvers approve; approval does not activate. The requester activates with MFA and approved ACR no older than ten minutes. Runtime authorization checks identity, scope, permission, state and wall-clock expiry. Revocation is immediate. Every relied-upon request must append bounded usage evidence. Complete identity-provider outage recovery is external; DataObs has no authentication backdoor. Hosted proof is pending.

## Lifecycle API (v1.0.0)

Break-glass (`kind=break_glass`) and just-in-time role elevation (`kind=privileged_role`) share one state machine:
`requested -> approved -> active -> expired|revoked`, `rejected`, and for an activated break-glass grant
`review_required -> closed`. Routes: `/api/v1/iam/break-glass/requests` and `/api/v1/iam/privileged-access/requests`
(`POST`, `GET`, `GET /{id}`, `/{id}/approve|reject|activate|revoke|review|close`). `Idempotency-Key` is required on
create and `If-Match` on every verb. Tenant and environment come from the validated request context, never the body.

* Approve, reject, revoke, review and close require the `privileged_access_approver` role (not only the permission).
  The approver must differ from the requester by `(issuer, subject)` and must not hold the requested role.
  `risk=critical`, and any `platform_admin` elevation, need two distinct approvers. Only the requester activates.
* `approve` and `activate` require an accepted `acr` (default `urn:dataobs:loa:2`, `aal2`) and `auth_time` no older
  than ten minutes. `amr` (`mfa` or `otp`) is also required only when `DATAOBS_PRIVILEGED_AMR_REQUIRED=true`.
  A missing `acr` or `auth_time` denies with 403 `strong_auth_required`. There is no fallback.
* An ended, previously activated break-glass grant moves to `review_required`. A reviewer other than the requester
  must `review` within 24 h of `ended_at`, then `close`. An overdue review blocks new break-glass requests by the
  requester (409 `review_overdue`) until closed.
* Elevation is applied lazily in `require_auth` only after the base permission check fails, only for an ACTIVE
  unexpired grant that matches issuer, subject, tenant and environment exactly, and never for grant management or
  approval authority. Each elevated request appends a `privileged_access_used` event before the handler runs.
* Fail closed (503): request, approve, activate and use when the grant store or audit write is unavailable. An
  authority-granting transition whose audit write fails is compensated by an immediate revoke. `revoke`, `reject`,
  `review` and `close` always apply; when their audit write fails the response is 503 `audit_unavailable` with
  `details.applied=true`, the event is retained in `security_audit_unpersisted`, `/readyz` reports
  `security_audit: degraded` and the OpenTelemetry gauge `dataobs.security.audit.unpersisted` is above zero until
  the retained events are flushed.
* Emergency access when Elasticsearch is unavailable is only through the external IdP/Kubernetes operator
  procedures above; DataObs has no authentication backdoor.

Authorization uses IdP claims only and role bindings are inert; standing privileged roles are governed by the IdP; v1.0.0 adds just-in-time elevation on top.

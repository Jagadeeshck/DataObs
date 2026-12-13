# DataObs REST API

## Auth
Use `Authorization: Bearer <token>` for protected endpoints.

## Request IDs
Send optional `X-Request-ID`; API echoes it, or generates UUID when missing.

## Error format
```json
{"error":{"code":"validation_error","message":"Validation error","details":{}},"request_id":"..."}
```
Covers 400/401/404/405/422/500.

## Pagination
Supported on `/rules`, `/quality/results`, `/lineage/nodes`, `/lineage/edges` with:
- `limit` (default 100, max 1000)
- `offset` (default 0)

Response includes:
- existing key (`rules/results/nodes/edges`)
- `count`
- `pagination` with `limit`, `offset`, `returned`, `total`, `has_more`.

## Filters
- `/quality/results`: `table,status,dataset,check_type,severity,run_id`
- `/rules`: `dataset,enabled,severity,check_type`
- `/lineage/nodes`: `node_type` (or `type`), `dataset`
- `/lineage/edges`: `source,target,relation` (or `relation_type`)

## curl examples
```bash
curl -H "Authorization: Bearer $TOKEN" -H "X-Request-ID: req-123" "http://localhost:8000/rules?limit=50&offset=0&dataset=orders"
curl -H "Authorization: Bearer $TOKEN" "http://localhost:8000/quality/results?table=orders&status=fail&limit=20"
```

## Privileged access and break-glass (SEC-PRIV-001/002)

`POST|GET /api/v1/iam/privileged-access/requests` (role elevation, max 8 h, default 4 h) and `POST|GET /api/v1/iam/break-glass/requests` (max 2 h), `GET .../{request_id}`, and `POST .../{request_id}/approve|reject|activate|revoke|review|close`. Create requires `Idempotency-Key`; every verb requires `If-Match` (428 `if_match_required`, 409 `etag_mismatch`). The `privileged_access_approver` role may list and read requests in its own tenant and environment (read-only, via `break_glass:approve` on GET only; responses never carry token or claim values). Tenant and environment come from the request context only; another tenant's grant returns 404 `grant_not_found`. Error codes: 409 `grant_transition_denied` (`details.reason`: `self_approval`, `duplicate_approver`, `approver_holds_role`, `expired`, `invalid_state`, `terminal`, `not_requester`, `not_started`), 403 `strong_auth_required` (`details.reason`: `missing_auth_time`, `stale`, `acr_not_accepted`, `mfa_absent`), 403 `approver_role_required`, 409 `idempotency_conflict`, `grant_limit_reached`, `review_overdue`, 503 `privileged_access_store_unavailable`, and 503 `audit_unavailable` with `details.applied`. See `docs/security/break-glass-access.md`.

# Errors
Errors use one JSON body. `details` is an object and is empty when there is nothing more to say.

```json
{"error": {"code": "validation_error", "message": "Validation error", "details": {"errors": []}}, "request_id": "<request-id>"}
```

`request_id` is the `X-Request-ID` you sent, or a generated id. Quote it when you ask an operator to look at the logs.

## Status codes and generic codes
| Status | `code` | Cause |
|---|---|---|
| 400 | `bad_request` or a specific code | Invalid JSON body, or a request the route rejects. |
| 401 | `unauthorized` or a reason code | Authentication failed. |
| 404 | `not_found` | No such route, or no such resource in your tenant and environment. |
| 405 | `method_not_allowed` | Wrong HTTP method for the route. |
| 409 | `version_conflict` or a specific code | State conflict. |
| 422 | `validation_error` | The request failed schema validation. `details.errors` lists each problem. |
| 500 | `internal_server_error` | Unhandled error. The body carries no internals. |

Other statuses keep a reason code from the route or the security layer, or `http_error`. Some routes need `If-Match` or `Idempotency-Key`; the [API reference](reference.md) shows which. A stale `If-Match` returns HTTP 412 on monitor and pathway SLO routes.

## Reason codes
Security failures use a specific `code`:

- Authentication (HTTP 401): `token_missing`, `token_malformed`, `token_expired`, `signature_invalid`, `issuer_mismatch`, `audience_mismatch`, `required_scope_missing`.
- Tenancy: the codes in [Tenancy and scoping](tenancy-and-scoping.md).
- `permission_denied` when the token lacks the permission the route needs, and `permission_policy_missing` (403) when a route has no access policy.
- Privileged access: the codes are listed in [Privileged access and break-glass](../operator/privileged-access.md).

## Validation errors in the OpenAPI document
The reference declares `HTTPValidationError` (a `detail` array) for 422. The running API wraps validation failures in the error body above, so rely on the body in this page. Treat `details.errors` as diagnostic text, not a stable contract.

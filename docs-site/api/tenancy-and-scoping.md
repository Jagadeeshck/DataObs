# Tenancy and scoping
Every protected call runs in one tenant and one environment. The token lists which pairs the caller may use (claim `dataobs_access`). Two headers choose among them. They are selectors, never credentials. For the model behind this see [Tenancy and environments](../concepts/tenancy-environments.md).

| Input | Where | Meaning |
|---|---|---|
| `X-DataObs-Tenant` | header | Tenant to act in. |
| `X-DataObs-Environment` | header | Environment to act in. |
| `environment` | query parameter | Used when the header is absent. Many `/api/v1` list endpoints declare it. |

## Resolution
- With no tenant header, the call proceeds only if the token authorises exactly one tenant. Otherwise the API returns 400 `tenant_selection_required`.
- A tenant the token does not list returns 403 `tenant_access_denied`. A value that is not a plain identifier (letters, digits, `.`, `_`, `-`, up to 128 characters) returns 403 `tenant_selector_invalid`.
- With no environment selector, the call proceeds only if the tenant has exactly one authorised environment. Otherwise the API returns 400 `environment_selection_required`.
- An environment the token does not list returns 403 `environment_access_denied`.

Reads filter by the resolved pair and writes stamp it. Identifiers and cursors are bound to the tenant and environment, and cross-tenant access is denied. Isolation is exercised by an adversarial multi-tenant phase in the `ephemeral-ci` profile only. See [what supported means](../operator/supported-platform.md).

Role bindings stored through `/api/v1/iam/role-bindings` do not change effective authority in v1.0.0. See [known limitations](../operator/known-limitations.md).

```bash
curl -H "Authorization: Bearer $TOKEN" \
  -H "X-DataObs-Tenant: <tenant-id>" -H "X-DataObs-Environment: <environment>" \
  "https://<api-host>/api/v1/jobs"
```

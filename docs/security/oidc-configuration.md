# OIDC configuration

Production requires `DATAOBS_AUTH_PROVIDER=oidc`, an HTTPS `DATAOBS_OIDC_ISSUER`, `DATAOBS_OIDC_AUDIENCE`, public Console `DATAOBS_OIDC_CLIENT_ID`, an explicit asymmetric `DATAOBS_OIDC_ALLOWED_ALGORITHMS`, and at least one `DATAOBS_OIDC_GROUP_ROLE_MAPPINGS` or `DATAOBS_OIDC_PLATFORM_ADMIN_GROUPS` mapping. Structured environment values use JSON; YAML uses native arrays/maps.

Configure client credentials for collectors at the external provider and map their group only to `collector`. Use short access-token lifetimes, provider-managed secret rotation, and overlap signing keys during JWKS rotation. Shared `API_TOKEN` authentication is rejected in production.

Development bypass is permitted only with `DATAOBS_ENV=development`, `DATAOBS_AUTH_PROVIDER=local`, and `DATAOBS_ALLOW_UNAUTHENTICATED_DEV=true`. Never use it in a shared environment.

## Required scope and tenant access claim
Your identity provider must issue both of the following in the access token. Without them every request is refused.
* **Scope `dataobs`.** `auth.oidc.required_scopes` defaults to `[dataobs]` (`config/dataobs.yaml`,
  `DATAOBS_OIDC_REQUIRED_SCOPES`). The API rejects a token whose space-separated `scope` claim lacks it with HTTP 401 and
  reason code `required_scope_missing`. The Console requests `openid` plus the required scopes (`GET /api/v1/auth/config`),
  so the provider must also define the scope for the Console client, or the sign-in fails with `invalid_scope`.
  Define a scope named `dataobs`, assign it to the Console client as a default scope, and include it in the token `scope` claim.
* **Claim `dataobs_access`** (name set by `DATAOBS_OIDC_TENANTS_CLAIM`). It must be present as a JSON array. Each entry is a
  tenant id string or an object such as `{"tenant_id": "tenant-a", "environments": ["production"]}`. Platform certification
  requires the claim to be present for every test user, and some providers omit a claim whose value is empty. An account that must have no
  tenant data access still needs a non-empty value that names no real tenant, for example
  `{"tenant_id": "platform-no-tenant", "environments": []}`.

The provider configuration is the operator's responsibility. The test realm in `tests/platform/keycloak-realm.json.tmpl` is a
reference for the claim shapes only and does not imply that any identity provider is supported.
Authentication failures are logged at WARNING with the reason code only (for example `required_scope_missing`). Tokens and
claims are never logged.

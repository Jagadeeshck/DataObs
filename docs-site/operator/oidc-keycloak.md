# OIDC and Keycloak

Production requires OIDC authentication. Shared `API_TOKEN` authentication is rejected in production.

## Required settings

From [`docs/security/oidc-configuration.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/security/oidc-configuration.md):

- `DATAOBS_AUTH_PROVIDER=oidc`
- an HTTPS `DATAOBS_OIDC_ISSUER`
- `DATAOBS_OIDC_AUDIENCE`
- the public Console client id `DATAOBS_OIDC_CLIENT_ID`
- an explicit asymmetric `DATAOBS_OIDC_ALLOWED_ALGORITHMS`
- at least one `DATAOBS_OIDC_GROUP_ROLE_MAPPINGS` or `DATAOBS_OIDC_PLATFORM_ADMIN_GROUPS` mapping

Structured environment values use JSON. YAML uses native arrays and maps. The Console is a public PKCE client with no client secret. Collector client-credentials secrets belong in Kubernetes Secrets. Set an explicit CORS origin allowlist and register the Console redirect and post-logout URIs at the provider. The API needs outbound HTTPS and DNS to issuer discovery and JWKS endpoints.

## Scope `dataobs` and claim `dataobs_access`

The identity provider must issue both, or every request is refused.

| Item | Detail |
|---|---|
| Scope `dataobs` | Set to `[dataobs]` by the shipped `config/dataobs.yaml` for `auth.oidc.required_scopes` (`DATAOBS_OIDC_REQUIRED_SCOPES`). The code default in `src/config/settings.py` is empty, so without that config no scope check applies. A token without it gets HTTP 401 with reason `required_scope_missing`. Define the scope at the provider and assign it to the Console client as a default scope, or sign-in fails with `invalid_scope`. |
| Claim `dataobs_access` | Name set by `DATAOBS_OIDC_TENANTS_CLAIM`. A JSON array whose entries are a tenant id string or an object like `{"tenant_id": "tenant-a", "environments": ["production"]}`. |

An account that must have no tenant access still needs a non-empty value that names no real tenant, because some providers omit empty claims. Example: `{"tenant_id": "platform-no-tenant", "environments": []}`.

The access token must also carry `sub`, `exp`, `iat`, `iss` and `aud`. A token without `sub` gets 401 `mandatory_claim_missing`. Strong authentication for privileged actions needs the `acr` and `auth_time` claims from the provider.

## Keycloak

The release evidence used Keycloak 26.0.7 with a test realm (`tests/platform/keycloak-realm.json.tmpl`), exercised with Authorization Code and PKCE S256. That realm is a reference for claim shapes only. No identity-provider compatibility claim is made, including for Keycloak outside that test realm. The Keycloak admin steps (creating the client scope and a claim mapper in the Keycloak UI) are not documented in the source files: unverified here, refer to the Keycloak documentation.

## Operations

- Authentication failures log the reason code only. Tokens and claims are never logged.
- Use short access-token lifetimes and provider-managed secret rotation. Overlap signing keys during JWKS rotation.
- The development bypass (`DATAOBS_ALLOW_UNAUTHENTICATED_DEV=true`) works only with `DATAOBS_ENV=development` and `DATAOBS_AUTH_PROVIDER=local`. Never use it in a shared environment.

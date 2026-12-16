# Authentication
Protected endpoints need an OIDC access token sent as `Authorization: Bearer $TOKEN`. The OpenAPI document declares one security scheme, `HTTPBearer`.

```bash
curl -H "Authorization: Bearer $TOKEN" -H "X-DataObs-Tenant: <tenant-id>" "https://<api-host>/api/v1/streams?environment=<environment>"
```

## What the API validates
The API validates the token signature against the configured issuer keys and checks issuer, audience, lifetime and token type. It also checks that the token carries the required scope. The shipped configuration sets the scope to `dataobs`. Tenant and environment authority comes from the `dataobs_access` claim. Names, defaults and provider setup are in [OIDC and Keycloak](../operator/oidc-keycloak.md).

## Discovering the sign-in settings
`GET /api/v1/auth/config` needs no token. It returns the provider, issuer, client id, authorization endpoint and scopes the Console uses. `GET /api/v1/auth/me` needs a token and returns the caller's tenant and environment access.

## Non-interactive callers
Collectors and other services use OIDC client credentials. A service token must carry a token identifier, and the provider must emit the configured group and tenant access. See [service identities](https://github.com/Jagadeeshck/DataObs/blob/main/docs/security/service-identities.md) and [service principals](https://github.com/Jagadeeshck/DataObs/blob/main/docs/security/service-principals.md).

## Failures
A missing, malformed, expired or otherwise invalid token returns HTTP 401 with a `WWW-Authenticate: Bearer` header and a reason code such as `token_missing`, `token_expired`, `signature_invalid` or `required_scope_missing`. The error never contains the token or claim values. See [Errors](errors.md).

## The API documents
In `development` and `test` runtime environments the API serves `/docs`, `/redoc` and `/openapi.json` without a token. In other environments `/docs` and `/redoc` are off and `/openapi.json` requires authentication. The same document is rendered in the [API reference](reference.md).

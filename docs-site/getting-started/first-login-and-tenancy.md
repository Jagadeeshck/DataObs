# First login and tenancy

## Signing in

The Console is an OIDC public client using Authorization Code with PKCE. It has no client secret. The routes `/login` and `/auth/callback` handle sign-in (`ui/dataobs-console/src/app/routes.ts`).

The identity provider must issue:

- scope `dataobs`, and
- the `dataobs_access` claim, a JSON array of tenant entries.

Without them the API answers HTTP 401 and sign-in can fail with `invalid_scope`. Details are in [OIDC and Keycloak](../operator/oidc-keycloak.md).

## Tenant and environment

Every request is scoped to a tenant and an environment. The API reads the allowed pairs from the `dataobs_access` claim. The headers `X-DataObs-Tenant` and `X-DataObs-Environment` are selectors only, never credentials: the API rejects a selection that is malformed, unknown, unauthorized or ambiguous (`docs/security/tenant-enforcement.md`). See [Tenancy and environments](../concepts/tenancy-environments.md).

## Checking your access

The route `/administration/my-access` exists in the Console. What it displays is not described in the source documents reviewed for this page: unverified. See [`docs/security/effective-access.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/security/effective-access.md) for the effective-access model.

## Local development

An unauthenticated development mode exists only for `DATAOBS_ENV=development` with `DATAOBS_AUTH_PROVIDER=local` and `DATAOBS_ALLOW_UNAUTHENTICATED_DEV=true`. Never enable it in a shared environment.

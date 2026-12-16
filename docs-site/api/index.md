# API guide

!!! note "Not yet written"
    The API guide (authentication, tenancy and scoping, errors, pagination and the generated reference) is being added in a later change. The OpenAPI document is [`openapi.json`](https://github.com/Jagadeeshck/DataObs/blob/main/openapi.json) at the repository root (OpenAPI 3.1).

Until then: authenticate with an OIDC bearer token that carries scope `dataobs` and the `dataobs_access` claim ([OIDC and Keycloak](../operator/oidc-keycloak.md)), and select a tenant and environment with the `X-DataObs-Tenant` and `X-DataObs-Environment` headers ([Tenancy](../concepts/tenancy-environments.md)).

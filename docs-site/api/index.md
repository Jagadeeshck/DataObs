# API guide
The DataObs REST API is described by [`openapi.json`](https://github.com/Jagadeeshck/DataObs/blob/main/openapi.json) at the repository root (OpenAPI 3.1.0, API version 1.0.1, 351 paths). Most paths are under `/api/v1`. A smaller set of earlier paths (`/rules`, `/quality/results`, `/lineage/...`, `/api/data-observability/...` and the health probes) sits outside that prefix.

| Page | What it covers |
|---|---|
| [Authentication](authentication.md) | Bearer tokens, scope, and the claims the API reads. |
| [Tenancy and scoping](tenancy-and-scoping.md) | `X-DataObs-Tenant`, `X-DataObs-Environment` and how they are resolved. |
| [Errors](errors.md) | The error body, status codes and reason codes. |
| [Pagination and filters](pagination.md) | Cursor and offset pagination as they appear in `openapi.json`. |
| [Rules, quality and lineage endpoints](rules-and-lineage-api.md) | The endpoints outside `/api/v1`. |
| [API reference](reference.md) | Every path, rendered from `openapi.json`. |
| [API capability status](status.md) | How API paths relate to the capability ledger. |

Send `X-Request-ID` to correlate a call. The API echoes it in the response header and in the error body, and generates one when you send none. Examples in this guide use `$TOKEN` and `<tenant-id>` placeholders. Never paste a real token into a ticket, a log or a shared document.

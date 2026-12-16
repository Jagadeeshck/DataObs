---
ledger: [platform.collection, integration.cloud, integration.otel, integration.optional, data.postgres, data.mysql, data.mariadb, integration.presto]
---
# Integrations and onboarding

Integrations are the sources that feed DataObs. Each integration is capability-qualified. No connector is called supported on this page. The tables below are the evidence.

## Routes

| Route | What it opens |
|---|---|
| `/integrations` | Integrations list. Needs `integrations:read`. |
| `/integrations/:integrationId` | One integration. |
| `/onboarding` | Get started. |

## Onboarding

Beta onboarding saves only the step and the selected goal IDs in the browser under `dataobs.console.onboarding.v1`. Recommendations are deterministic unions of categories for the selected goals. Clearing site data removes progress. Setup details and support information must come from provider metadata, not from the Console. When a future configuration contract exists, the browser submits only credential reference identifiers, never secrets, tokens or passwords.

## Registering sources and scanners

Register sources without clear-text credentials, using `credential_ref`. Endpoint metadata must not contain passwords, tokens, API keys or private keys. Scanners register, send heartbeats, claim and acknowledge tasks and submit results through the API under `/api/v1/scanners`. The `scanner-worker` image is opt-in and not part of the supported platform ([known limitations](../operator/known-limitations.md)).

## Collection paths

The collection capability matrix describes target collection paths, not certification. The provider-neutral Integration SDK is the layer used for cloud, warehouse and database providers. Elastic integrations and OpenTelemetry cover host, Kubernetes and container sources. `docs/release/provider-compatibility.yaml` lists no providers and defaults every provider to `unvalidated`.

## Supported images versus connectors

The `ephemeral-ci` platform profile names five supported images. It makes no statement about any cloud, warehouse, database or messaging connector.

## Other collectors with their own runbooks

Cloud and database collectors each have a runbook and an access document in `docs/operations/` and `docs/security/`, for example AWS, Azure, BigQuery, Databricks, Snowflake, Trino, Presto, MySQL, MariaDB, Oracle, SQL Server, PostgreSQL, RabbitMQ and Google Pub/Sub. Treat each as the setup source for that provider and its ledger row as the evidence.

## Evidence status

The table shows the capability-ledger state and validation for this area. `functional_unvalidated` means the code exists and has not passed the validation the ledger requires. See [Evidence states](../concepts/evidence-states.md). A validation dimension marked `defined_not_run` or `missing` is not a pass.

--8<-- "docs-site/generated/capability-platform.collection.md"

--8<-- "docs-site/generated/capability-integration.cloud.md"

--8<-- "docs-site/generated/capability-integration.otel.md"

--8<-- "docs-site/generated/capability-integration.optional.md"

--8<-- "docs-site/generated/capability-data.postgres.md"

--8<-- "docs-site/generated/capability-data.mysql.md"

--8<-- "docs-site/generated/capability-data.mariadb.md"

--8<-- "docs-site/generated/capability-integration.presto.md"

## Evidence gaps

- No connector has a retained exact-commit evidence set in the sources used for this page. Per-provider rows appear in the ledger. Where a provider has no row, its state is unknown.
- A listed provider in the collection matrix does not mean it is implemented or supported.
- Integration detail page layout: not documented in source: unverified.

## Sources

[`docs/operations/integration-onboarding.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/integration-onboarding.md), [`docs/operations/source-and-scanner-registration.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/source-and-scanner-registration.md), [`docs/product/collection-capability-matrix.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/product/collection-capability-matrix.md), [`docs/release/provider-compatibility.yaml`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/release/provider-compatibility.yaml), [`ui/dataobs-console/src/app/routes.ts`](https://github.com/Jagadeeshck/DataObs/blob/main/ui/dataobs-console/src/app/routes.ts)

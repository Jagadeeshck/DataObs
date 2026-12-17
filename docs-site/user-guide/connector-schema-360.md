---
ledger: [streams.connector_schema_360, streams.connect_schema]
---
# Connector 360 and Schema 360

These pages show one Kafka Connect connector or one Schema Registry subject. Both are read-only. They need `stream-connectors:read` and `stream-schemas:read` respectively.

## Routes

| Route | What it opens |
|---|---|
| `/streams/connectors/:connectorId` | Connector 360. |
| `/streams/schemas/:subjectId` | Schema 360. |

## Behavior

Both pages refresh manually, cancel obsolete requests, reset when context changes and keep complete, partial, stale, not-configured, unknown and unavailable evidence separate. There is no restart, remediation, monitor creation, raw configuration view, full-schema view or unrestricted download.

## Connector health

Healthy only for RUNNING with measured zero failures. Warning for PAUSED. Critical for FAILED. Degraded when failed tasks are observed. Unknown otherwise. Staleness changes the data status and does not rewrite health.

## Schema compatibility

Compatibility is registry evidence, not a guarantee. A fingerprint-only change stays unknown for breaking classification. Impact relationships show their evidence relationship and confidence and are never inferred from subject names.

## What is stored

Only connector identity, measured state and counts, bounded task summaries, worker IDs, health evidence and configuration fingerprints. Connector configuration objects are rejected at the persistence boundary. Schema storage keeps subject, version, type, fingerprint, compatibility label and bounded summaries. Complete schema definitions and registry credentials are excluded.

## Evidence status

The table shows the capability-ledger state and validation for this area. `functional_unvalidated` means the code exists and has not passed the validation the ledger requires. See [Evidence states](../concepts/evidence-states.md). A validation dimension marked `defined_not_run` or `missing` is not a pass.

--8<-- "docs-site/generated/capability-streams.connector_schema_360.md"

--8<-- "docs-site/generated/capability-streams.connect_schema.md"

## Evidence gaps

- The source says the feature stays unvalidated until exact-commit hosted Elasticsearch, browser, Playwright and axe evidence is independently verified.
- Kafka Connect and Schema Registry collection has its own ledger row above. Read its state before relying on connector or schema data.

## Sources

[`docs/operations/connector-schema-360.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/connector-schema-360.md), [`docs/security/connector-schema-redaction.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/security/connector-schema-redaction.md), [`ui/dataobs-console/src/app/routes.ts`](https://github.com/Jagadeeshck/DataObs/blob/main/ui/dataobs-console/src/app/routes.ts)

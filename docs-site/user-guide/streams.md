---
ledger: [streams.kafka, data_pipeline.stream_pathway_reliability, streaming.anomaly_retention_intelligence_v1]
---
# Streams

The Streams area lists Kafka topics and consumer groups that the Kafka observer has collected, and adds reliability and intelligence views. The area is named Messaging in `routes.ts`. Detail pages are described in [Stream 360](stream-360.md), [Cluster 360](cluster-360.md) and [Connector and Schema 360](connector-schema-360.md).

## Routes

| Route | What it opens |
|---|---|
| `/streams` | Streams inventory. |
| `/streams/reliability` | Stream Reliability. |
| `/streams/intelligence` | Stream Intelligence. |

## Inventory

The inventory supports search, cluster, health, retention risk, measured lag, observation freshness and approved sorting. State is kept in the URL, and changing a filter discards the pagination cursor. Manual refresh is available.

## Reading evidence

- A measured zero is shown as zero. Missing offsets are shown as Unknown, never as zero.
- `not_configured`, `unsupported`, `unknown`, `unavailable` and `stale` are different states.
- Check `/api/v1/streams/providers` before relying on provider-specific sections. Multi-broker sections for other messaging systems depend on read-only integrations being configured and fresh.

## Reliability

Stream and pathway reliability definitions are evaluated by a worker. Evaluation evidence is append-only. If an evaluation fails, the checkpoint is correctly not advanced. Operators: see [Pathway worker](../operator/pathway-worker.md).

## Intelligence

`/streams/intelligence` carries the stream anomaly, retention and failure intelligence capability. Screen layout and controls: not documented in source: unverified.

## Evidence status

The table shows the capability-ledger state and validation for this area. `functional_unvalidated` means the code exists and has not passed the validation the ledger requires. See [Evidence states](../concepts/evidence-states.md). A validation dimension marked `defined_not_run` or `missing` is not a pass.

--8<-- "docs-site/generated/capability-streams.kafka.md"

--8<-- "docs-site/generated/capability-data_pipeline.stream_pathway_reliability.md"

--8<-- "docs-site/generated/capability-streaming.anomaly_retention_intelligence_v1.md"

## Evidence gaps

- Hosted exact-commit Elasticsearch, browser, accessibility and security evidence is not retained for the reliability runtime (ledger blocker).
- Provider coverage beyond Kafka is not claimed. See [Integrations and onboarding](integrations-and-onboarding.md).
- Layout of the Reliability and Intelligence pages: unverified.

## Sources

[`docs/operations/stream-360-console.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/stream-360-console.md), [`docs/operations/stream-pathway-reliability-product.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/stream-pathway-reliability-product.md), [`docs/operations/multi-broker-stream-observability.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/multi-broker-stream-observability.md), [`docs/demo/kafka-data-streams-monitoring.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/demo/kafka-data-streams-monitoring.md), [`ui/dataobs-console/src/app/routes.ts`](https://github.com/Jagadeeshck/DataObs/blob/main/ui/dataobs-console/src/app/routes.ts)

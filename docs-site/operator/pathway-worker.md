---
ledger: [data.pathways, data_pipeline.stream_pathway_reliability]
---
# Pathway worker
The pathway worker projects stream and pathway topology and history from source streams. Its image `pathway-worker` is in the `ephemeral-ci` profile's supported image set.

## Evidence status
--8<-- "docs-site/generated/capability-data.pathways.md"
--8<-- "docs-site/generated/capability-data_pipeline.stream_pathway_reliability.md"

## Operate
Use `dataobs-pathway-worker run`, `process-once`, `replay` or `status` with a tenant, environment and source-stream configuration. Each cycle obtains a durable lease, and a changing fencing token rejects expired owners and stale writers. The watermark advances only after projection persistence succeeds and never to wall-clock time. Source: [`pathway-worker.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/pathway-worker.md).

Readiness is false when Elasticsearch, migration state, durable lease storage or source streams are unavailable. Alert on checkpoint age, consecutive failures, lease contention and unavailable source streams.

## Replay
`dataobs-pathway-worker replay --replay-minutes N` runs a bounded manual replay. The supported bound is one minute through 31 days. Replays are tenant and environment scoped, take the same fenced lease and never read or store Kafka message contents. Source: [`pathway-replay.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/pathway-replay.md).

## Reliability evaluation
The reliability worker acquires a tenant and environment lease per cycle, reads at most 200 due definitions and persists append-only evaluation evidence. `not_advanced` after a failed evaluation is correct. The source notes that retention intent exists without explicit ILM operations, so a later additive migration is needed before production certification. Source: [`stream-pathway-reliability-product.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/stream-pathway-reliability-product.md).

## Evidence gaps
Exact-commit hosted evidence for the reliability runtime is described as outstanding in the source.

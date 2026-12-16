---
ledger: [streams.kafka]
---
# Kafka observer
The Kafka observer collects read-only inventory, consumer group, offset and metric evidence. Its image `kafka-observer` is in the `ephemeral-ci` profile's supported image set. Compatibility with specific Kafka distributions is not claimed here.

## Evidence status
--8<-- "docs-site/generated/capability-streams.kafka.md"

## Configure
Set `tenant_id`, `environment`, `integration_id`, broker endpoints and secret references in the observer YAML. Production uses TLS and credentials referenced through `env:` or `file:`. Resolved values are never printed. Source: [`kafka-observer.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/kafka-observer.md).

Default intervals: inventory 300 s, groups, offsets and metrics 30 s, Connect 60 s, schemas 300 s. Connect and Schema Registry are optional, and their URL and host allowlist must be configured together. Offset collection covers assigned partitions only, is capped per cycle, and keeps unknown commits and watermarks as null, not zero. Durable checkpoints survive restart.

Replica scaling: the source says leases are scoped by tenant, environment and integration. The Helm chart README says horizontal scaling has no release evidence, and workers default to one replica ([Install with Helm](helm-install.md)).

## Least privilege
Grant Cluster `Describe` and `DescribeConfigs`, Topic `Describe` and `DescribeConfigs`, and Group `Describe`. Next-unread timestamp inspection needs Topic `Read`, is reviewed separately and is off by default. The observer never alters topics, groups, configurations or offsets. Source: [`kafka-least-privilege.md`](https://github.com/Jagadeeshck/DataObs/blob/main/docs/operations/kafka-least-privilege.md).

## Known image findings
The v1.0.0 `kafka-observer` and `pathway-worker` images have recorded HIGH-severity base-package findings ([known limitations](known-limitations.md)). Read that section before deploying them.

## Evidence gaps
Real-broker behavior beyond the hosted test evidence in the ledger row is not documented in the sources used here: unverified.

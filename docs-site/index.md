# DataObs documentation

DataObs is an Elasticsearch-native data observability and data streams monitoring platform. It stores and analyzes evidence in Elasticsearch, ingests through OpenTelemetry and OpenLineage, and presents it in the DataObs Console.

This site is being built in stages. It is written for three audiences:

| Audience | Start here | Status in this site |
|---|---|---|
| Everyone | [Getting started](getting-started/overview.md) and [Concepts](concepts/pillars.md) | Available |
| Operators | [Operator guide](operator/prerequisites-and-profile.md) (install, upgrade, security) | Install, upgrade, rollback and security hardening available. Backup, DR, rotation and troubleshooting pages are not yet written. |
| Console users | [User guide](user-guide/index.md) | Not yet written. |
| API users | [API guide](api/index.md) | Not yet written. |

## What this documentation claims

Every status statement comes from the capability ledger and the release files, not from this site's prose. The generated [Capability status](status/status-by-area.md) page shows the ledger state of each capability. Read [Evidence states](concepts/evidence-states.md) before relying on any feature.

Current release: see the table below.

--8<-- "docs-site/includes/versions.md"

The release evidence covers one platform profile, `ephemeral-ci`. See [Supported platform profile](operator/prerequisites-and-profile.md).

# DataObs

Pathway Intelligence backend v1 provides metadata-only, tenant-scoped pathway
processing and canonical Elasticsearch APIs. See
[`docs/architecture/pathway-intelligence.md`](docs/architecture/pathway-intelligence.md),
[`docs/operations/pathway-worker.md`](docs/operations/pathway-worker.md), and
[`docs/operations/pathway-replay.md`](docs/operations/pathway-replay.md) for the
evidence, confidence, health, latency, and late-arrival contracts.

The Console includes tenant-scoped Jobs inventory, Job 360, Run 360, run comparison, bounded dataset and column lineage, and the Data Quality Console at `/quality` with monitor authoring and Monitor 360 investigations. Quality semantics are documented in [`docs/architecture/data-quality-console.md`](docs/architecture/data-quality-console.md) and [`docs/operations/data-quality-console.md`](docs/operations/data-quality-console.md).

## Status

DataObs is an **Elasticsearch-native Data Observability and Data Streams Monitoring product** under active development. **This repository is not a production release yet.** Capability and release-readiness claims are evidence-gated by the [capability ledger](docs/product/capability-ledger.yaml); local tests or the existence of configuration do not constitute hosted certification.

See the factual [current product baseline](docs/product/current-product-baseline.md), generated [feature matrix](docs/product/feature-matrix.md), and generated [evidence index](docs/product/evidence-index.md).

## Product architecture

Elasticsearch and Kibana are the authoritative storage and analysis platform. OpenTelemetry and OpenLineage are ingestion standards. Elastic Agent/Fleet/EDOT, the DataObs Scanner, PostgreSQL scanning, AWS collection, and Kafka observation provide implemented collection foundations; this does not imply universal connector support.

The backend exposes a bounded, tenant-authorized [OpenLineage ingestion contract](docs/architecture/openlineage-ingestion.md) and [canonical job/run projections](docs/architecture/job-run-observability.md). Platform normalizers reflect only the fixtures and evidence covered by this repository; they are not claims of universal Airflow, dbt, Spark, Kafka, or AWS certification.

A React Console exists as the standalone **DataObs Console** and is the opinionated operational UI. Its implemented routes include Command Center, Flow, Assets, Pathways, Streams, Data Products, Data Quality, Jobs, Lineage, Incidents, Integrations, and Onboarding. A route is an implemented surface, not browser or accessibility certification.

The canonical target remains six pillars: **Platform**, **Data Pipeline**, **Data**, **FinOps and Cost**, **Business**, and **AI and Agent**. The latter differentiating pillars remain future scope unless the ledger records evidence otherwise.

## Current implementation

Data Product runtime foundations include tenant-scoped product CRUD, membership proposals and decisions, dependency traversal, impact and revisions, reconciliation services, API routes, and Console list/detail routes. Automated monitoring, baselines, recommendations, quality execution, findings, deduplicated incidents, notification delivery persistence, stream and pathway reliability evaluation, and an OpenTelemetry quality-to-incident integration contract also exist. Their strongest supported state and remaining hosted-evidence blockers are recorded in the ledger.

The immutable Elasticsearch migration registry currently spans `0001_product_foundation` through the dynamically resolved executable terminal `0023_stream_pathway_reliability_runtime`. Released migrations must never be edited; forward corrections require a new additive migration.

## Development and evidence

The [current product baseline](docs/product/current-product-baseline.md) records the integrated implementation and outstanding release blockers.

The CI workflows define Python, migration/OCC, Elasticsearch 9.5.7, Data Product foundation and reconciliation, end-to-end signal-path, PostgreSQL, Kafka/OpenLineage, Console, browser/accessibility, infrastructure, image-security, and documentation gates. Final-head hosted runs and retained artifacts—not test files or local output—are required before promotion to `validated` or release-ready.

The production-representative signal-path contract is:

`quality check → OpenTelemetry → Collector → Elasticsearch → quality result → finding → deduplicated incident → Slack/PagerDuty/ServiceNow → redaction-safe delivery outcome → API retrieval`.

The workflow retains its evidence as `e2e-signal-path` when executed successfully.

## Deployment and releases

Compose, Kubernetes manifests, and a Beta Helm package exist, but none establishes production readiness. The Helm chart packages the API, Console, quality/scanner/monitor/pathway/Kafka workers, migration job, and optional OpenTelemetry collector; Collection Manager remains excluded. Release images must be pinned to a semantic version, Git SHA, or digest; do not rely on `latest`.

POC, demo, and sample assets—including the Grafana Alloy sample application—are examples only and are not supported production runtime components.

## Documentation

- [Kafka observer architecture](docs/architecture/stream-observer.md)
- [Kafka observer operations](docs/operations/kafka-observer.md)
- [Current product baseline](docs/product/current-product-baseline.md)
- [Product documentation index](docs/product/README.md)
- [Architecture overview](docs/architecture/overview.md)
- [Evidence-gated roadmap](docs/product/roadmap-v1.md)
- [Certification harness](certification/README.md)
- [Local POC setup](docs/poc-setup.md)

## Safety boundary

Autonomous remediation is not enabled. Actions require explicit approval and safety controls, and no future-pillar capability is implied by this baseline.

### Stream and Pathway Reliability

`/streams/reliability` exposes the Team 1 reliability runtime surface. Definitions and evaluations preserve zero, missing and stale semantics and use append-only evidence registered by migration `0023_stream_pathway_reliability_runtime`.

### Stream 360 Core Console

The tenant-scoped `/streams`, Topic 360, and Consumer Group 360 investigation views document honest evidence states, accessible grid/table alternatives, safe configuration, URL-backed filtering, and cancellable refresh behavior. See [the operations guide](docs/operations/stream-360-console.md).

### Kafka Cluster 360 Console

`/streams/clusters/:clusterId` has a dedicated read-only operational console with bounded broker, topic, consumer-group and safe connector summaries plus evidence-based health. Missing observations remain unknown, changes/incidents report Not configured without providers, and optional polling pauses while hidden. See [the Cluster 360 operations guide](docs/operations/cluster-360-console.md).

## Parallel team delivery

Delivery governance is defined by [team ownership](docs/development/team-ownership.md), [GitHub development workflow](docs/development/github-delivery-conventions.md), the [ADR process](docs/architecture/adr/README.md), [migration ownership](docs/development/migration-ownership.md), the planned [Beta 1 delivery plan](docs/product/beta-1-delivery-plan.md), and the [certification evidence contract](docs/development/certification-evidence-contract.md). Beta 1 remains blocked until hosted certification evidence supports promotion.

### Connector and Schema 360

The Console includes dedicated, read-only Connector and Schema investigation at `/streams/connectors/:connectorId` and `/streams/schemas/:subjectId`. It exposes bounded operational evidence and fingerprints, never connector configuration or full schema definitions. See `docs/operations/connector-schema-360.md`.

## Beta Kubernetes deployment package

The functional-but-unvalidated Beta chart is under [`helm/dataobs`](helm/dataobs/README.md). It packages runnable components against external Elasticsearch only; review the release manifest and Kubernetes production guides before evaluation.

## License

DataObs is proprietary software owned by KJC InfoTech Limited. It is **not open source**.
The source is publicly visible, but no license to use, copy, modify or distribute it is
granted without prior written permission. See [`LICENSE`](LICENSE). Third-party components
keep their own licenses; see [`NOTICE`](NOTICE) and [`THIRD_PARTY_LICENSES.md`](THIRD_PARTY_LICENSES.md).
Security reports: [`SECURITY.md`](SECURITY.md).

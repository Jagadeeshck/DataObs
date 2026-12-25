# Current product baseline

> Audit date: 2026-08-13. Integrated implementation baseline: `786c18e69c49cc55bcf1349da803324c60cc7299`, including the PR #284 integration repair. This document records implemented capability, not hosted certification or production readiness.

## 1. Product identity

DataObs is a proprietary, Elasticsearch-native Data Observability and Data Streams Monitoring product owned by KJC InfoTech Limited. Elasticsearch and Kibana are authoritative storage and analysis components. OpenTelemetry and OpenLineage are ingestion standards, and the standalone DataObs Console is the operational UI.

The canonical six-pillar model remains the product target. A route, API, workflow or migration in the repository is not by itself proof of production readiness.

## 2. Target Elastic Stack

Certification definitions pin Elasticsearch and Kibana **9.5.7**. Compatibility with other versions is not certified by this baseline.

## 3. Storage migrations

The released forward-only migration registry spans `0001_product_foundation` through the executable terminal migration `0043_lineage_impact_evaluation_mapping_fields`. Previously released migrations remain immutable; corrections require a new additive migration. Registry checksum validation and comparison against the audited branch base are mandatory release gates.

## 4. Streams and pathway observability

The Kafka Stream Observer supports bounded inventory, consumer-group offsets, optional Kafka Connect and Schema Registry collection, durable leases and checkpoints, capability-aware scheduling, canonical top-level projections, and explainable lag and retention intelligence.

The Console includes Streams Inventory, Topic 360, Consumer Group 360, Kafka Cluster 360, Connector 360 and Schema 360. These surfaces preserve measured-zero versus missing evidence, use bounded server-side filtering and pagination, and provide accessible table alternatives.

Pathway Intelligence supports durable event watermarks, overlap replay, fenced workers, canonical node and edge projections, bounded complete and partial pathway assembly, explainable health, latency and bottleneck calculations, comparison, and durable pathway SLO CRUD. Pathway Inventory and Pathway 360 are implemented.

The stream and pathway reliability runtime introduced by migration `0023_stream_pathway_reliability_runtime` evaluates tenant- and environment-scoped objectives with deterministic IDs, durable coordination, append-only evaluations, and explicit states including healthy, warning, breaching, recovering, no-data, stale, error and disabled. Its Console route is `/streams/reliability`.

All Team 1 capabilities remain `functional_unvalidated` until exact-commit Elasticsearch, Kafka, browser, accessibility and independent evidence verification completes.

Merged Team 1 evolution through this checkpoint also includes multi-broker Kafka, Kinesis/SQS and RabbitMQ presentation contracts; schema compatibility and consumer-impact analysis; the production schema-intelligence runtime; capacity and saturation intelligence; and bounded capacity-planning forecasts and advisory recommendations. Recommendations remain explainable operator guidance, not autonomous infrastructure remediation.

## 5. Data quality, jobs and lineage

Data Quality Monitoring includes durable monitor definitions, schedules, leases, checkpoints, observations, baselines, evaluations, findings and run-now requests. The runtime uses fail-closed capability validation and tenant-scoped persistence.

The Console implements `/quality`, `/quality/monitors`, `/quality/monitors/new` and `/quality/monitors/:monitorId`. It includes overview, inventory, evidence, observations, evaluations, baselines, findings, incidents, suppressions, history, runtime status, capability-driven draft authoring, confirmed lifecycle operations, baseline reset, suppression creation and recommendation decisions. Missing evidence is not converted to zero, and autonomous remediation remains excluded.

OpenLineage ingestion validates, bounds and redacts incoming events before append-only persistence and projection into canonical jobs, runs, attempts, tasks and Spark stages. The Console includes Jobs Inventory, Job 360, Run 360, run comparison and bounded dataset and column lineage exploration. Lineage responses disclose confidence, evidence coverage, partial or missing state, cycle handling and truncation rather than inferring unobserved relationships.

These capabilities remain `functional_unvalidated` pending final-head Elasticsearch 9.5.7, PostgreSQL, browser, accessibility and independent-verification evidence.

Team 2's integrated scope additionally includes Data Reliability SLOs, error budgets and burn-rate evaluation, the production SLO runtime, dbt intelligence, CI/CD change gates, and the Asset Trust and Reliability Score with its production-runtime foundation. These implementations retain missing-versus-zero semantics and remain unvalidated rather than production-ready.

## 6. Incidents and safe automation

The Incident Inbox and Incident Workbench are tenant- and environment-scoped. They use repository-side filtering, deterministic PIT and `search_after` pagination, signed filter-bound cursors, strict timeline storage adapters, append-only collaboration events, optimistic concurrency, idempotency keys and authenticated-principal actor attribution.

Incident correlation and alert-dispatch foundations exist, including deduplicated incident creation and redaction-safe Slack, PagerDuty and ServiceNow delivery outcomes. Unrestricted autonomous remediation is not supported. Full incident flood-control and storm-scale acceptance require a separate hosted evidence gate.

Merged Team 3 capability also covers Cases and Workflows integration, bounded safe-remediation requests, post-incident review and analytics, recurrence and similarity intelligence, remediation-effectiveness evidence, incident response objectives/SLOs, and escalation, staleness and breach operations. None of these code paths substitutes for hosted tenant, scale or browser evidence.

## 7. Integrations and collection

The provider-neutral Integration SDK defines typed capability, configuration, execution context, discovery, observation, checkpoint, retry, timeout, cancellation and redaction contracts. Collection Manager composes providers through durable checkpoint, observation and run repositories.

The AWS data-platform provider supports bounded, read-only collection for RDS and Aurora, Glue, Athena, EMR Serverless, S3, Lambda, SageMaker, MWAA, Redshift provisioned and Redshift Serverless, together with allowlisted CloudWatch metrics. Configuration v1 remains compatible with provider v2.

The AWS provider uses migration `0022_aws_data_platform_collector`; it is not the terminal migration. Live AWS certification remains pending, and Collection Manager does not yet have a supported packaged production workload or dedicated Docker image. AWS collection is therefore optional for the packaged Beta runtime.

The explicitly registered Snowflake provider generation 1 adds bounded account, warehouse, catalog, SQL-free query-history, load, metering-consumption, storage and metadata-freshness evidence. It reuses migration 0022 mappings and adds no migration. Its hosted suite has not run, so it remains `functional_unvalidated`; complete coverage, freshness, lineage, cost observability and production readiness are not claimed.

The registered collection surface also includes Databricks, BigQuery, Azure data-platform, Trino, Presto, Kinesis/SQS, RabbitMQ, PostgreSQL, MySQL, MariaDB, SQL Server and Oracle providers. Registration or fixture validation is not a support claim: each remains bounded by its recorded capability state and requires live exact-SHA evidence before promotion. Team 4 owns provider collection/runtime integrations; Team 2 owns Airflow, dbt and Spark, and Team 1 owns Kafka-family runtime contracts.

## 8. Console and product experience

The Console has a typed route registry that is the source of truth for route metadata, navigation, breadcrumbs, document titles, permissions, configuration state, lazy loading and entity links. Command Center, Unified Data Flow, Quick Find, tenant and environment context, time-range selection, global refresh, route error isolation, integrations catalogue and onboarding are implemented.

Implemented primary and detail routes cover Command Center, Flow, Assets, Pathways, Streams, Data Products, Data Quality, Jobs, Lineage, Incidents, Integrations and Onboarding. Final-head production build, Playwright and axe accessibility evidence remain mandatory release gates.

Team 5's merged presentation scope includes the workspace/navigation shell, advanced visualization system, Investigation Workspace, Global Search, operational dashboards, multi-broker views, and platform fleet, supportability/readiness and upgrade/compatibility Consoles. Team 5 ownership of these shared presentation surfaces does not transfer the underlying Quality, Jobs, Incidents or provider runtimes from their domain owners.

## 9. Identity and tenant security

OIDC resource-server validation, bounded JWKS handling, explicit service principals, durable Elasticsearch-backed role bindings, tenant- and environment-scoped authorization, method-aware deny-by-default route policy, IAM optimistic concurrency, security-event persistence, recursive redaction, CORS and browser security controls are implemented.

Team 0's current integrated scope includes security compliance and evidence posture, Kubernetes runtime security, supportability and operational readiness, platform fleet lifecycle, and version-upgrade and compatibility lifecycle controls. The workflow-permission posture is locally validated, while hosted tenant-isolation and independently verified exact-SHA signature evidence remain open.

Local and focused tests do not replace hosted OIDC, tenant-isolation, key-rotation and production deployment proof. Evidence bundles must exclude tokens, authorization headers, webhook secrets, private keys and raw sensitive payloads.

## 10. Deployment and package coverage

The Beta Helm package covers components with supported Dockerfiles and entrypoints: API, Console, Quality Worker, Scanner Worker, Monitor Runtime, Pathway Worker, Kafka Observer, optional OpenTelemetry Collector and the migration Job. Elasticsearch remains external.

Collection Manager, embedded Elasticsearch, Kibana, identity providers, Grafana Alloy, demos and POCs are excluded from the supported package. Images must be pinned by semantic version, Git SHA or digest. Helm lint, rendering, Kind smoke, restart, upgrade and rollback evidence remain required.

## 11. End-to-end certification contracts

Defined contracts cover:

- quality check to OpenTelemetry, Elasticsearch, finding, incident and managed notification outcomes;
- Kafka and pathway collection and projection;
- OpenLineage job, run and lineage investigation;
- data-quality runtime and Console behavior;
- incident workbench OCC, idempotency, append semantics and redaction;
- OIDC, RBAC and tenant isolation;
- Helm deployment, restart, upgrade and rollback;
- snapshot backup and destructive restore;
- image build, SBOM, provenance and vulnerability scanning;
- cross-team Console build, browser and accessibility behavior.

Every promoted capability requires a retained exact-commit artifact and independent verification. Local output, test definitions or dry-run planning are not treated as hosted evidence.

## 12. Current release status and blockers

Beta 1 remains **NO_GO** until all mandatory gates pass for one frozen commit reachable from `main`.

Current blockers are:

- no complete set of successful retained exact-commit capability artifacts for the integrated final SHA;
- no completed integrated browser and accessibility matrix;
- incomplete hosted HA, restart, backup, restore, upgrade and rollback evidence;
- incomplete hosted OIDC and tenant-security evidence;
- incomplete image SBOM, provenance and vulnerability-scan evidence;
- Collection Manager is not a supported packaged workload;
- final release publication has not been approved and must remain disabled until certification passes.

## 13. Explicitly unsupported

FinOps, Business Observability, AI and Agent Observability, unrestricted custom providers, organisation-wide cloud crawling, raw payload inspection, unsupported SQL, destructive autonomous remediation, and POC or demo assets are not supported production capabilities in this baseline.

## 14. Next milestone
DataObs v1.0.0 was released from commit `d3e7ed4935b549e91957e793ca776e059bbc1f60` against Elasticsearch 9.5.7
(GitHub release `v1.0.0`, `release.yml` run 49838825153; release authorization from `beta-1-release-candidate.yml`
run 49835517198). The certified scope and its limits are in `docs/release/known-limitations.md`. The next milestone is
the v1.0.1 patch release that rebuilds the images on updated base packages (see "Known vulnerabilities at release").
Capability states stay governed by `docs/product/capability-ledger.yaml`.
## SQL engine integrations

Trino v1 is `functional_unvalidated` with fixed, privacy-safe metadata and bounded runtime evidence. It is not production-ready or certified. Presto and generic JDBC remain not implemented.

MySQL collector v1 is `functional_unvalidated`: provider generation 1 targets MySQL 8.4 LTS primarily and 9.7 where GA/qualified, uses optional vendor Connector/Python `>=26.7,<26.8`, and requires independently verified exact-commit hosted evidence before readiness promotion.

- MariaDB database collector v1 is `functional_unvalidated` for 11.8/11.4 LTS pending hosted live and TLS-native evidence.
- Microsoft SQL Server database collector v1 is `functional_unvalidated` for Database Engine 2025/17.x and 2022/16.x pending hosted live, exact-SHA, and independently verified evidence; Azure SQL, Synapse, Query Store, and production readiness are not claimed.

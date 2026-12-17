# Product pillars

DataObs is organized around six pillars. The pillars are the product direction. They are not a feature checklist: the first release covers a bounded subset.

| Pillar | Ledger id | Scope of v1.0.0 |
|---|---|---|
| Platform Observability | `platform` | Foundation: API, Console, health, secure packaging |
| Data Pipeline Observability | `data_pipeline` | Kafka streams and pathways, jobs and runs, OpenLineage ingestion, where the ledger shows implementation |
| Data Observability | `data` | Monitors, findings, lineage and data products, where the ledger shows implementation |
| FinOps and Cost Observability | `finops_cost` | Future. Architecture and data contracts only |
| Business Observability | `business` | Future. Context model only |
| AI and Agent Observability | `ai_agent` | Future. Human-controlled, explainable recommendations only |

Sources: `canonical_pillars` in `docs/product/capability-ledger.yaml` and `docs/kiro/PRODUCT-VISION-AND-ROADMAP.md`.

"Future" means the ledger records the capability as `not_started` or a foundation. Do not read a pillar name as a shipped feature. Per-capability state is on the [Capability status](../status/status-by-area.md) page.

## Delivery layers

1. A secure and deployable platform.
2. Streams, pipelines, quality, jobs, lineage and incidents.
3. Product trust and integrated UX.
4. Cost and business intelligence.
5. AI-assisted workflows.

Assisted operations are approval-bound. The product does not enable autonomous remediation.

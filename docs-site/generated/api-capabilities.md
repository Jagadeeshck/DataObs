<!-- Generated from the machine-readable capability ledger. Do not edit manually. -->


Source: `implementation.api_paths` in `docs/product/capability-ledger.yaml`. Entries prefixed `planned:` are not implemented endpoints.

| Capability | State | Release readiness | API paths |
|---|---|---|---|
| `monitoring.products` Data Products, SLOs, Product 360, and RCA | `functional_unvalidated` | `blocked` | `/api/v1/data-products`<br>`/api/v1/data-products/{product_id}`<br>`/api/v1/data-products/{product_id}/members`<br>`/api/v1/data-products/{product_id}/membership-proposals`<br>`/api/v1/data-products/{product_id}/dependencies`<br>`/api/v1/data-products/{product_id}/impact`<br>`/api/v1/data-products/{product_id}/revisions` |
| `data.asset360` Asset Catalog and Asset 360 | `foundation` | `blocked` | `/api/v1/assets` |
| `monitoring.data_quality_console_v1` Data Quality Console v1 | `functional_unvalidated` | `internal_alpha` | `/api/v1/quality/overview`<br>`/api/v1/quality/monitors`<br>`/api/v1/quality/findings` |
| `monitoring.runtime` Monitor runtime, baselines, and recommendations | `functional_unvalidated` | `blocked` | `/api/v1/monitors`<br>`/api/v1/monitor-runtime/health`<br>`/api/v1/monitor-coverage`<br>`/api/v1/monitor-recommendations` |
| `pipeline.openlineage` OpenLineage ingest | `functional_unvalidated` | `internal_alpha` | `/api/data-observability/lineage/events` |
| `pathways.pathway_before_after_compare_v1` Pathway before/after comparison v1 | `functional_unvalidated` | `blocked` | `/api/v1/pathways/{pathway_id}/compare` |
| `pathways.pathway_blast_radius_v1` Pathway blast radius v1 | `functional_unvalidated` | `blocked` | `/api/v1/pathways/{pathway_id}/blast-radius` |
| `pathways.pathway_bottleneck_analysis_v1` Pathway bottleneck analysis v1 | `functional_unvalidated` | `blocked` | `/api/v1/pathways/{pathway_id}/bottlenecks` |
| `pathways.pathway_investigation_evidence_v1` Pathway investigation evidence v1 | `functional_unvalidated` | `blocked` | `/api/v1/pathways/{pathway_id}/investigation-evidence` |
| `pathways.pathway_time_travel_v1` Pathway time travel v1 | `functional_unvalidated` | `blocked` | `/api/v1/pathways/{pathway_id}/snapshot` |
| `streams.capacity_headroom_v1` Capacity headroom v1 | `functional_unvalidated` | `blocked` | planned (not implemented): `/api/v1/streams/{resourceId}/capacity` |
| `streams.connector_schema_360` Connector and Schema 360 Console v1 | `functional_unvalidated` | `internal_alpha` | `/api/v1/stream-connectors`<br>`/api/v1/schema-subjects` |
| `streams.consumer_capacity_v1` Consumer capacity v1 | `functional_unvalidated` | `blocked` | planned (not implemented): `/api/v1/streams/{resourceId}/capacity` |
| `streams.partition_shard_pressure_v1` Partition shard pressure v1 | `functional_unvalidated` | `blocked` | planned (not implemented): `/api/v1/streams/{resourceId}/capacity` |
| `streams.retention_planning_v1` Retention planning v1 | `functional_unvalidated` | `blocked` | planned (not implemented): `/api/v1/streams/{resourceId}/capacity` |
| `streams.saturation_intelligence_v1` Saturation intelligence v1 | `functional_unvalidated` | `blocked` | planned (not implemented): `/api/v1/streams/{resourceId}/capacity` |
| `platform.environment_tenant_multicluster_lifecycle_v1` Environment tenant and multi-cluster lifecycle v1 | `functional_unvalidated` | `blocked` | `/api/v1/platform/environments`<br>`/api/v1/platform/clusters`<br>`/api/v1/platform/installations`<br>`/api/v1/platform/tenants`<br>`/api/v1/platform/fleet` |

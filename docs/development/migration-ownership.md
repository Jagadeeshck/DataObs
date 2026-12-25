# Migration ownership

Team 0 owns the migration registry; feature teams propose requirements. Migrations are additive and released migrations immutable. One migration ID has one owning PR. Parallel teams reserve numbers with Team 0 before implementation and resolve conflicts before merge. Mappings must preserve tenant/environment scope. Rollback guidance and migration tests are mandatory.

## Registry

`scripts/check_team_boundaries.py` accepts a change to `packages/elastic_store/manifest.py` only when all of these hold:

1. `scripts/check_migration_immutability.py` passes against the same base, so released migrations are unchanged.
2. The manifest diff only adds lines; no existing line is removed or modified.
3. Every added migration ID has a row below with owner `Team 0`.
4. Added IDs continue the existing sequence: the next ID is the current terminal + 1, with no gaps.

Register a new migration by adding its row in the same PR that adds it to the manifest. Rows 0001-0039 are the migrations present in the manifest when this registry was introduced.

| Migration ID | Owner |
|---|---|
| `0001_product_foundation` | Team 0 |
| `0002_postgres_observability` | Team 0 |
| `0003_incident_automation` | Team 0 |
| `0004_kafka_data_streams_monitoring` | Team 0 |
| `0005_console_foundation` | Team 0 |
| `0006_pathway_asset_360` | Team 0 |
| `0007_automated_monitoring_data_products_rca` | Team 0 |
| `0008_job_run_observability` | Team 0 |
| `0009_topic_queue_stream_360` | Team 0 |
| `0010_topic_queue_stream_360_completion` | Team 0 |
| `0011_incident_automation_workbench` | Team 0 |
| `0012_incident_mapping_and_occ_fix` | Team 0 |
| `0013_monitor_runtime_completion` | Team 0 |
| `0014_data_product_360_completion` | Team 0 |
| `0015_data_product_360_productization` | Team 0 |
| `0016_data_product_membership_dependency_runtime` | Team 0 |
| `0017_data_product_reconciliation_retry_date` | Team 0 |
| `0018_data_product_decision_reason_alias` | Team 0 |
| `0019_data_product_operation_claim_expires_date` | Team 0 |
| `0020_identity_rbac_tenant_bindings` | Team 0 |
| `0021_lineage_analysis_explorer` | Team 0 |
| `0022_aws_data_platform_collector` | Team 0 |
| `0023_stream_pathway_reliability_runtime` | Team 0 |
| `0024_job_run_reliability_runtime` | Team 0 |
| `0025_stream_pathway_reliability_production_closure` | Team 0 |
| `0026_stream_anomaly_retention_intelligence` | Team 0 |
| `0027_platform_environment_tenant_multicluster_lifecycle` | Team 0 |
| `0028_pathway_investigation_history` | Team 0 |
| `0029_team2_data_intelligence_reconciliation` | Team 0 |
| `0030_team1_multi_broker_messaging_runtime` | Team 0 |
| `0031_team3_post_incident_review_analytics` | Team 0 |
| `0032_team2_data_slo_production_runtime` | Team 0 |
| `0033_team1_stream_schema_intelligence_runtime` | Team 0 |
| `0034_ml_anomaly_detector_jobs` | Team 0 |
| `0035_asset_semantic_search` | Team 0 |
| `0036_openlineage_strict_mapping_fields` | Team 0 |
| `0037_quality_signal_incident_mapping` | Team 0 |
| `0038_notification_delivery_strict_mapping_fields` | Team 0 |
| `0039_kafka_observer_strict_mapping_fields` | Team 0 |
| `0040_security_event_audit_fields` | Team 0 |
| `0041_privileged_access_grants` | Team 0 |
| `0042_kafka_observer_lease_mapping_fields` | Team 0 |
| `0043_lineage_impact_evaluation_mapping_fields` | Team 0 |

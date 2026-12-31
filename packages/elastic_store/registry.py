from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List

from elasticsearch import Elasticsearch

from .idempotent_create import create_index_idempotent
from .manifest import (
    BASE_PROPERTIES,
    DATA_PRODUCT_AUXILIARY_PROPERTIES,
    DATA_PRODUCT_EVENT_PROPERTIES,
    DATA_PRODUCT_PROPERTIES,
    INCIDENT_AUTOMATION_MUTABLE_INDICES,
    INCIDENT_AUTOMATION_PROPERTIES,
    KAFKA_PROPERTIES,
    MIGRATION_STATE_INDEX,
    SECURITY_PROPERTIES,
    migration_plan,
    migrations,
)

_DATA_PRODUCT_DECISION_INDEX = "dataobs-data-product-membership-decisions-v1"

_INDEX_MAPPING_OVERRIDES: Dict[str, Dict[str, Any]] = {
    "dataobs-command-center-summary-v1": {
        "overall_health": {"type": "keyword"},
        "pillars": {"type": "object", "enabled": False},
        "priority_items": {"type": "object", "enabled": False},
        "recent_changes": {"type": "object", "enabled": False},
        "data_status": {"type": "object", "enabled": False},
        "critical_incidents": {"type": "long"},
        "affected_services": {"type": "long"},
    },
    "dataobs-pathway-nodes-v1": {
        "node_id": {"type": "keyword"},
        "node_type": {"type": "keyword"},
        "qualified_name": {"type": "keyword"},
        "type": {"type": "keyword"},
        "health": {"type": "keyword"},
        "first_seen": {"type": "date"},
        "last_seen": {"type": "date"},
        "active": {"type": "boolean"},
        "source_coverage": {"type": "keyword"},
        "evidence_refs": {"type": "keyword"},
        "badges": {"type": "keyword"},
    },
}

_DATA_PRODUCT_0015_INDEX_PROPERTIES: Dict[str, Dict[str, Any]] = {
    "dataobs-data-products-v1": DATA_PRODUCT_PROPERTIES,
    "dataobs-data-product-revisions-v1": DATA_PRODUCT_EVENT_PROPERTIES,
    "dataobs-data-product-operation-state-v1": DATA_PRODUCT_EVENT_PROPERTIES,
    **{
        index: DATA_PRODUCT_AUXILIARY_PROPERTIES
        for index in (
            "dataobs-data-product-membership-v1",
            "dataobs-data-product-membership-proposals-v1",
            "dataobs-data-product-membership-decisions-v1",
            "dataobs-data-product-slos-v1",
            "dataobs-data-product-slo-evaluations-v1",
            "dataobs-data-product-scorecards-v1",
            "dataobs-data-product-coverage-v1",
            "dataobs-data-product-impact-current-v1",
            "dataobs-data-product-dependency-current-v1",
        )
    },
}

PROVIDER_PROPERTIES: Dict[str, Any] = {
    **{
        key: {"type": "keyword"}
        for key in [
            "integration_id",
            "provider_type",
            "provider_version",
            "capability",
            "collection_run_id",
            "status",
            "evidence_status",
            "provider",
            "account",
            "region",
            "service",
            "resource_type",
            "native_resource_id",
            "display_name",
            "canonical_id",
            "owner",
            "resource_id",
            "metric_name",
            "state",
            "unit",
            "aggregation",
            "source_provider",
            "reason",
            "severity",
            "error_code",
        ]
    },
    **{key: {"type": "date"} for key in ["watermark", "started_at", "completed_at", "observed_at", "timestamp"]},
    **{
        key: {"type": "long"}
        for key in [
            "version",
            "resource_count",
            "observation_count",
            "skipped_duplicate_count",
            "retry_count",
            "partial_failure_count",
            "period_seconds",
            "freshness_seconds",
        ]
    },
    "value": {"type": "double"},
    "evidence_confidence": {"type": "double"},
    "scope": {"type": "flattened"},
    "source_evidence": {"type": "flattened"},
    "tags": {"type": "flattened"},
    "dimensions": {"type": "flattened"},
    "requested_capabilities": {"type": "keyword"},
    "completed_capabilities": {"type": "keyword"},
    "error_codes": {"type": "keyword"},
    "cursor": {"type": "keyword"},
    "configuration_fingerprint": {"type": "keyword"},
}


def plan() -> List[Dict[str, Any]]:
    return migration_plan()


def _mapping_properties(contract: Dict[str, Any]) -> Dict[str, Any]:
    """Normalize both released explicit-mapping shapes, preserving strictness."""
    if "dynamic" in contract:
        if contract.get("dynamic") != "strict" or set(contract) != {"dynamic", "properties"}:
            raise RuntimeError("Released mapping wrapper must be strict and contain only properties")
        contract = contract["properties"]
    if not isinstance(contract, dict) or any(not isinstance(value, dict) for value in contract.values()):
        raise RuntimeError("Released mapping properties must be field definitions")
    return contract


def _first_released_mapping_field_owners(index: str) -> Dict[str, Any]:
    """Return the earliest released explicit definition for each index field.

    Some mutable indices are created by an earlier migration and receive their
    writer-complete strict mapping in a later released migration. The shared
    global mapping union must not preempt those later owner definitions with a
    conflicting type during clean installation. Choosing the first released
    explicit definition per field preserves historical ownership while later
    incompatible changes still fail closed in _apply_mapping_update.
    """
    owned: Dict[str, Any] = {}
    for migration in migrations():
        contract = migration.operations.get("mapping_updates", {}).get(index)
        if contract is None:
            continue
        for field, definition in _mapping_properties(contract).items():
            owned.setdefault(field, definition)
    return owned


def _mapping(index: str | None = None) -> Dict[str, Any]:
    """Build the shared strict mapping without changing released migrations.

    Provider observations added two fields whose names already belonged to the
    incident contract with different Elasticsearch types.  The old global
    union let the provider definitions silently win while initially creating
    incident indices; migration 0003 then correctly rejected that incompatible
    mapping.  Select the owning contract for incident indices instead of
    weakening migration validation or rewriting a released migration.
    """
    properties = (
        BASE_PROPERTIES
        | {
            "id": {"type": "keyword"},
            "name": {"type": "keyword"},
            "document": {"type": "flattened"},
            "lease_owner": {"type": "keyword"},
            "lease_expires_at": {"type": "date"},
            "idempotency_key": {"type": "keyword"},
            "fingerprint": {"type": "keyword"},
        }
        | INCIDENT_AUTOMATION_PROPERTIES
        | KAFKA_PROPERTIES
        | MONITORING_PROPERTIES
        | JOB_RUN_PROPERTIES
        | SECURITY_PROPERTIES
        | PROVIDER_PROPERTIES
    )
    if index in _INDEX_MAPPING_OVERRIDES:
        properties |= _INDEX_MAPPING_OVERRIDES[index]
    if index is not None:
        properties |= _first_released_mapping_field_owners(index)
    if index in INCIDENT_AUTOMATION_MUTABLE_INDICES:
        properties |= INCIDENT_AUTOMATION_PROPERTIES
    if index in _DATA_PRODUCT_0015_INDEX_PROPERTIES:
        properties |= _DATA_PRODUCT_0015_INDEX_PROPERTIES[index]
    return {
        "dynamic": "strict",
        "properties": properties,
    }


MONITORING_PROPERTIES: Dict[str, Any] = {
    **{
        key: {"type": "keyword"}
        for key in [
            "path_id",
            "service_id",
            "product_id",
            "monitor_id",
            "monitor_type",
            "monitor_version",
            "baseline_method",
            "baseline_version",
            "sensitivity",
            "seasonality",
            "cold_start_state",
            "missing_data_state",
            "finding_severity",
            "recommendation_state",
            "coverage_state",
            "product_criticality",
            "hypothesis_type",
            "workflow_id",
            "incident_id",
            "investigation_id",
            "hypothesis_id",
        ]
    },
    **{key: {"type": "date"} for key in ["observation_timestamp", "evaluation_timestamp", "baseline_timestamp"]},
    **{
        key: {"type": "double"}
        for key in ["expected_minimum", "expected_maximum", "threshold", "anomaly_score", "confidence"]
    },
    "definition_revision": {"type": "integer"},
    "sample_count": {"type": "long"},
    "reliability_components": {"type": "flattened"},
    "supporting_evidence": {"type": "flattened"},
    "contradicting_evidence": {"type": "flattened"},
    "source_document_references": {"type": "keyword"},
}

JOB_RUN_PROPERTIES: Dict[str, Any] = {
    **{
        key: {"type": "keyword"}
        for key in [
            "source_integration",
            "qualified_name",
            "parent_run_id",
            "stage_id",
            "attempt_id",
            "source_native_id",
            "platform",
            "source_state",
            "state_reason",
            "code_version",
            "deployment_version",
            "config_version",
            "log_reference",
            "infrastructure_entity_reference",
            "failure_category",
            "error_fingerprint",
            "cost_status",
            "cost_estimation_method",
            "data_status",
            "rca_id",
            "streaming_query_id",
            "expected_run_id",
            "evaluation_id",
            "schedule_source",
            "schedule_kind",
            "reliability_state",
            "policy_owner",
            "schema_version",
        ]
    },
    **{
        key: {"type": "date"}
        for key in [
            "scheduled_at",
            "started_at",
            "ended_at",
            "ingested_at",
            "event_timestamp",
            "evaluation_timestamp",
            "permitted_start_at",
            "permitted_start_until",
            "deadline_at",
        ]
    },
    **{
        key: {"type": "long"}
        for key in [
            "queue_delay_ms",
            "schedule_delay_ms",
            "attempt_count",
            "input_records",
            "output_records",
            "input_bytes",
            "output_bytes",
            "critical_path_duration_ms",
            "policy_revision",
            "minimum_sample_size",
        ]
    },
    "input_asset_ids": {"type": "keyword"},
    "output_asset_ids": {"type": "keyword"},
    "resource_metrics": {"type": "flattened"},
    "openlineage_facets": {"type": "flattened"},
    "workflow_references": {"type": "keyword"},
    "incident_references": {"type": "keyword"},
    "reliability_score": {"type": "double"},
    "schedule_confidence": {"type": "double"},
    "evidence_confidence": {"type": "double"},
    "component_values": {"type": "flattened"},
    "component_weights": {"type": "flattened"},
    "reason_codes": {"type": "keyword"},
    "missing_inputs": {"type": "keyword"},
    "evidence_references": {"type": "keyword"},
}


# OpenLineage ingest (src/data_observability/service.py::ingest_openlineage_event)
# writes these flat fields to the logs-dataobs.openlineage-* data stream. The
# shared strict data-stream template must map them explicitly; migration 0036
# adds them additively so the bound template stops rejecting valid events with a
# strict_dynamic_mapping_exception. Types mirror the exact written values:
# keyword for stable ids/fingerprints/namespaces/qualified-name arrays and the
# producer/schema URIs, date for the source event timestamp, and flattened for
# the safe/unknown facet bags.
OPENLINEAGE_PROPERTIES: Dict[str, Any] = {
    **{
        key: {"type": "keyword"}
        for key in [
            "event_id",
            "content_fingerprint",
            "producer",
            "schema_url",
            "job_namespace",
            "job_name",
            "input_assets",
            "output_assets",
        ]
    },
    "source_event_time": {"type": "date"},
    "safe_facets": {"type": "flattened"},
    "unknown_facets": {"type": "flattened"},
}


# The alert dispatcher (src/alerting/dispatcher.py) writes one record per channel
# to logs-dataobs.notification_delivery-*: the finding correlation fields plus the
# DeliveryResult (channel, status, reference, error_type). The shared strict
# data-stream template did not map channel/dataset/error_type/reference, so every
# delivery record was rejected with strict_dynamic_mapping_exception. Migration
# 0038 adds them additively. All are short identifiers, so keyword.
NOTIFICATION_DELIVERY_PROPERTIES: Dict[str, Any] = {
    key: {"type": "keyword"} for key in ["channel", "dataset", "error_type", "reference"]
}


# The Kafka Observer writes one cluster inventory record per cycle to
# logs-dataobs.kafka_inventory-*. Migration 0039 maps its summary fields. They are
# scoped to that pattern only: source_coverage is a list of provider names here but
# a double ratio on other indices, so it must not join the shared template.
_DATA_STREAM_PATTERN_PROPERTIES: Dict[str, Dict[str, Any]] = {
    # Migration 0040: AuditEvent fields absent from the shared security properties.
    "logs-dataobs.security-event-*": {
        key: {"type": "keyword"}
        for key in (
            "event_category",
            "request_id",
            "route",
            "http_method",
            "source_ip_hash",
            "user_agent_hash",
            # Migration 0041: privileged-access lifecycle audit fields.
            "grant_id",
            "grant_kind",
            "from_state",
            "to_state",
            "approver_subject",
            "acr",
            "permission_used",
        )
    }
    | {"auth_age_seconds": {"type": "long"}},
    "logs-dataobs.kafka_inventory-*": {
        "broker_count": {"type": "integer"},
        "consumer_group_count": {"type": "integer"},
        "controller_id": {"type": "keyword"},
        "health": {"type": "keyword"},
        "name": {"type": "keyword"},
        "source_coverage": {"type": "keyword"},
        "topic_count": {"type": "integer"},
    },
}


def _ensure_mutable_index(es: Elasticsearch, index: str) -> None:
    if not es.indices.exists(index=index):
        create_index_idempotent(es, index, mappings=_mapping(index))
    es.indices.put_alias(index=index, name=f"{index}-read")
    es.indices.put_alias(index=index, name=f"{index}-write", is_write_index=True)


def _ensure_data_stream_template(es: Elasticsearch, pattern: str) -> None:
    name = f"dataobs-{pattern.replace('*','template').replace('.','-')}"
    properties = (
        BASE_PROPERTIES
        | INCIDENT_AUTOMATION_PROPERTIES
        | KAFKA_PROPERTIES
        | OPENLINEAGE_PROPERTIES
        | NOTIFICATION_DELIVERY_PROPERTIES
        | {
            **MONITORING_PROPERTIES,
            **JOB_RUN_PROPERTIES,
            **SECURITY_PROPERTIES,
            **PROVIDER_PROPERTIES,
            "event_type": {"type": "keyword"},
            "message": {"type": "match_only_text"},
            "metricset": {"type": "keyword"},
            "value": {"type": "double"},
        }
        | _DATA_STREAM_PATTERN_PROPERTIES.get(pattern, {})
    )
    es.indices.put_index_template(
        name=name,
        index_patterns=[pattern],
        data_stream={},
        template={
            "mappings": {"dynamic": "strict", "properties": properties},
            "settings": {"index.default_pipeline": "_none"},
        },
        priority=500,
        allow_auto_create=True,
    )


def _mapping_type_matches(expected: Dict[str, Any], installed: Dict[str, Any]) -> bool:
    """Compare the immutable portions of an explicit property definition."""
    if expected.get("type") != installed.get("type"):
        return False
    expected_fields = expected.get("fields", {})
    installed_fields = installed.get("fields", {})
    fields_match = all(
        name in installed_fields and _mapping_type_matches(definition, installed_fields[name])
        for name, definition in expected_fields.items()
    )
    expected_properties = expected.get("properties", {})
    installed_properties = installed.get("properties", {})
    return fields_match and all(
        name in installed_properties and _mapping_type_matches(definition, installed_properties[name])
        for name, definition in expected_properties.items()
    )


def _mapping_update_type_matches(
    index: str,
    field: str,
    expected: Dict[str, Any],
    installed: Dict[str, Any],
) -> bool:
    """Accept exact mappings plus one released, additive compatibility case.

    Migration 0015 installed the decision ``reason`` field as ``keyword`` and
    released migration 0016 described it as ``match_only_text``. Elasticsearch
    cannot change an existing field type. Migration 0018 therefore adds the
    canonical ``decision_reason`` field instead. Preserve the immutable legacy
    field while applying every other 0016 field and keep all unknown conflicts
    fail-closed.
    """
    if _mapping_type_matches(expected, installed):
        return True
    return (
        index == _DATA_PRODUCT_DECISION_INDEX
        and field == "reason"
        and expected.get("type") == "match_only_text"
        and installed.get("type") == "keyword"
    )


def _apply_mapping_update(es: Elasticsearch, index: str, properties: Dict[str, Any]) -> None:
    """Add and verify explicit fields on a trusted concrete product index."""
    properties = _mapping_properties(properties)
    registered_targets = {
        name for migration in migrations() for name in migration.operations.get("mapping_updates", {})
    }
    if index not in registered_targets:
        raise RuntimeError(f"Mapping migration targets an unregistered concrete index: {index}")
    if not es.indices.exists(index=index):
        raise RuntimeError(f"Required mapping target does not exist: {index}")
    current = es.indices.get_mapping(index=index)[index]["mappings"]
    if current.get("dynamic") != "strict":
        raise RuntimeError(f"Required strict mapping is not installed on {index}")
    current_properties = current.get("properties", {})
    conflicts = [
        name
        for name, definition in properties.items()
        if (
            name in current_properties
            and not _mapping_update_type_matches(index, name, definition, current_properties[name])
        )
    ]
    if conflicts:
        raise RuntimeError(f"Incompatible existing mapping on {index}: {', '.join(sorted(conflicts))}")
    missing_properties = {name: definition for name, definition in properties.items() if name not in current_properties}
    if missing_properties:
        es.indices.put_mapping(index=index, dynamic="strict", properties=missing_properties)
    installed = es.indices.get_mapping(index=index)[index]["mappings"]
    if installed.get("dynamic") != "strict" or any(
        name not in installed.get("properties", {})
        or not _mapping_update_type_matches(index, name, definition, installed["properties"][name])
        for name, definition in properties.items()
    ):
        raise RuntimeError(f"Mapping verification failed for {index}")


def _ensure_transform(es: Elasticsearch, definition: Any) -> None:
    # Older migrations carried name-only placeholders; 0007 definitions are executable latest transforms.
    if not isinstance(definition, dict):
        return
    transform_id = definition["id"]
    body = {
        "source": {"index": [definition["source"]]},
        "dest": {"index": definition["destination"]},
        "latest": {"unique_key": definition["unique_key"], "sort": definition["sort"]},
        "frequency": "1m",
        "sync": {"time": {"field": definition["sort"], "delay": "60s"}},
    }
    try:
        es.transform.get_transform(transform_id=transform_id)
    except Exception:
        es.transform.put_transform(transform_id=transform_id, **body)
    try:
        es.transform.start_transform(transform_id=transform_id)
    except Exception as exc:
        if "already started" not in str(exc).lower():
            raise


def _rollover_data_stream(es: Elasticsearch, stream: str) -> None:
    """Start a new backing index, from the current template, on a data stream that already exists."""
    if es.indices.exists(index=stream):
        es.indices.rollover(alias=stream)


def _selected_migrations(through_migration_id: str | None = None) -> list[Any]:
    """Return a dependency-complete released prefix, optionally bounded by ID."""
    released = migrations()
    if through_migration_id is None:
        return released
    ids = [migration.migration_id for migration in released]
    if through_migration_id not in ids:
        raise ValueError(f"Unknown migration id: {through_migration_id}")
    selected = released[: ids.index(through_migration_id) + 1]
    selected_ids = {migration.migration_id for migration in selected}
    for migration in selected:
        missing = set(migration.dependencies) - selected_ids
        if missing:
            raise RuntimeError(
                f"Migration prefix through {through_migration_id} is dependency-invalid: "
                f"{migration.migration_id} requires {', '.join(sorted(missing))}"
            )
    return selected


def _ensure_data_stream_contracts(es: Elasticsearch, migration: Any) -> None:
    """Idempotently put the ILM policy, component template and index template of each data stream contract."""
    for pattern, contract in migration.operations.get("data_stream_contracts", {}).items():
        stem = pattern.replace("-*", "").replace(".", "-")
        component = f"dataobs-{stem}-mappings"
        policy = f"dataobs-{stem}-{contract['retention']}"
        es.ilm.put_lifecycle(
            name=policy,
            policy={
                "phases": {
                    "hot": {"actions": {}},
                    "delete": {"min_age": contract["retention"], "actions": {"delete": {}}},
                }
            },
        )
        es.cluster.put_component_template(
            name=component, template={"mappings": {"dynamic": "strict", "properties": contract["properties"]}}
        )
        es.indices.put_index_template(
            name=f"dataobs-{stem}-template",
            index_patterns=[pattern],
            data_stream={},
            composed_of=[component],
            priority=250,
            template={"settings": {"index.lifecycle.name": policy}},
        )


def _reconcile_template_resources(es: Elasticsearch, migration: Any) -> None:
    """Recreate only idempotent put-style cluster-state resources of an already-applied migration."""
    for pattern in migration.operations.get("data_streams", []):
        _ensure_data_stream_template(es, pattern)
    _ensure_data_stream_contracts(es, migration)


def apply(es: Elasticsearch, *, through_migration_id: str | None = None) -> List[Dict[str, Any]]:
    if not es.indices.exists(index=MIGRATION_STATE_INDEX):
        create_index_idempotent(
            es,
            MIGRATION_STATE_INDEX,
            mappings={
                "dynamic": "strict",
                "properties": {
                    "migration_id": {"type": "keyword"},
                    "schema_version": {"type": "keyword"},
                    "checksum": {"type": "keyword"},
                    "applied_at": {"type": "date"},
                    "status": {"type": "keyword"},
                },
            },
        )
    diagnostic = status(es)
    if diagnostic.get("conflicts"):
        conflict = diagnostic["conflicts"][0]
        raise RuntimeError(
            "migration_registry_conflict: "
            f"migration_id={conflict['migration_id']}; "
            f"expected_name={conflict['expected_current_name']}; "
            f"observed_name={conflict['observed_stored_name']}; "
            f"expected_checksum={conflict['expected_current_checksum']}; "
            f"observed_checksum={conflict['observed_stored_checksum']}; "
            f"collision_type={conflict['collision_type']}; "
            f"operator_action={conflict['operator_action_required']}"
        )
    applied = diagnostic.get("applied", {})
    out: list[dict[str, Any]] = []
    applied_ids: set[str] = set(applied)
    for m in _selected_migrations(through_migration_id):
        for dep in m.dependencies:
            if dep not in applied_ids:
                raise RuntimeError(f"Migration {m.migration_id} depends on unapplied {dep}")
        existing = applied.get(m.migration_id)
        if existing and existing.get("checksum") != m.checksum:
            observed_name = existing.get("migration_name", existing.get("name", "unrecorded"))
            raise RuntimeError(
                "migration_registry_conflict: "
                f"migration_id={m.migration_id}; expected_name={m.migration_id}; "
                f"observed_name={observed_name}; expected_checksum={m.checksum}; "
                f"observed_checksum={existing.get('checksum', 'missing')}; "
                "collision_type=identity_checksum_mismatch; operator_action=stop, export "
                "migration-state and resource evidence, then obtain Team 0 approval; no later "
                "migration was applied"
            )
        if existing:
            # Templates, component templates and ILM policies are cluster state that a snapshot taken with
            # include_global_state=False does not carry. Re-put them (idempotent, migration order, last wins).
            _reconcile_template_resources(es, m)
            out.append(existing)
            applied_ids.add(m.migration_id)
            continue
        for index in m.operations.get("mutable_indices", []):
            _ensure_mutable_index(es, index)
        for pattern in m.operations.get("data_streams", []):
            _ensure_data_stream_template(es, pattern)
        for definition in m.operations.get("transforms", []):
            _ensure_transform(es, definition)
        for index, properties in m.operations.get("mapping_updates", {}).items():
            _apply_mapping_update(es, index, properties)
        _ensure_data_stream_contracts(es, m)
        for stream in m.operations.get("data_stream_rollovers", []):
            _rollover_data_stream(es, stream)
        doc = {
            "migration_id": m.migration_id,
            "schema_version": m.schema_version,
            "checksum": m.checksum,
            "applied_at": datetime.now(timezone.utc).isoformat(),
            "status": "applied",
        }
        es.index(index=MIGRATION_STATE_INDEX, id=m.migration_id, document=doc, refresh="wait_for")
        out.append(doc)
        applied_ids.add(m.migration_id)
    es.indices.refresh(index=MIGRATION_STATE_INDEX)
    return out


def status(es: Elasticsearch) -> Dict[str, Any]:
    """Return a non-destructive, fail-closed migration diagnostic."""
    registry = migrations()
    ids = [migration.migration_id for migration in registry]
    duplicate_ids = sorted({migration_id for migration_id in ids if ids.count(migration_id) > 1})
    prefixes = [migration_id.split("_", 1)[0] for migration_id in ids]
    duplicate_prefixes = sorted({prefix for prefix in prefixes if prefixes.count(prefix) > 1})
    required = {migration.migration_id: migration for migration in registry}
    applied: dict[str, dict[str, Any]] = {}
    if es.indices.exists(index=MIGRATION_STATE_INDEX):
        resp = es.search(index=MIGRATION_STATE_INDEX, query={"match_all": {}}, size=1000)
        applied = {hit["_source"]["migration_id"]: hit["_source"] for hit in resp["hits"]["hits"]}

    missing = [migration_id for migration_id in ids if migration_id not in applied]
    unknown = sorted(set(applied) - set(required))
    conflicts = []
    expected_by_number = {migration_id.split("_", 1)[0]: migration for migration_id, migration in required.items()}
    for observed_id in unknown:
        expected = expected_by_number.get(observed_id.split("_", 1)[0])
        if expected is not None:
            observed_conflict = applied[observed_id]
            conflicts.append(
                {
                    "state": "migration_registry_conflict",
                    "migration_id": expected.migration_id.split("_", 1)[0],
                    "expected_current_checksum": expected.checksum,
                    "observed_stored_checksum": observed_conflict.get("checksum"),
                    "expected_current_name": expected.migration_id,
                    "observed_stored_name": observed_conflict.get(
                        "migration_name", observed_conflict.get("name", observed_id)
                    ),
                    "collision_type": "historical_numeric_id_reuse",
                    "operator_action_required": (
                        "Stop. Export migration-state and resource evidence, verify checksums, "
                        "retain the audit bundle, and obtain explicit Team 0 approval."
                    ),
                }
            )
    for migration_id, migration in required.items():
        observed = applied.get(migration_id)
        if not observed:
            continue
        observed_name = observed.get("migration_name", observed.get("name"))
        checksum_mismatch = observed.get("checksum") != migration.checksum
        name_mismatch = observed_name is not None and observed_name != migration_id
        if checksum_mismatch or name_mismatch:
            conflicts.append(
                {
                    "state": "migration_registry_conflict",
                    "migration_id": migration_id,
                    "expected_current_checksum": migration.checksum,
                    "observed_stored_checksum": observed.get("checksum"),
                    "expected_current_name": migration_id,
                    "observed_stored_name": observed_name or "unrecorded",
                    "collision_type": (
                        "identity_checksum_mismatch" if checksum_mismatch else "historical_name_mismatch"
                    ),
                    "operator_action_required": (
                        "Stop. Export migration-state and resource evidence, verify checksums, "
                        "retain the audit bundle, and obtain explicit Team 0 approval."
                    ),
                }
            )

    applied_ids = set(applied)
    dependency_violations = [
        {
            "migration_id": migration.migration_id,
            "missing_dependencies": sorted(set(migration.dependencies) - applied_ids),
        }
        for migration in registry
        if migration.migration_id in applied and set(migration.dependencies) - applied_ids
    ]
    terminal = ids[-1] if ids else None
    resource_readiness: dict[str, bool] = {}
    if terminal and terminal in applied and not conflicts:
        terminal_migration = required[terminal]
        for index in terminal_migration.operations.get("mutable_indices", []):
            resource_readiness[index] = bool(es.indices.exists(index=index))
        for pattern in terminal_migration.operations.get("data_stream_contracts", {}):
            template = f"dataobs-{pattern.replace('-*', '').replace('.', '-')}-template"
            try:
                resource_readiness[pattern] = bool(es.indices.exists_index_template(name=template))
            except (AttributeError, TypeError):
                resource_readiness[pattern] = True

    ready = not any(
        [
            missing,
            unknown,
            conflicts,
            dependency_violations,
            duplicate_ids,
            duplicate_prefixes,
            [name for name, present in resource_readiness.items() if not present],
        ]
    )
    return {
        "registry_sequence": ids,
        "terminal_migration": terminal,
        "applied": applied,
        "missing": missing,
        "checksum_mismatch": [
            item["migration_id"] for item in conflicts if item["collision_type"] == "identity_checksum_mismatch"
        ],
        "unknown_orphaned_applied_ids": unknown,
        "historical_name_mismatch": [
            item["migration_id"] for item in conflicts if item["collision_type"] == "historical_name_mismatch"
        ],
        "dependency_violations": dependency_violations,
        "duplicate_id_definitions": duplicate_ids,
        "duplicate_numeric_prefixes": duplicate_prefixes,
        "conflicts": conflicts,
        "resource_readiness": resource_readiness,
        "ready": ready,
    }


def rollback(es: Elasticsearch, migration_id: str = "0001_product_foundation") -> Dict[str, Any]:
    if es.indices.exists(index=MIGRATION_STATE_INDEX):
        es.delete(index=MIGRATION_STATE_INDEX, id=migration_id, ignore=[404])
    return {
        "migration_id": migration_id,
        "status": "rollback_record_removed",
        "strategy": "templates/indices are retained; remove manually after snapshot validation",
    }

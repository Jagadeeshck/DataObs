"""B33: Kafka Observer writes must fit the strict Elasticsearch mappings.

The observer's other unit tests use in-memory repositories, so a strict-mapping gap
only surfaced against a live stack (Certification Kafka exit 70). These tests pin
the shapes that failed: the checkpoint document and the 0039 projection fields.
"""

from typing import Any

from packages.elastic_store import registry
from packages.elastic_store.manifest import migrations
from services.kafka_observer.repository import ElasticsearchObserverRepository


class _RecordingES:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def index(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(kwargs)
        return {"result": "created"}


def _installed_properties(index: str) -> dict[str, Any]:
    """Clean-install mapping for a concrete index: shared base plus every released update."""
    properties = dict(registry._mapping(index)["properties"])
    for migration in migrations():
        contract = migration.operations.get("mapping_updates", {}).get(index)
        if contract is not None:
            properties |= registry._mapping_properties(contract)
    return properties


def test_checkpoint_document_fits_strict_mapping_and_round_trips() -> None:
    es = _RecordingES()
    repository = ElasticsearchObserverRepository(es, "tenant-alpha", "test", "kafka-certification")
    checkpoint = {
        "last_attempted_collection": "2026-12-03T00:00:00+00:00",
        "last_successful_collection": "2026-12-03T00:00:01+00:00",
        "collection_fingerprint": "abc",
        "source_cursor": None,
        "last_failure_category": None,
        "consecutive_failure_count": 0,
        "retry_after": None,
    }
    repository.save_checkpoint("offsets", checkpoint)
    document = es.calls[-1]["document"]
    mapped = _installed_properties("dataobs-kafka-observer-checkpoints-v1")
    assert set(document) <= set(mapped), sorted(set(document) - set(mapped))
    assert mapped["document"]["type"] == "flattened"
    assert document["document"] == checkpoint


def test_0039_maps_observer_projection_fields_on_kafka_indices() -> None:
    expected = {
        "dataobs-kafka-clusters-v1": {"broker_count", "controller_id", "health", "source_coverage", "topic_count"},
        "dataobs-kafka-brokers-v1": {"controller", "health", "host", "port", "rack"},
        "dataobs-kafka-topics-v1": {"cleanup_policy", "health", "min_insync_replicas", "stream_id", "topic"},
        "dataobs-kafka-partitions-v1": {"health", "under_replicated"},
        "dataobs-kafka-consumer-groups-v1": {"assignments", "group_id", "lag_heatmap", "members", "total_lag"},
    }
    for index, fields in expected.items():
        missing = fields - set(_installed_properties(index))
        assert not missing, (index, sorted(missing))


def test_kafka_inventory_fields_are_scoped_to_their_data_stream() -> None:
    scoped = registry._DATA_STREAM_PATTERN_PROPERTIES["logs-dataobs.kafka_inventory-*"]
    assert scoped["source_coverage"] == {"type": "keyword"}
    # source_coverage is a double ratio on other indices; it must not leak into other templates.
    assert set(registry._DATA_STREAM_PATTERN_PROPERTIES) == {
        "logs-dataobs.kafka_inventory-*",
        "logs-dataobs.security-event-*",
    }

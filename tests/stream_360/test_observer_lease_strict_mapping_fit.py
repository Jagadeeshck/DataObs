"""Regression: the Kafka observer lease writes must fit the strict leases mapping.

In the v1.0.2 demo the first lease acquire failed with strict_dynamic_mapping_exception
(fencing_token / renewed_at unmapped), the scheduler swallowed it, and the observer never collected.
"""

import json
import re
from typing import Any

from packages.elastic_store import registry
from packages.elastic_store.manifest import migrations
from services.kafka_observer.cli import _log_collection_error
from services.kafka_observer.repository import ElasticsearchObserverRepository

LEASES = "dataobs-kafka-observer-leases-v1"


class _RecordingES:
    def __init__(self) -> None:
        self.updates: list[dict[str, Any]] = []

    def update(self, **kwargs: Any) -> dict[str, Any]:
        self.updates.append(kwargs)
        return {"result": "created"}


def _installed_properties(index: str) -> dict[str, Any]:
    properties = dict(registry._mapping(index)["properties"])
    for migration in migrations():
        contract = migration.operations.get("mapping_updates", {}).get(index)
        if contract is not None:
            properties |= registry._mapping_properties(contract)
    return properties


def test_lease_upsert_and_script_fields_fit_installed_mapping() -> None:
    es = _RecordingES()
    repository = ElasticsearchObserverRepository(es, "tenant-alpha", "test", "kafka-certification")
    assert repository.acquire_lease("inventory", "owner-1", "2026-12-03T00:00:00+00:00") is True
    call = es.updates[-1]
    mapped = _installed_properties(LEASES)
    written = set(call["upsert"]) | set(re.findall(r"ctx\._source\.(\w+)\s*=", call["script"]["source"]))
    assert written <= set(mapped), sorted(written - set(mapped))
    assert mapped["fencing_token"]["type"] == "long"
    assert mapped["renewed_at"]["type"] == "date"
    assert call["upsert"]["fencing_token"] == 1


def test_log_collection_error_is_bounded_and_redacted(capsys: Any) -> None:
    class _EsError(Exception):
        status_code = 400
        body = {"error": {"type": "strict_dynamic_mapping_exception", "reason": "secret-token-value"}}

    _log_collection_error("inventory", _EsError("password=hunter2"), 3)
    line = capsys.readouterr().out.strip()
    payload = json.loads(line)
    assert payload["capability"] == "inventory"
    assert payload["error_category"] == "_EsError"
    assert payload["status_code"] == 400
    assert payload["reason_type"] == "strict_dynamic_mapping_exception"
    assert payload["consecutive_failures"] == 3
    assert "hunter2" not in line and "secret-token-value" not in line

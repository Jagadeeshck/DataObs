"""Regression: correlation/flood repositories must use aliases the ES bootstrap creates.

The bootstrap (packages/elastic_store/registry.py) creates ``<index>-read`` / ``<index>-write``
for each mutable index, e.g. ``dataobs-incident-correlations-v1-read``. The repositories used
``dataobs-incident-correlations-read`` (no ``-v1``), so ES raised index_not_found and
GET /api/v1/incident-correlation/groups returned HTTP 500 in the demo.
"""

from __future__ import annotations

from typing import Any

import pytest
from elasticsearch import NotFoundError

from packages.elastic_store.aliases import read_alias, write_alias
from packages.elastic_store.manifest import INCIDENT_AUTOMATION_MUTABLE_INDICES
from services.incident_manager.correlation.elasticsearch_repository import ElasticsearchCorrelationRepository
from services.incident_manager.flood_control.elasticsearch_repository import ElasticsearchFloodRepository

GROUPS = "dataobs-incident-correlations-v1"
STORMS = "dataobs-incident-suppressions-v1"


class _BootstrappedClient:
    """Knows only the aliases created by the real bootstrap; anything else is index_not_found."""

    def __init__(self, indices: list[str]) -> None:
        self.known = {f(i) for i in indices for f in (read_alias, write_alias)}
        self.searched: list[str] = []

    def _require(self, index: str) -> None:
        if index not in self.known:
            raise NotFoundError(404, "index_not_found_exception", {"error": {"type": "index_not_found_exception"}})

    def search(self, *, index: str, **_: Any) -> dict[str, Any]:
        self._require(index)
        self.searched.append(index)
        return {"hits": {"hits": []}}

    def get(self, *, index: str, **_: Any) -> dict[str, Any]:
        self._require(index)
        raise NotFoundError(404, "not_found", {"found": False})


def test_alias_source_indices_are_bootstrapped_mutable_indices() -> None:
    assert GROUPS in INCIDENT_AUTOMATION_MUTABLE_INDICES


def test_list_groups_on_empty_bootstrapped_store_returns_empty() -> None:
    client = _BootstrappedClient([GROUPS])
    assert ElasticsearchCorrelationRepository(client).list_groups("tenant-a", "prod", limit=25) == []
    assert client.searched == [read_alias(GROUPS)]


def test_list_storms_on_empty_bootstrapped_store_returns_empty() -> None:
    client = _BootstrappedClient([STORMS])
    assert ElasticsearchFloodRepository(client).list_storms("tenant-a", "prod", limit=25) == []


@pytest.mark.parametrize(
    "module, index",
    [
        ("services.incident_manager.correlation.elasticsearch_repository", GROUPS),
        ("services.incident_manager.flood_control.elasticsearch_repository", STORMS),
    ],
)
def test_alias_constants_match_bootstrap_naming(module: str, index: str) -> None:
    import importlib

    mod = importlib.import_module(module)
    values = {v for k, v in vars(mod).items() if k.endswith("ALIAS") and isinstance(v, str)}
    assert values == {read_alias(index), write_alias(index)}

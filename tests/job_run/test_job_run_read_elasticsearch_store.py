"""Regression: jobs/runs list APIs must read what OpenLineage ingest wrote when the store is Elasticsearch-backed.

The list routes used to read in-memory dicts (``store._dataobs_jobs`` / ``store._dataobs_job_runs``) that an
ElasticsearchStore never has, so every list answered ``items=[]`` after a successful 202 ingest.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock

from elasticsearch import NotFoundError
from fastapi.testclient import TestClient

from src.api.app import StoreBundle, create_app
from src.api.es_store import ElasticsearchStore
from src.data_observability.service import DataObservabilityService
from tests.test_data_observability import event, settings


class FakeES:
    """Minimal index/get/create/search/refresh double keyed by index name (term filters only)."""

    def __init__(self) -> None:
        self.docs: dict[str, dict[str, dict[str, Any]]] = {}
        self.indices = MagicMock()

    def index(self, index, id, document, refresh=None):
        self.docs.setdefault(index, {})[id] = dict(document)

    def create(self, index, id, document, refresh=None):
        self.index(index, id, document)

    def get(self, index, id):
        try:
            return {"_source": self.docs[index][id]}
        except KeyError:
            raise NotFoundError("not found", MagicMock(status=404), {})

    def search(self, index, query=None, size=10, from_=0, sort=None, **_):
        if index not in self.docs:
            raise NotFoundError("no index", MagicMock(status=404), {})
        terms = [m["term"] for m in (query or {}).get("bool", {}).get("must", []) if "term" in m]
        hits = [d for d in self.docs[index].values() if all(d.get(k) == v for t in terms for k, v in t.items())]
        return {"hits": {"hits": [{"_source": d} for d in hits[from_ : from_ + size]]}}


def es_store(fake: FakeES, tenant: str) -> ElasticsearchStore:
    store = object.__new__(ElasticsearchStore)
    store._es = fake
    store._tenant = tenant
    return store


def test_jobs_and_runs_lists_read_elasticsearch_after_ingest():
    fake = FakeES()
    store = es_store(fake, "default")
    client = TestClient(create_app(settings=settings(), store_bundle=StoreBundle(store=store)))
    headers = {"X-DataObs-Environment": "development"}

    assert client.post("/api/v1/openlineage/events", json=event(), headers=headers).status_code == 202

    jobs = client.get("/api/v1/jobs", headers=headers).json()["items"]
    runs = client.get("/api/v1/runs", headers=headers).json()["items"]
    assert [j["name"] for j in jobs] == ["build_orders"]
    assert [r["job_name"] for r in runs] == ["build_orders"]
    assert [r["job_id"] for r in client.get(f"/api/v1/jobs/{jobs[0]['job_id']}/runs", headers=headers).json()["items"]]

    # Environment scoping is preserved: a job ingested for another environment is not listed.
    DataObservabilityService(store, "default", "production").ingest_openlineage_event(event())
    assert len(fake.docs["dataobs-job-definitions-v1"]) == 2
    assert [j["environment"] for j in client.get("/api/v1/jobs", headers=headers).json()["items"]] == ["development"]
    assert [r["environment"] for r in client.get("/api/v1/runs", headers=headers).json()["items"]] == ["development"]


def test_job_listing_is_tenant_scoped_on_elasticsearch_store():
    fake = FakeES()
    DataObservabilityService(es_store(fake, "tenant-a"), "tenant-a", "development").ingest_openlineage_event(event())
    assert DataObservabilityService(es_store(fake, "tenant-a"), "tenant-a", "development").search_jobs()
    assert DataObservabilityService(es_store(fake, "tenant-b"), "tenant-b", "development").search_jobs() == []


def test_job_listing_missing_index_is_empty_not_error():
    assert es_store(FakeES(), "default").search_dataobs_jobs() == []

"""Elasticsearch-store level checks for OpenLineage tenant isolation (recording mock client, no live ES)."""

import dataclasses
from unittest.mock import MagicMock, patch

from elasticsearch import ConflictError, NotFoundError

from src.api.app import StoreBundle, create_app
from src.api.es_store import ElasticsearchStore
from src.data_observability import store_extensions
from tests.test_data_observability import settings


def _es():
    es = MagicMock()
    es.ilm.get_lifecycle.return_value = {"dataobs-api-ilm": {}}
    es.indices.exists.return_value = False
    return es


def _store(tenant="tenant-b", es=None):
    return ElasticsearchStore(es or _es(), tenant_id=tenant)


def _not_found():
    return NotFoundError("not found", MagicMock(status=404), {})


def test_index_names_are_tenant_suffixed_for_edges_and_job_runs():
    es = _es()
    es.get.side_effect = _not_found()
    es.search.return_value = {"hits": {"hits": []}}
    store = _store("tenant-b", es)
    assert store.get_dataobs_lineage_edge("e1") is None
    assert store.get_dataobs_job_run("r1") is None
    store.traverse_dataobs_lineage("warehouse:a", "upstream")
    assert [c.kwargs["index"] for c in es.get.call_args_list] == [
        "dataobs-lineage-edges-v1-tenant-b",
        "dataobs-job-runs-v1-tenant-b",
    ]
    assert es.search.call_args.kwargs["index"] == "dataobs-lineage-edges-v1-tenant-b"
    # The names the writers use (es_store._do_index) are identical.
    assert store_extensions._index(store, "lineage-edges") == "dataobs-lineage-edges-v1-tenant-b"
    assert store_extensions._index(store, "job-runs") == "dataobs-job-runs-v1-tenant-b"


def test_document_get_rejects_other_tenant_source():
    es = _es()
    store = _store("tenant-b", es)
    for short, getter in (
        ("jobs", store.get_dataobs_job),
        ("column-lineage-edges", lambda i: store_extensions.es_get_column_edge(store, i)),
        ("lineage-events", store.get_dataobs_lineage_event),
        ("job-runs", store.get_dataobs_job_run),
        ("lineage-edges", store.get_dataobs_lineage_edge),
    ):
        es.get.return_value = {"_source": {"tenant_id": "tenant-a", "marker": short}}
        assert getter("id-1") is None, short
        es.get.return_value = {"_source": {"tenant_id": "tenant-b", "marker": short}}
        assert getter("id-1")["marker"] == short


def test_event_conflict_never_returns_other_tenants_event():
    es = _es()
    es.create.side_effect = ConflictError("conflict", MagicMock(status=409), {})
    es.get.return_value = {"_source": {"tenant_id": "tenant-a", "event_id": "e1", "content_fingerprint": "A"}}
    result = _store("tenant-b", es).append_dataobs_lineage_event({"event_id": "e1", "content_fingerprint": "B"})
    assert result["created"] is False
    assert result["event"]["content_fingerprint"] == "B"
    assert result["event"]["tenant_id"] == "tenant-b"


def test_traverse_missing_index_is_empty():
    es = _es()
    es.search.side_effect = _not_found()
    result = _store("tenant-b", es).traverse_dataobs_lineage("warehouse:a", "downstream")
    assert result["nodes"] == [] and result["edges"] == [] and result["count"] == 0


def test_per_tenant_store_cache_reuses_client():
    from fastapi.testclient import TestClient

    from src.security.models import Principal, TenantAccess
    from src.security.roles import permissions_for_roles

    es = _es()
    es.get.side_effect = _not_found()
    es.search.return_value = {"hits": {"hits": []}}
    bundle_store = ElasticsearchStore(es, tenant_id="default")
    app_settings = dataclasses.replace(settings(), store_backend="elasticsearch")
    app = create_app(settings=app_settings, store_bundle=StoreBundle(store=bundle_store))

    class Auth:
        def authenticate(self, token):
            roles = frozenset({"platform_admin"})
            return Principal(
                f"user-{token}",
                "test:local",
                "user",
                roles=roles,
                permissions=permissions_for_roles(roles),
                tenant_access=frozenset({TenantAccess(token, frozenset({"development"}))}),
            )

    app.state.authenticator = Auth()
    client = TestClient(app)
    path = "/api/data-observability/assets/warehouse:a"
    built = []
    original_init = ElasticsearchStore.__init__

    def counting_init(self, client_, *args, **kwargs):
        built.append((client_, kwargs.get("tenant_id")))
        original_init(self, client_, *args, **kwargs)

    with patch.object(ElasticsearchStore, "__init__", counting_init):
        for token in ("tenant-b", "tenant-b", "default"):
            client.get(path, headers={"Authorization": f"Bearer {token}", "X-DataObs-Environment": "development"})
    assert built == [(es, "tenant-b")]
    get_indices = [c.kwargs["index"] for c in es.get.call_args_list if "index" in c.kwargs]
    assert get_indices.count("dataobs-assets-v1-tenant-b") == 2
    assert get_indices.count("dataobs-assets-v1-default") == 1

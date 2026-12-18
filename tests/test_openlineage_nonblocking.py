import asyncio
import time
from unittest.mock import MagicMock

import httpx

from src.api.app import StoreBundle, create_app
from src.api.es_store import ElasticsearchStore
from src.api.store import InMemoryStore
from src.data_observability.service import DataObservabilityService
from tests.test_data_observability import event, settings


class SlowStore(InMemoryStore):
    def append_dataobs_lineage_event(self, evt):
        time.sleep(1.0)
        return super().append_dataobs_lineage_event(evt)


def test_health_and_auth_config_stay_responsive_during_ingest():
    app = create_app(settings=settings(), store_bundle=StoreBundle(store=SlowStore()))

    async def scenario():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            post = asyncio.create_task(c.post("/api/v1/openlineage/events", json=event()))
            await asyncio.sleep(0.2)
            timings = {}
            for path in ("/health", "/api/v1/auth/config"):
                start = time.perf_counter()
                resp = await c.get(path)
                timings[path] = (resp.status_code, time.perf_counter() - start)
            return (await post), timings

    resp, timings = asyncio.run(scenario())
    assert resp.status_code == 202
    for path, (code, elapsed) in timings.items():
        assert code == 200, path
        assert elapsed < 0.3, (path, elapsed)


class RecordingStore(InMemoryStore):
    def __init__(self):
        super().__init__()
        self.calls = []

    def dataobs_refresh_scope(self):
        store = self

        class Scope:
            def __enter__(self):
                store.calls.append("enter")

            def __exit__(self, *exc):
                store.calls.append("exit")

        return Scope()

    def dataobs_flush_refresh(self):
        self.calls.append("flush")

    def search_dataobs_job_runs(self, *a, **k):
        self.calls.append("search_job_runs")
        return super().search_dataobs_job_runs(*a, **k)


def test_scope_wraps_event_and_flush_precedes_health_searches():
    store = RecordingStore()
    result = DataObservabilityService(store, "default", "default").ingest_openlineage_event(event())
    assert result["deduplicated"] is False
    calls = store.calls
    assert calls[0] == "enter" and calls[-1] == "exit"
    first_search = calls.index("search_job_runs")
    assert "flush" in calls[:first_search]


def _es_service(tenant, es):
    store = ElasticsearchStore.__new__(ElasticsearchStore)
    store._es = es
    store._tenant = tenant
    es.create.return_value = {}
    es.get.side_effect = __import__("elasticsearch").NotFoundError("nf", MagicMock(status=404), {})
    es.search.return_value = {"hits": {"hits": []}}
    return DataObservabilityService(store, tenant, "default")


def test_refresh_indices_are_tenant_scoped():
    seen = {}
    for tenant in ("alpha", "beta"):
        es = MagicMock()
        _es_service(tenant, es).ingest_openlineage_event(event())
        indices = {i for c in es.indices.refresh.call_args_list for i in c.kwargs["index"]}
        written = {c.kwargs["index"] for c in es.index.call_args_list + es.create.call_args_list}
        assert written and written <= indices  # every written index is refreshed
        other = "beta" if tenant == "alpha" else "alpha"
        assert not any(i.endswith(f"-{other}") for i in indices), indices
        assert any(i.endswith(f"-{tenant}") for i in indices), indices
        assert all(c.kwargs["refresh"] is False for c in es.index.call_args_list + es.create.call_args_list)
        seen[tenant] = {i for i in indices if i.endswith(f"-{tenant}")}
    assert seen["alpha"].isdisjoint(seen["beta"])

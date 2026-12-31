import httpx
import pytest
from elastic_transport import ApiResponseMeta, HttpHeaders, NodeConfig
from elasticsearch import ApiError

from src.api.app import StoreBundle, create_app
from src.api.store import InMemoryStore
from tests.test_data_observability import event, settings

_SECRET_MARKERS = ("cluster_block_exception", "flood-stage", "logs-dataobs.openlineage-default", "read-only")


def _api_error(status, error_type="cluster_block_exception", reason=None):
    meta = ApiResponseMeta(
        status=status, http_version="1.1", headers=HttpHeaders(), duration=0.0, node=NodeConfig("http", "es", 9200)
    )
    body = {
        "error": {
            "type": error_type,
            "reason": reason
            or "index [logs-dataobs.openlineage-default] blocked: [read-only-allow-delete] flood-stage",
        },
        "status": status,
    }
    return ApiError(body["error"]["reason"], meta, body)


class BlockedStore(InMemoryStore):
    def __init__(self, error):
        super().__init__()
        self._error = error

    def append_dataobs_lineage_event(self, evt):
        raise self._error


class BrokenStore(InMemoryStore):
    def append_dataobs_lineage_event(self, evt):
        raise RuntimeError("boom")


def _post(store):
    app = create_app(settings=settings(), store_bundle=StoreBundle(store=store))

    async def go():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, raise_app_exceptions=False), base_url="http://t"
        ) as c:
            return await c.post("/api/v1/openlineage/events", json=event())

    import asyncio

    return asyncio.run(go())


@pytest.mark.parametrize("status", [429, 503, 403])
def test_es_write_block_returns_typed_503_with_retry_after(status):
    resp = _post(BlockedStore(_api_error(status)))
    assert resp.status_code == 503
    assert resp.headers["retry-after"] == "30"
    body = resp.json()
    assert body["error"]["code"] == "storage_write_unavailable"
    assert not any(marker in resp.text.lower() for marker in _SECRET_MARKERS)


def test_unrelated_elasticsearch_error_still_500():
    assert _post(BlockedStore(_api_error(400, "mapper_parsing_exception", "failed to parse field"))).status_code == 500


def test_unexpected_error_still_500():
    assert _post(BrokenStore()).status_code == 500


_INGEST_ROUTES = ("/api/v1/openlineage/events", "/api/v1/lineage", "/api/data-observability/lineage/events")


@pytest.mark.parametrize("route", _INGEST_ROUTES)
def test_openapi_declares_503_envelope_and_retry_after(route):
    spec = create_app(settings=settings(), store_bundle=StoreBundle(store=InMemoryStore())).openapi()
    response = spec["paths"][route]["post"]["responses"]["503"]
    assert response["content"]["application/json"]["schema"]["$ref"].endswith("/ErrorResponse")
    assert "storage_write_unavailable" in response["description"]
    assert response["headers"]["Retry-After"]["schema"]["type"] == "string"

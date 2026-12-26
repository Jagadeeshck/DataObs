"""Elasticsearch component state comes from a bounded read-only cluster health call, never hardcoded."""

from dataclasses import replace
from unittest.mock import Mock

import pytest
from elastic_transport import ApiResponseMeta, HttpHeaders, NodeConfig
from elasticsearch import ApiError, AuthenticationException, AuthorizationException, ConnectionTimeout
from elasticsearch import ConnectionError as EsConnectionError
from fastapi.testclient import TestClient

from src.api.app import StoreBundle, create_app, settings_from_env
from src.platform_operations.elasticsearch_health import ElasticsearchHealthProbe
from src.platform_operations.supportability import diagnostic_view
from src.security.models import Principal, TenantAccess
from src.security.permissions import Permission

_META = ApiResponseMeta(
    status=401, http_version="1.1", headers=HttpHeaders(), duration=0.0, node=NodeConfig("http", "h", 9200)
)
_SECRET = "node-secret-name index-of-other-tenant"


def _client(result=None, error=None):
    client = Mock()
    health = client.options.return_value.cluster.health
    if error is not None:
        health.side_effect = error
    else:
        health.return_value = result
    return client


def _app(permissions, client):
    settings = replace(settings_from_env(), store_backend="elasticsearch")
    app = create_app(settings=settings, store_bundle=StoreBundle(store=Mock()))
    app.state.audit_repository = Mock()
    app.state.authenticator = Mock()
    app.state.authenticator.authenticate.return_value = Principal(
        subject="u1",
        issuer="https://identity.example.test",
        principal_type="user",
        permissions=frozenset(permissions),
        tenant_access=frozenset({TenantAccess("t1", frozenset({"test"}))}),
    )
    return app


def _components(permissions, monkeypatch, client):
    monkeypatch.setattr("src.api.app.make_es_client", lambda settings: client)
    app = _app(permissions, client)
    response = TestClient(app).get("/api/v1/platform/components", headers={"X-DataObs-Tenant": "t1"})
    assert response.status_code == 200, response.text
    return response


ADMIN = {Permission.PLATFORM_OPERATIONS_READ, Permission.PLATFORM_ADMIN}


def _es_item(response):
    return next(i for i in response.json()["items"] if i["component"] == "elasticsearch")


@pytest.mark.parametrize("status,state", [("green", "healthy"), ("yellow", "degraded"), ("red", "unhealthy")])
def test_cluster_status_maps_to_component_state(monkeypatch, status, state):
    client = _client({"status": status, "cluster_name": _SECRET})
    item = _es_item(_components(ADMIN, monkeypatch, client))
    assert item == {"component": "elasticsearch", "state": state, "reason_code": f"cluster_status_{status}"}
    client.options.assert_called_once()
    assert client.options.call_args.kwargs["request_timeout"] <= 5


@pytest.mark.parametrize(
    "error,state,reason",
    [
        (ConnectionTimeout("t"), "unavailable", "elasticsearch_timeout"),
        (EsConnectionError(_SECRET), "unavailable", "elasticsearch_unreachable"),
        (AuthenticationException(_SECRET, _META, {"error": _SECRET}), "unknown", "elasticsearch_unauthorized"),
        (AuthorizationException(_SECRET, _META, {"error": _SECRET}), "unknown", "elasticsearch_unauthorized"),
        (ApiError(_SECRET, _META, {"error": _SECRET}), "unavailable", "elasticsearch_error"),
    ],
)
def test_failed_probe_is_never_healthy_and_leaks_nothing(monkeypatch, error, state, reason):
    response = _components(ADMIN, monkeypatch, _client(error=error))
    assert _es_item(response) == {"component": "elasticsearch", "state": state, "reason_code": reason}
    assert "secret" not in response.text and "other-tenant" not in response.text


def test_timed_out_health_body_is_unavailable(monkeypatch):
    item = _es_item(_components(ADMIN, monkeypatch, _client({"status": "green", "timed_out": True})))
    assert (item["state"], item["reason_code"]) == ("unavailable", "elasticsearch_timeout")


def test_no_elasticsearch_client_is_unknown_not_healthy():
    assert ElasticsearchHealthProbe().check(None) == {"state": "unknown", "reason_code": "elasticsearch_not_configured"}


def test_non_platform_caller_sees_only_unknown_and_es_is_not_called(monkeypatch):
    client = _client({"status": "green"})
    perms = {Permission.PLATFORM_OPERATIONS_READ}
    item = _es_item(_components(perms, monkeypatch, client))
    assert item == {"component": "elasticsearch", "state": "unknown", "reason_code": "platform_scope_required"}
    client.options.assert_not_called()


def test_result_is_cached_so_repeated_calls_do_not_hammer_elasticsearch():
    now = [0.0]
    probe = ElasticsearchHealthProbe(ttl_seconds=15, clock=lambda: now[0])
    client = _client({"status": "green"})
    for _ in range(5):
        assert probe.check(lambda: client)["state"] == "healthy"
    assert client.options.call_count == 1
    now[0] = 16.0
    probe.check(lambda: client)
    assert client.options.call_count == 2


def test_failure_is_cached_too():
    probe = ElasticsearchHealthProbe(ttl_seconds=15, clock=lambda: 0.0)
    client = _client(error=ConnectionTimeout("t"))
    probe.check(lambda: client)
    probe.check(lambda: client)
    assert client.options.call_count == 1


def test_diagnostic_connectivity_check_uses_measured_state_and_defaults_to_unknown():
    default = {c["id"]: c for c in diagnostic_view()["checks"]}["elasticsearch_connectivity"]
    assert default["state"] == "unknown"
    measured = {
        c["id"]: c for c in diagnostic_view({"state": "unhealthy", "reason_code": "cluster_status_red"})["checks"]
    }
    assert measured["elasticsearch_connectivity"]["state"] == "unhealthy"
    assert measured["elasticsearch_connectivity"]["reason_code"] == "CLUSTER_STATUS_RED"

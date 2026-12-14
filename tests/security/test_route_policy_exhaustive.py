"""Exhaustive route-policy coverage (Team 0): every operation is classified exactly once or is reviewed-public.

Covers the approved permission table: stream/consumer/schema reads, SLO writes, incident workbench, monitor aliases,
the quality/monitors run ambiguity, platform compatibility, compare/inspect scopes and the production docs treatment.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
from typing import Any

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from scripts.security.check_route_permissions import build_report, iter_routes, policy_match_count
from src.api import stream_routes
from src.api.app import create_app
from src.api.stream_routes import create_stream_router
from src.config.settings import load_settings
from src.security.errors import SecurityError
from src.security.models import Principal, TenantAccess
from src.security.permissions import Permission
from src.security.roles import permissions_for_roles
from src.security.route_policy import DEVELOPMENT_DOCS_ROUTES, PUBLIC_ROUTES, permission_for_route

_TOKEN_UNKNOWN = "nobody"

ISS = "https://idp.example.test/realms/dataobs"


def _settings(env: str):
    base = load_settings()
    return replace(base, runtime=replace(base.runtime, env=env), store_backend="memory")


class _Auth:
    """Maps a bearer name to a principal holding the permissions of one DataObs role."""

    def __init__(self) -> None:
        self.roles = {
            "viewer",
            "investigator",
            "operator",
            "monitor_editor",
            "tenant_admin",
            "collector",
            "platform_admin",
        }

    def authenticate(self, token):
        if token not in self.roles:
            raise SecurityError("token_missing", "An access token is required")
        roles = frozenset({token})
        return Principal(
            subject=f"sub-{token}",
            issuer=ISS,
            principal_type="user",
            roles=roles,
            permissions=permissions_for_roles(roles) | {Permission.AUTH_READ},
            tenant_access=frozenset({TenantAccess("tenant-a", frozenset({"prod"}))}),
        )


def _client(env: str = "production") -> TestClient:
    app = create_app(settings=_settings(env))
    app.state.authenticator = _Auth()
    return TestClient(app, raise_server_exceptions=False)


def _call(client: TestClient, method: str, path: str, role: str, **kwargs: Any):
    headers = {"Authorization": f"Bearer {role}", "X-DataObs-Tenant": "tenant-a", "X-DataObs-Environment": "prod"}
    headers.update(kwargs.pop("headers", {}))
    return client.request(method, path, headers=headers, **kwargs)


# --- exhaustive classification -------------------------------------------------------------------------------------


@pytest.mark.parametrize("env", ["development", "production"])
def test_every_operation_has_exactly_one_policy_or_is_reviewed_public(env):
    report = build_report(env)
    assert report["errors"] == []
    assert report["status"] == "pass"
    for row in report["routes"]:
        if row["public"]:
            assert (row["method"], row["path"]) in PUBLIC_ROUTES | (
                DEVELOPMENT_DOCS_ROUTES if env == "development" else frozenset()
            )
        else:
            assert row["protected"] and row["permission"], row


@pytest.mark.parametrize("env", ["development", "production"])
def test_checker_sees_every_openapi_operation(env):
    app = create_app(settings=_settings(env))
    walked = {
        (method, route.path.replace(":path", ""))
        for route in iter_routes(app.routes)
        for method in (getattr(route, "methods", None) or set()) - {"HEAD", "OPTIONS"}
    }
    documented = {
        (method.upper(), path)
        for path, item in app.openapi()["paths"].items()
        for method in item
        if method.upper() not in {"HEAD", "OPTIONS"}
    }
    assert len(documented) > 300
    assert documented <= walked, sorted(documented - walked)


def test_policy_is_never_ambiguous_for_quality_and_monitor_runs():
    for path in ("/api/v1/quality/monitors/{monitor_id}/run", "/api/v1/quality/rules/{rule_id}/executions"):
        assert policy_match_count("POST", path) == 1
        assert permission_for_route("POST", path) is Permission.QUALITY_EXECUTE
    assert policy_match_count("POST", "/api/v1/monitors/{monitor_id}/run") == 1
    assert permission_for_route("POST", "/api/v1/monitors/{monitor_id}/run") is Permission.MONITORS_EXECUTE
    # Non-run writes keep their write permission.
    assert permission_for_route("POST", "/api/v1/quality/monitors") is Permission.QUALITY_WRITE
    assert permission_for_route("PATCH", "/api/v1/monitors/{monitor_id}") is Permission.MONITORS_WRITE


def test_new_unreviewed_operations_still_fail_closed():
    for method, path in (
        ("GET", "/api/v1/unregistered"),
        ("POST", "/api/v1/stream-clusters"),  # clusters are read-only; a new write must be registered deliberately
        ("DELETE", "/api/v1/consumer-groups/{resource_id}"),
        ("POST", "/api/v1/schema-subjects/{resource_id}/evidence"),
        ("POST", "/api/v1/reliability/summary"),
        ("POST", "/openapi.json"),
    ):
        with pytest.raises(LookupError):
            permission_for_route(method, path)


# --- approved permissions ------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("method", "path", "permission"),
    [
        ("GET", "/api/v1/consumer-groups/{resource_id}/lag", Permission.STREAMS_READ),
        ("GET", "/api/v1/stream-clusters/{resource_id}/brokers", Permission.STREAMS_READ),
        ("GET", "/api/v1/schema-subjects/{resource_id}/versions", Permission.STREAMS_READ),
        ("GET", "/api/v1/stream-events", Permission.STREAMS_READ),
        ("GET", "/api/v1/stream-topology/nodes", Permission.STREAMS_READ),
        ("GET", "/api/v1/reliability/summary", Permission.STREAMS_READ),
        ("POST", "/api/v1/streams/{resource_id}/compare", Permission.STREAMS_READ),
        ("POST", "/api/v1/stream-clusters/{resource_id}/compare", Permission.STREAMS_READ),
        ("POST", "/api/v1/consumer-groups/{resource_id}/compare", Permission.STREAMS_READ),
        ("POST", "/api/v1/stream-investigation/blast-radius", Permission.STREAMS_READ),
        ("POST", "/api/v1/streams/{resource_id}/inspect", Permission.STREAMS_EXECUTE),
        ("GET", "/api/v1/stream-slos", Permission.STREAMS_READ),
        ("POST", "/api/v1/stream-slos", Permission.STREAMS_EXECUTE),
        ("PATCH", "/api/v1/stream-slos/{slo_id}", Permission.STREAMS_EXECUTE),
        ("DELETE", "/api/v1/stream-slos/{slo_id}", Permission.STREAMS_EXECUTE),
        ("POST", "/api/v1/pathway-slos", Permission.STREAMS_EXECUTE),
        ("PATCH", "/api/v1/pathway-slos/{slo_id}", Permission.STREAMS_EXECUTE),
        ("DELETE", "/api/v1/pathway-slos/{slo_id}", Permission.STREAMS_EXECUTE),
        ("GET", "/api/v1/pathway-slos/{slo_id}/status", Permission.STREAMS_READ),
        ("GET", "/api/v1/incident-workbench", Permission.INCIDENTS_READ),
        ("GET", "/api/v1/incident-workbench/{incident_id}/timeline", Permission.INCIDENTS_READ),
        ("POST", "/api/v1/incident-workbench/{incident_id}/mutations", Permission.INCIDENTS_WRITE),
        ("POST", "/api/v1/incident-workbench/{incident_id}/actions/preview", Permission.WORKFLOWS_EXECUTE),
        ("GET", "/api/v1/monitor-coverage", Permission.QUALITY_READ),
        ("GET", "/api/v1/monitor-recommendations", Permission.QUALITY_READ),
        ("POST", "/api/v1/monitor-recommendations/{recommendation_id}/{action}", Permission.QUALITY_WRITE),
        ("GET", "/api/v1/monitor-runtime/backlog", Permission.QUALITY_READ),
        ("GET", "/api/v1/monitor-runtime/health", Permission.QUALITY_READ),
        ("GET", "/api/v1/platform/compatibility", Permission.PLATFORM_OPERATIONS_READ),
        ("GET", "/api/v1/platform/upgrade-readiness", Permission.PLATFORM_OPERATIONS_READ),
        ("GET", "/openapi.json", Permission.PLATFORM_OPERATIONS_READ),
        ("GET", "/api/v1/datasets/{namespace}/{name:path}", Permission.ASSETS_READ),
    ],
)
def test_approved_permission_table(method, path, permission):
    assert permission_for_route(method, path) is permission


def test_role_grants_for_new_families_match_approved_intent():
    def holds(role: str, permission: Permission) -> bool:
        return permission in permissions_for_roles(frozenset({role}))

    for role in ("viewer", "investigator", "operator", "monitor_editor", "tenant_admin", "platform_admin"):
        assert holds(role, Permission.STREAMS_READ) and holds(role, Permission.PLATFORM_OPERATIONS_READ)
    # SLO writes: operator and admins only; viewers (and other non-operators) are denied.
    for role in ("operator", "tenant_admin", "platform_admin"):
        assert holds(role, Permission.STREAMS_EXECUTE)
    for role in ("viewer", "investigator", "monitor_editor", "workflow_approver", "collector"):
        assert not holds(role, Permission.STREAMS_EXECUTE)
    # Preview is the stricter workflows:execute: investigators (incidents:write only) cannot create approval material.
    assert holds("operator", Permission.WORKFLOWS_EXECUTE) and not holds("investigator", Permission.WORKFLOWS_EXECUTE)
    assert holds("investigator", Permission.INCIDENTS_WRITE) and not holds("viewer", Permission.INCIDENTS_WRITE)
    # Monitor run: operator and monitor_editor keep it; viewer, investigator and collector do not.
    for role in ("operator", "monitor_editor"):
        assert holds(role, Permission.QUALITY_EXECUTE)
    for role in ("viewer", "investigator", "collector"):
        assert not holds(role, Permission.QUALITY_EXECUTE)
    # Collector stays locked out of every read family.
    assert not holds("collector", Permission.STREAMS_READ) and not holds("collector", Permission.INCIDENTS_READ)


@pytest.mark.parametrize(
    ("method", "path", "allowed", "denied"),
    [
        ("GET", "/api/v1/consumer-groups", ("viewer", "operator"), ("collector",)),
        ("GET", "/api/v1/incident-workbench", ("viewer", "investigator"), ("collector",)),
        ("POST", "/api/v1/stream-slos", ("operator", "tenant_admin"), ("viewer", "investigator", "monitor_editor")),
        ("DELETE", "/api/v1/pathway-slos/slo-1", ("operator",), ("viewer",)),
        ("POST", "/api/v1/incident-workbench/inc-1/actions/preview", ("operator",), ("viewer", "investigator")),
        ("POST", "/api/v1/incident-workbench/inc-1/mutations", ("investigator", "operator"), ("viewer",)),
        ("GET", "/api/v1/platform/compatibility", ("viewer",), ("collector",)),
        ("GET", "/api/v1/monitor-coverage", ("viewer",), ("collector",)),
    ],
)
def test_runtime_allow_and_deny_by_role(method, path, allowed, denied):
    client = _client("development")
    kwargs = {"json": {}} if method in {"POST", "PATCH"} else {}
    for role in denied:
        response = _call(client, method, path, role, **kwargs)
        assert response.status_code == 403, (role, response.text)
    for role in allowed:
        response = _call(client, method, path, role, **kwargs)
        assert response.status_code not in {401, 403, 500}, (role, response.status_code, response.text)


def test_viewer_cannot_compare_across_tenants():
    client = _client("development")
    for root in ("streams", "stream-clusters", "consumer-groups"):
        response = _call(
            client,
            "POST",
            f"/api/v1/{root}/r1/compare?environment=prod",
            "viewer",
            headers={"X-DataObs-Tenant": "tenant-b"},
            json={"mode": "previous_window", "start": "2030-01-01T00:00:00Z", "end": "2030-01-02T00:00:00Z"},
        )
        assert response.status_code == 403
        assert "tenant_access_denied" in response.text


# --- compare / inspect never return 500 ----------------------------------------------------------------------------


class _FakeEs:
    es: Any = object()


def _stream_client(roles: frozenset[str], permissions: frozenset[Permission], monkeypatch) -> tuple[TestClient, list]:
    calls: list[tuple] = []

    def history(self, resource, resource_id, tenant, environment, **kwargs):
        calls.append((tenant, environment, resource_id))
        return []

    monkeypatch.setattr(stream_routes.StreamRepository, "history", history)
    principal = Principal(subject="u", issuer=ISS, principal_type="user", roles=roles, permissions=permissions)

    def require_auth(request: Request) -> None:
        request.state.principal = principal
        request.state.tenant_id = "tenant-a"
        request.state.environment = "prod"
        request.state.request_id = "req-1"

    app = FastAPI()
    app.include_router(create_stream_router(lambda: _FakeEs(), require_auth))
    return TestClient(app, raise_server_exceptions=False), calls


_BODY = {
    "mode": "previous_window",
    "start": datetime(2030, 1, 1, tzinfo=timezone.utc).isoformat(),
    "end": datetime(2030, 1, 2, tzinfo=timezone.utc).isoformat(),
}


@pytest.mark.parametrize("root", ["streams", "stream-clusters", "consumer-groups"])
def test_compare_scope_maps_to_streams_read_and_never_500s(root, monkeypatch):
    for roles, permissions, expected in (
        (frozenset({"viewer"}), frozenset({Permission.STREAMS_READ}), 200),
        (frozenset({"operator"}), frozenset({Permission.STREAMS_READ, Permission.STREAMS_EXECUTE}), 200),
        (frozenset({"platform_admin"}), frozenset(), 200),
        (frozenset({"collector"}), frozenset({Permission.COLLECTION_INGEST}), 403),
    ):
        client, calls = _stream_client(roles, permissions, monkeypatch)
        response = client.post(f"/api/v1/{root}/r1/compare", params={"environment": "prod"}, json=_BODY)
        assert response.status_code == expected, (roles, response.text)
        if expected == 200:
            # Reads are always scoped to the authenticated tenant and environment, never a caller-supplied one.
            assert calls and all(call[:2] == ("tenant-a", "prod") for call in calls)
        else:
            assert not calls


def test_compare_keeps_window_bound(monkeypatch):
    client, calls = _stream_client(frozenset({"viewer"}), frozenset({Permission.STREAMS_READ}), monkeypatch)
    body = {**_BODY, "end": datetime(2030, 3, 1, tzinfo=timezone.utc).isoformat()}
    response = client.post("/api/v1/streams/r1/compare", params={"environment": "prod"}, json=body)
    assert response.status_code == 422 and not calls


def test_inspect_is_403_never_500_for_every_role(monkeypatch):
    for roles, permissions in (
        (frozenset({"viewer"}), frozenset({Permission.STREAMS_READ})),
        (frozenset({"operator"}), frozenset({Permission.STREAMS_READ, Permission.STREAMS_EXECUTE})),
        (frozenset({"platform_admin"}), frozenset()),
        (frozenset({"collector"}), frozenset()),
    ):
        client, _ = _stream_client(roles, permissions, monkeypatch)
        response = client.post("/api/v1/streams/r1/inspect", params={"environment": "prod"})
        assert response.status_code == 403, response.text


# --- docs endpoints ------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("env", ["development", "test"])
def test_docs_unchanged_and_unauthenticated_in_development_and_test(env):
    client = TestClient(create_app(settings=_settings(env)))
    for path in ("/docs", "/redoc", "/docs/oauth2-redirect", "/openapi.json"):
        assert client.get(path).status_code == 200, path
    assert "/api/v1/auth/me" in client.get("/openapi.json").json()["paths"]


@pytest.mark.parametrize("env", ["poc", "production"])
def test_docs_disabled_and_openapi_authenticated_in_poc_and_production(env):
    client = _client(env)
    for path in ("/docs", "/redoc", "/docs/oauth2-redirect"):
        assert client.get(path).status_code == 404, path
    assert client.get("/openapi.json").status_code == 401
    assert client.get("/openapi.json", headers={"Authorization": f"Bearer {_TOKEN_UNKNOWN}"}).status_code == 401
    assert _call(client, "GET", "/openapi.json", "collector").status_code == 403
    for role in ("viewer", "operator", "tenant_admin", "platform_admin"):
        response = _call(client, "GET", "/openapi.json", role)
        assert response.status_code == 200, (role, response.text)
        assert "/api/v1/auth/me" in response.json()["paths"]
    # The generated offline document used by the Console build is unaffected.
    assert create_app(settings=_settings(env)).openapi()["paths"]

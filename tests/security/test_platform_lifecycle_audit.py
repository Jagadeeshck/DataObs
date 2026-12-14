"""SEC-AUDIT-001: platform tenant and release mutations emit scoped, durable security events (fail closed)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from services.security.audit_repository import SECURITY_ACTIONS
from src.api.app import create_app
from src.security.errors import SecurityError
from src.security.models import Principal, TenantAccess
from src.security.roles import permissions_for_roles

_TOKEN_PLATFORM = "platform"

PLATFORM_TENANT = "platform-no-tenant"
SHA = "a" * 40


class FakeAudit:
    def __init__(self) -> None:
        self.events: list = []
        self.fail = False

    def append(self, event) -> None:
        if self.fail:
            raise RuntimeError("audit store down")
        self.events.append(event)


class Authenticator:
    def authenticate(self, token):
        if token != "platform":
            raise SecurityError("token_missing", "An access token is required")
        roles = frozenset({"platform_admin"})
        return Principal(
            subject="sub-platform",
            issuer="https://idp.example.test/realms/dataobs",
            principal_type="user",
            roles=roles,
            permissions=permissions_for_roles(roles),
            tenant_access=frozenset({TenantAccess(PLATFORM_TENANT, frozenset())}),
        )


@pytest.fixture()
def env():
    app = create_app()
    app.state.audit_repository = FakeAudit()
    app.state.authenticator = Authenticator()
    return app, TestClient(app, raise_server_exceptions=False)


def call(client, method, path, request_id, *, headers=None, **kwargs):
    merged = {
        "Authorization": f"Bearer {_TOKEN_PLATFORM}",
        "X-DataObs-Tenant": PLATFORM_TENANT,
        "X-Request-ID": request_id,
        "Idempotency-Key": f"key-{request_id}",
        **(headers or {}),
    }
    return client.request(method, path, headers=merged, **kwargs)


def only_event(app, request_id):
    matches = [e for e in app.state.audit_repository.events if e.request_id == request_id]
    assert len(matches) == 1, [e.event_action for e in app.state.audit_repository.events]
    return matches[0]


def test_every_lifecycle_audit_action_is_a_declared_security_action():
    declared = {a for a in SECURITY_ACTIONS if a.startswith("platform_")}
    assert {
        "platform_environment_created",
        "platform_tenant_requested",
        "platform_tenant_transitioned",
        "platform_deployment_plan_created",
        "platform_promotion_validated",
    } <= declared


def test_tenant_and_release_mutations_emit_one_scoped_event_each(env):
    app, client = env
    created = call(
        client,
        "POST",
        "/api/v1/platform/environments",
        "req-env",
        json={"environment_id": "prod-env", "region": "eu-west-1", "desired_state": {"release": "a"}},
    )
    assert created.status_code == 201, created.text
    event = only_event(app, "req-env")
    assert (event.event_category, event.event_action, event.event_outcome) == (
        "tenant",
        "platform_environment_created",
        "success",
    )
    assert event.tenant_id == PLATFORM_TENANT and event.environment == "platform"

    tenant = call(
        client,
        "POST",
        "/api/v1/platform/tenants",
        "req-tenant",
        json={
            "tenant_id": "tenant-one",
            "requested_environment": "prod-env",
            "region_requirements": ["eu-west-1"],
            "initial_administrators": ["oidc:user:1"],
        },
    )
    assert tenant.status_code == 201, tenant.text
    assert only_event(app, "req-tenant").tenant_id == "tenant-one"

    moved = call(
        client, "POST", "/api/v1/platform/tenants/tenant-one/approve", "req-approve", headers={"If-Match": "1"}, json={}
    )
    assert moved.status_code == 200, moved.text
    approve_event = only_event(app, "req-approve")
    assert approve_event.event_action == "platform_tenant_transitioned" and approve_event.tenant_id == "tenant-one"

    plan = call(
        client,
        "POST",
        "/api/v1/platform/deployment-plans",
        "req-plan",
        json={"environment_id": "prod-env", "current": {"release": "a"}, "desired": {"release": "b"}},
    )
    assert plan.status_code == 201, plan.text
    assert only_event(app, "req-plan").event_category == "release"

    moved_plan = call(
        client,
        "POST",
        f"/api/v1/platform/deployment-plans/{plan.json()['plan_id']}/transition",
        "req-plan-move",
        json={"target_state": "validated"},
    )
    assert moved_plan.status_code == 200, moved_plan.text
    assert only_event(app, "req-plan-move").event_action == "platform_deployment_plan_transitioned"

    evidence = {k: True for k in ("signature_valid", "digests_match", "source_certified", "destination_supported")}
    evidence |= {k: True for k in ("migration_compatible", "backup_ready", "security_certified", "slo_healthy")}
    promotion = call(
        client,
        "POST",
        "/api/v1/platform/promotions",
        "req-promo",
        json={**evidence, "release_sha": SHA, "destination_class": "staging"},
    )
    assert promotion.status_code == 201, promotion.text
    assert only_event(app, "req-promo").event_category == "release"


def test_rejected_mutation_emits_no_event(env):
    app, client = env
    response = call(
        client, "POST", "/api/v1/platform/promotions", "req-bad", json={"release_sha": "main", "signature_valid": True}
    )
    assert response.status_code == 422
    assert not [e for e in app.state.audit_repository.events if e.request_id == "req-bad"]


def test_audit_store_failure_fails_closed_with_503(env):
    app, client = env
    app.state.audit_repository.fail = True
    response = call(
        client, "POST", "/api/v1/platform/environments", "req-down", json={"environment_id": "env-down", "region": "x"}
    )
    assert response.status_code == 503
    assert "audit_unavailable" in response.text
    assert len(app.state.security_audit_unpersisted) == 1


def test_platform_scoped_events_satisfy_the_elasticsearch_repository_validation(env):
    """The durable store refuses events without tenant and environment; platform scope must supply both."""
    from services.security.elasticsearch_audit_repository import ElasticsearchAuditRepository

    class Client:
        def __init__(self) -> None:
            self.documents: list = []

        def options(self, **_kwargs):
            return self

        def index(self, *, index, document, op_type):
            self.documents.append(document)

    app, client = env
    stub = Client()
    app.state.audit_repository = ElasticsearchAuditRepository(stub)
    response = call(
        client, "POST", "/api/v1/platform/environments", "req-es", json={"environment_id": "env-es", "region": "x"}
    )
    assert response.status_code == 201, response.text
    document = stub.documents[0]
    assert document["request_id"] == "req-es" and document["tenant_id"] == PLATFORM_TENANT
    assert document["environment"] == "platform"

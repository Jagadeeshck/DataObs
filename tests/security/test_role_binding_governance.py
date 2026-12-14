"""SEC-AUTHZ-002: last-administrator protection on PATCH as well as DELETE, and canonical roles only."""

from __future__ import annotations

import copy
from typing import Any

import pytest
from fastapi.testclient import TestClient

from services.security.elasticsearch_role_binding_repository import ElasticsearchRoleBindingRepository
from services.security.memory_role_binding_repository import InMemoryRoleBindingRepository
from services.security.role_binding_repository import LastAdministratorError, RoleBinding
from src.api.app import create_app
from src.security.errors import SecurityError
from src.security.models import Principal, TenantAccess
from src.security.roles import ROLE_PERMISSIONS, permissions_for_roles

_TOKEN_ADMIN = "admin"
_TOKEN_PLATFORM = "platform"

ISS = "https://idp.example.test/realms/dataobs"


def admin_binding(name: str, **kw: Any) -> RoleBinding:
    return RoleBinding.new(
        issuer=ISS,
        principal_type="user",
        principal_id=name,
        tenant_id="t1",
        environments=kw.pop("environments", ["prod"]),
        roles=kw.pop("roles", ["platform_admin"]),
        actor="bootstrap",
    )


# --- repositories ----------------------------------------------------------------------------------------------------
CHANGES = {
    "demote": {"roles": ["viewer"]},
    "disable": {"active": False},
    "rescope": {"environments": []},
}


@pytest.mark.parametrize("change", sorted(CHANGES))
def test_memory_repository_refuses_each_way_of_removing_the_last_admin(change: str) -> None:
    repo = InMemoryRoleBindingRepository()
    only = repo.create(admin_binding("a"))
    with pytest.raises(LastAdministratorError):
        repo.update(only.binding_id, "t1", if_match=only.etag, actor="x", **CHANGES[change])
    assert repo.get(only.binding_id).active and "platform_admin" in repo.get(only.binding_id).roles


@pytest.mark.parametrize("change", sorted(CHANGES))
def test_memory_repository_allows_removal_while_another_admin_remains(change: str) -> None:
    repo = InMemoryRoleBindingRepository()
    first, second = repo.create(admin_binding("a")), repo.create(admin_binding("b"))
    repo.update(first.binding_id, "t1", if_match=first.etag, actor="x", **CHANGES[change])
    with pytest.raises(LastAdministratorError):
        repo.update(second.binding_id, "t1", if_match=second.etag, actor="x", **CHANGES[change])


def test_non_admin_bindings_are_unaffected() -> None:
    repo = InMemoryRoleBindingRepository()
    viewer = repo.create(admin_binding("v", roles=["viewer"]))
    assert repo.update(viewer.binding_id, "t1", if_match=viewer.etag, actor="x", active=False).active is False


class FakeEs:
    """Index client with the compare-and-set update script semantics the repository relies on."""

    def __init__(self) -> None:
        self.docs: dict[str, dict] = {}
        self.before_count_after_update = None

    def create(self, *, index, id, document, **_kw):
        self.docs[id] = copy.deepcopy(document)

    def get(self, *, index, id, **_kw):
        return {"_source": copy.deepcopy(self.docs[id])}

    def update(self, *, index, id, script, **_kw):
        params = script["params"]
        if self.docs[id]["etag"] != params["expected"]:
            return {"result": "noop"}
        self.docs[id] = copy.deepcopy(params["doc"])
        if self.before_count_after_update:
            hook, self.before_count_after_update = self.before_count_after_update, None
            hook()
        return {"result": "updated"}

    def count(self, *, index, query, **_kw):
        return {
            "count": sum(
                d["active"] and "platform_admin" in d["roles"] and bool(d["environments"]) for d in self.docs.values()
            )
        }


def es_repo(*names: str) -> tuple[ElasticsearchRoleBindingRepository, FakeEs, list[RoleBinding]]:
    client = FakeEs()
    repo = ElasticsearchRoleBindingRepository(client)
    return repo, client, [repo.create(admin_binding(n)) for n in names]


@pytest.mark.parametrize("change", sorted(CHANGES))
def test_elasticsearch_repository_refuses_each_way_of_removing_the_last_admin(change: str) -> None:
    repo, client, (only,) = es_repo("a")
    with pytest.raises(LastAdministratorError):
        repo.update(only.binding_id, "t1", if_match=only.etag, actor="x", **CHANGES[change])
    assert client.docs[only.binding_id]["active"] is True


def test_elasticsearch_concurrent_demotions_never_leave_zero_administrators() -> None:
    repo, client, (first, second) = es_repo("a", "b")

    def other_writer_demotes_second() -> None:  # commits between this writer's pre-check and post-check
        client.docs[second.binding_id]["roles"] = ["viewer"]

    client.before_count_after_update = other_writer_demotes_second
    with pytest.raises(LastAdministratorError):
        repo.update(first.binding_id, "t1", if_match=first.etag, actor="x", roles=["viewer"])
    assert client.docs[first.binding_id]["roles"] == ["platform_admin"], "the losing writer must be rolled back"
    assert repo.count_active_platform_administrators() == 1


# --- API -------------------------------------------------------------------------------------------------------------
class Authenticator:
    def authenticate(self, token):
        if token != "admin":
            raise SecurityError("token_missing", "An access token is required")
        roles = frozenset({"tenant_admin"})
        return Principal(
            subject="sub-admin",
            issuer=ISS,
            principal_type="user",
            roles=roles,
            permissions=permissions_for_roles(roles),
            tenant_access=frozenset({TenantAccess("t1", frozenset({"prod"}))}),
        )


@pytest.fixture()
def api():
    app = create_app()
    app.state.authenticator = Authenticator()
    app.state.audit_repository = None
    return app, TestClient(app, raise_server_exceptions=False)


def headers(**extra: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {_TOKEN_ADMIN}",
        "X-DataObs-Tenant": "t1",
        "X-DataObs-Environment": "prod",
        **extra,
    }


def seed_admin(app, name: str = "root") -> RoleBinding:
    return app.state.role_binding_repository.create(admin_binding(name))


def test_patch_cannot_demote_disable_or_rescope_the_last_admin(api) -> None:
    app, client = api
    only = seed_admin(app)
    for body in ({"roles": ["viewer"]}, {"active": False}, {"environments": []}):
        response = client.patch(
            f"/api/v1/iam/role-bindings/{only.binding_id}", json=body, headers=headers(**{"If-Match": only.etag})
        )
        assert response.status_code == 409, response.text
        assert "last_administrator" in response.text
    assert app.state.role_binding_repository.get(only.binding_id).active


def test_delete_still_refuses_the_last_admin(api) -> None:
    app, client = api
    only = seed_admin(app)
    response = client.delete(f"/api/v1/iam/role-bindings/{only.binding_id}", headers=headers(**{"If-Match": only.etag}))
    assert response.status_code == 409 and "last_administrator" in response.text


def test_patch_may_demote_an_admin_when_another_remains(api) -> None:
    app, client = api
    first, _second = seed_admin(app, "a"), seed_admin(app, "b")
    response = client.patch(
        f"/api/v1/iam/role-bindings/{first.binding_id}",
        json={"roles": ["viewer"]},
        headers=headers(**{"If-Match": first.etag}),
    )
    assert response.status_code == 200, response.text


def test_unknown_roles_are_rejected_on_create_and_patch(api) -> None:
    app, client = api
    body = {
        "issuer": ISS,
        "principal_type": "user",
        "principal_id": "someone",
        "tenant_id": "t1",
        "environments": ["prod"],
        "roles": ["viewer", "super_user"],
    }
    created = client.post("/api/v1/iam/role-bindings", json=body, headers=headers(**{"Idempotency-Key": "k1"}))
    assert created.status_code == 422 and "unknown_role" in created.text
    ok = client.post(
        "/api/v1/iam/role-bindings", json={**body, "roles": ["viewer"]}, headers=headers(**{"Idempotency-Key": "k2"})
    )
    assert ok.status_code == 201, ok.text
    patched = client.patch(
        f"/api/v1/iam/role-bindings/{ok.json()['binding_id']}",
        json={"roles": ["root"]},
        headers=headers(**{"If-Match": ok.json()["etag"]}),
    )
    assert patched.status_code == 422 and "unknown_role" in patched.text


def test_every_canonical_role_is_still_accepted(api) -> None:
    _app, client = api
    for index, role in enumerate(sorted(set(ROLE_PERMISSIONS) - {"platform_admin"})):
        response = client.post(
            "/api/v1/iam/role-bindings",
            json={
                "issuer": ISS,
                "principal_type": "user",
                "principal_id": f"user-{index}",
                "tenant_id": "t1",
                "environments": ["prod"],
                "roles": [role],
            },
            headers=headers(**{"Idempotency-Key": f"canon-{index}"}),
        )
        assert response.status_code in (201, 403), response.text  # 403: privileged roles need a grant, not unknown_role
        assert "unknown_role" not in response.text


# --- durable audit for a platform administrator with no environments (found by the local platform trial) -----------
PLATFORM_TENANT = "platform-no-tenant"


class PlatformAuthenticator:
    def authenticate(self, token):
        if token != "platform":
            raise SecurityError("token_missing", "An access token is required")
        roles = frozenset({"platform_admin"})
        return Principal(
            subject="sub-platform",
            issuer=ISS,
            principal_type="user",
            roles=roles,
            permissions=permissions_for_roles(roles),
            tenant_access=frozenset({TenantAccess(PLATFORM_TENANT, frozenset())}),
        )


@pytest.fixture()
def durable():
    from unittest.mock import Mock

    from services.security.elasticsearch_audit_repository import ElasticsearchAuditRepository

    es = Mock()
    app = create_app()
    app.state.authenticator = PlatformAuthenticator()
    app.state.audit_repository = ElasticsearchAuditRepository(es)
    return app, TestClient(app, raise_server_exceptions=False), es.options.return_value.index


def platform_admin_binding(name: str) -> RoleBinding:
    return RoleBinding.new(
        issuer=ISS,
        principal_type="user",
        principal_id=name,
        tenant_id=PLATFORM_TENANT,
        environments=["production"],
        roles=["platform_admin"],
        actor="bootstrap",
    )


def indexed(index_mock) -> list[dict]:
    return [call.kwargs["document"] for call in index_mock.call_args_list]


def test_platform_admin_demotion_is_durably_audited_in_the_platform_scope(durable) -> None:
    app, client, index = durable
    repo = app.state.role_binding_repository
    first, _second = repo.create(platform_admin_binding("a")), repo.create(platform_admin_binding("b"))
    response = client.patch(
        f"/api/v1/iam/role-bindings/{first.binding_id}",
        json={"roles": ["viewer"]},
        headers={
            "Authorization": f"Bearer {_TOKEN_PLATFORM}",
            "X-DataObs-Tenant": PLATFORM_TENANT,
            "If-Match": first.etag,
        },
    )
    assert response.status_code == 200, response.text
    events = [d for d in indexed(index) if d["event_action"] == "role_binding_updated"]
    assert len(events) == 1
    assert events[0]["tenant_id"] == PLATFORM_TENANT and events[0]["environment"] == "platform"
    assert app.state.security_audit_write_failures == 0


def test_platform_admin_last_admin_refusal_is_durably_audited(durable) -> None:
    app, client, index = durable
    only = app.state.role_binding_repository.create(platform_admin_binding("only"))
    response = client.delete(
        f"/api/v1/iam/role-bindings/{only.binding_id}",
        headers={
            "Authorization": f"Bearer {_TOKEN_PLATFORM}",
            "X-DataObs-Tenant": PLATFORM_TENANT,
            "If-Match": only.etag,
        },
    )
    assert response.status_code == 409 and "last_administrator" in response.text
    actions = [d["event_action"] for d in indexed(index)]
    assert "last_administrator_protection_triggered" in actions
    assert app.state.security_audit_write_failures == 0


def test_an_unscoped_event_is_still_refused_by_the_durable_repository() -> None:
    from unittest.mock import Mock

    from services.security.audit_repository import AuditEvent, AuditEventInvalid
    from services.security.elasticsearch_audit_repository import ElasticsearchAuditRepository

    with pytest.raises(AuditEventInvalid):
        ElasticsearchAuditRepository(Mock()).append(
            AuditEvent("role_binding_updated", "success", "binding_updated", "r1", tenant_id=PLATFORM_TENANT)
        )


class _AuditClient:
    """Elasticsearch client double for the real audit repository: records the documents it would index."""

    def __init__(self) -> None:
        self.documents: list[dict[str, Any]] = []

    def options(self, **_kw: Any) -> "_AuditClient":
        return self

    def index(self, *, index: str, document: dict[str, Any], op_type: str) -> None:
        self.documents.append(document)


class PlatformAdminAuthenticator:
    """A platform administrator token like the certification realm's: no environment in its access claim."""

    def authenticate(self, token):
        roles = frozenset({"platform_admin"})
        return Principal(
            subject="sub-platform-admin",
            issuer=ISS,
            principal_type="user",
            roles=roles,
            permissions=permissions_for_roles(roles),
            tenant_access=frozenset({TenantAccess("t1", frozenset())}),
        )


def test_platform_admin_role_binding_mutations_are_durably_audited_without_an_environment() -> None:
    """Live iam-governance regression: the real audit repository refuses an event with no environment, which turned a
    committed demotion into 503 audit_unavailable. Platform-scoped events are recorded as environment "platform"."""
    from services.security.elasticsearch_audit_repository import ElasticsearchAuditRepository

    app = create_app()
    app.state.authenticator = PlatformAdminAuthenticator()
    client = _AuditClient()
    app.state.audit_repository = ElasticsearchAuditRepository(client)
    http = TestClient(app, raise_server_exceptions=False)
    first, second = seed_admin(app, "a"), seed_admin(app, "b")
    auth = {"Authorization": f"Bearer {_TOKEN_PLATFORM}", "X-DataObs-Tenant": "t1"}
    demoted = http.patch(
        f"/api/v1/iam/role-bindings/{second.binding_id}",
        json={"roles": ["viewer"]},
        headers={**auth, "If-Match": second.etag},
    )
    assert demoted.status_code == 200, demoted.text
    refused = http.delete(f"/api/v1/iam/role-bindings/{first.binding_id}", headers={**auth, "If-Match": first.etag})
    assert refused.status_code == 409 and "last_administrator" in refused.text
    by_action = {d["event_action"]: d for d in client.documents}
    assert {"role_binding_updated", "last_administrator_protection_triggered"} <= set(by_action)
    assert by_action["role_binding_updated"]["environment"] == "platform"
    assert app.state.security_audit_write_failures == 0
    assert not app.state.security_audit_unpersisted

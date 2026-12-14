"""Unit proof that the route-authz live sweep (SEC-AUTHZ-001) passes for a correct API and fails for each defect."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from scripts.platform_certification import live_checks as lc
from src.security.route_policy import PUBLIC_ROUTES, permission_for_route

ROOT = Path(__file__).resolve().parents[2]
SECRET = "no-role-secret-value-123"
PROTECTED = [
    ("GET", "/api/v1/streams"),
    ("POST", "/api/v1/stream-slos"),
    ("DELETE", "/api/v1/stream-slos/{slo_id}"),
    ("GET", "/api/v1/incident-workbench/{incident_id}"),
    ("GET", "/api/v1/auth/me"),
]
PUBLIC = [("GET", "/livez"), ("GET", "/api/v1/auth/config")]


def document(operations: list[tuple[str, str]]) -> dict[str, Any]:
    paths: dict[str, Any] = {}
    for method, template in operations:
        paths.setdefault(template, {})[method.lower()] = {}
    return {"paths": paths}


class FakeOidc:
    def __init__(self, issuer: str, context: Any, **_kw: Any) -> None:
        pass

    def login(self, username: str, password: str) -> str:
        return f"fake-token-for-{username}"


class FakeApi:
    """API double. ``defect`` models one product defect so the sweep can be shown to fail."""

    def __init__(self, operations: list[tuple[str, str]] | None = None, defect: str = "") -> None:
        self.operations = operations if operations is not None else PROTECTED + PUBLIC
        self.defect = defect
        self.calls: list[tuple[str, str, str | None, bytes | None]] = []

    def __call__(
        self,
        env_api: str,
        path: str,
        token: str | None = None,
        *,
        method: str = "GET",
        raw: bytes | None = None,
        **_kw: Any,
    ) -> tuple[int, str]:
        self.calls.append((method, path, token, raw))

        def err(status: int, code: str) -> tuple[int, str]:
            return status, json.dumps({"detail": {"code": code}})

        if path == "/openapi.json":
            return 200, json.dumps(document(self.operations))
        if (method, path) in PUBLIC_ROUTES:
            return 200, "{}"
        if path == "/api/v1/auth/me":
            if token is None:
                return err(401, "token_missing")
            if token.endswith("platform-admin"):
                return 200, json.dumps({"permissions": [p.value for p in lc_permissions()]})
            return err(403, "permission_denied")
        template = next((t for m, t in self.operations if m == method and lc.concrete_path(t) == path), None)
        if template is None:
            return err(404, "not_found")
        if token is None:
            return (200, "{}") if self.defect == "open_without_token" else err(401, "token_missing")
        try:
            permission_for_route(method, template)
        except LookupError:
            return err(403, "permission_policy_missing")
        if token.endswith("platform-admin"):
            if self.defect == "policy_missing" and template == "/api/v1/stream-slos/{slo_id}":
                return err(403, "permission_policy_missing")
            if self.defect == "admin_denied" and method == "GET":
                return err(403, "permission_denied")
            if self.defect == "admin_unauthenticated":
                return err(401, "token_invalid")
            return (422, "{}") if raw else (404, "{}")
        if self.defect == "role_less_allowed" and template == "/api/v1/streams":
            return 200, "{}"
        if self.defect == "role_less_wrong_code" and template == "/api/v1/streams":
            return err(403, "forbidden")
        return err(403, "permission_denied")


def lc_permissions() -> list[Any]:
    from src.security.permissions import Permission

    return list(Permission)


def env(tmp_path: Path) -> dict[str, Any]:
    return {
        "ca_file": tmp_path / "ca.crt",
        "issuer": "https://kc.test/realms/dataobs",
        "users": {"platform-admin": "pw-admin-123456"},
        "no_role_password": SECRET,
    }


def run(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, api: FakeApi, **env_changes: Any) -> lc.Recorder:
    monkeypatch.setattr(lc, "run_context", lambda ca: None)
    monkeypatch.setattr(lc, "OidcClient", FakeOidc)
    monkeypatch.setattr(lc, "api", api)
    rec = lc.Recorder([SECRET])
    lc.phase_route_authz({**env(tmp_path), **env_changes}, "http://api", rec)
    return rec


def failed(rec: lc.Recorder) -> list[str]:
    return [name for state, name, _ in rec.lines if state == "fail"]


def test_correct_api_passes_every_check(monkeypatch, tmp_path) -> None:
    api = FakeApi()
    rec = run(monkeypatch, tmp_path, api)
    assert rec.failed == 0, rec.lines
    assert len(rec.lines) == 8
    # Every protected operation is probed three ways; the permitted probe of a body-bearing method sends malformed JSON.
    permitted = [c for c in api.calls if c[2] == "fake-token-for-platform-admin" and c[1] != "/openapi.json"]
    assert {c[3] for c in permitted if c[0] == "POST"} == {b"{"}
    assert all(c[3] is None for c in permitted if c[0] in {"GET", "DELETE"})


@pytest.mark.parametrize(
    "defect,check",
    [
        ("open_without_token", "no token"),
        ("role_less_allowed", "role-less token: every"),
        ("role_less_wrong_code", "role-less token: every"),
        ("policy_missing", "permitted token"),
        ("admin_denied", "permitted token"),
        ("admin_unauthenticated", "permitted token"),
    ],
)
def test_negative_control_each_defect_fails_the_matching_check(monkeypatch, tmp_path, defect, check) -> None:
    rec = run(monkeypatch, tmp_path, FakeApi(defect=defect))
    names = failed(rec)
    assert any(check in n for n in names), (defect, rec.lines)
    assert rec.failed >= 1


def test_an_operation_without_a_policy_permission_fails_the_policy_check(monkeypatch, tmp_path) -> None:
    ops = PROTECTED + PUBLIC + [("GET", "/api/v1/unclassified-route")]
    rec = run(monkeypatch, tmp_path, FakeApi(operations=ops))
    assert any("policy permission" in n for n in failed(rec))
    # The unclassified route is also refused for the permitted token, as the live API would answer permission_policy_missing.
    assert any("permitted token" in n for n in failed(rec))


def test_public_route_that_requires_a_token_fails(monkeypatch, tmp_path) -> None:
    api = FakeApi()
    original = api.__call__

    def closed(env_api: str, path: str, token: str | None = None, **kw: Any) -> tuple[int, str]:
        if path == "/livez" and token is None:
            return 401, json.dumps({"detail": {"code": "token_missing"}})
        return original(env_api, path, token, **kw)

    rec = run(monkeypatch, tmp_path, closed)  # type: ignore[arg-type]
    assert any("public" in n for n in failed(rec))


def test_missing_role_less_user_fails_closed(monkeypatch, tmp_path) -> None:
    rec = run(monkeypatch, tmp_path, FakeApi(), no_role_password=None)
    assert failed(rec) == ["tokens obtained for the route sweep"]


def test_role_less_token_that_holds_a_permission_fails_the_control(monkeypatch, tmp_path) -> None:
    api = FakeApi()
    original = api.__call__

    def bare_is_admin(env_api: str, path: str, token: str | None = None, **kw: Any) -> tuple[int, str]:
        return original(env_api, path, "fake-token-for-platform-admin" if token else token, **kw)

    rec = run(monkeypatch, tmp_path, bare_is_admin)  # type: ignore[arg-type]
    assert any("role-less token authenticates" in n for n in failed(rec))
    assert len(rec.lines) == 2  # stops after the failed control; nothing else is claimed


def test_empty_openapi_document_fails_closed(monkeypatch, tmp_path) -> None:
    rec = run(monkeypatch, tmp_path, FakeApi(operations=[]))
    assert any("OpenAPI" in n for n in failed(rec))


def test_openapi_operations_lists_every_method_once() -> None:
    doc = {"paths": {"/a/{x}": {"get": {}, "post": {}, "parameters": []}, "/b": {"delete": {}}}}
    assert lc.openapi_operations(doc) == [("DELETE", "/b"), ("GET", "/a/{x}"), ("POST", "/a/{x}")]
    assert lc.concrete_path("/a/{x}/b/{y}") == "/a/cert-probe/b/cert-probe"


def test_no_credential_or_token_reaches_the_recorded_output(monkeypatch, tmp_path) -> None:
    rec = run(monkeypatch, tmp_path, FakeApi(defect="policy_missing"))
    text = json.dumps(rec.lines)
    assert SECRET not in text and "fake-token-for" not in text


def test_phase_is_wired_in_cli_workflow_and_shell() -> None:
    shell = (ROOT / "scripts/platform_certification/live_phase.sh").read_text()
    workflow = (ROOT / ".github/workflows/team-0-first-supported-platform-release-v1.yml").read_text()
    assert "live_phase.sh route-authz" in workflow and "route-authz" in shell.split('case "$phase" in')[1].split(")")[0]
    users = (ROOT / "scripts/platform_certification/start_keycloak.sh").read_text()
    assert "TENANT_B_APPROVER NO_ROLE" in users


def test_realm_has_a_role_less_user_with_required_claims() -> None:
    from scripts.platform_certification import render

    values = {"CONSOLE_ORIGIN": "https://c.invalid", "SIGNING_KEY": "k", "SIGNING_CERT": "c"}
    template = (ROOT / "tests/platform/keycloak-realm.json.tmpl").read_text()
    for name in set(__import__("re").findall(r"@@([A-Z0-9_]+)@@", template)) - set(values):
        values[name] = "x-placeholder"
    realm = json.loads(render.render_template(template, values))
    user = next(u for u in realm["users"] if u["username"] == lc.NO_ROLE_USER)
    assert user["groups"] == [] and user["enabled"] and user["emailVerified"]
    assert json.loads(user["attributes"]["dataobs_access"][0]) == {
        "tenant_id": "tenant-c",
        "environments": ["production"],
    }
    assert user["credentials"][0]["value"] == "x-placeholder"
    assert len(realm["clients"]) >= 1 and realm["clientScopes"]


def test_openapi_templates_map_back_to_path_converter_policy_keys() -> None:
    """Live route-authz regression: OpenAPI publishes ``{asset_id:path}`` as ``{asset_id}``."""
    published = "/api/data-observability/assets/{asset_id}/health"
    runtime = lc.runtime_template("GET", published)
    assert runtime == "/api/data-observability/assets/{asset_id:path}/health"
    assert permission_for_route("GET", runtime) is not None
    assert lc.runtime_template("POST", published) == published  # method-specific, never a cross-method match
    assert lc.runtime_template("GET", "/api/v1/streams") == "/api/v1/streams"


def test_realm_has_a_tenant_a_workflow_approver_for_remediation() -> None:
    from scripts.platform_certification import render
    from src.security.permissions import Permission
    from src.security.roles import permissions_for_roles

    values = {"CONSOLE_ORIGIN": "https://c.invalid", "SIGNING_KEY": "k", "SIGNING_CERT": "c"}
    template = (ROOT / "tests/platform/keycloak-realm.json.tmpl").read_text()
    for name in set(__import__("re").findall(r"@@([A-Z0-9_]+)@@", template)) - set(values):
        values[name] = "x-placeholder"
    realm = json.loads(render.render_template(template, values))
    user = next(u for u in realm["users"] if u["username"] == lc.REMEDIATION_APPROVER)
    roles = {r for g in user["groups"] for r in render.GROUP_ROLE_MAPPINGS[g]}
    granted = permissions_for_roles(roles)
    assert Permission.WORKFLOWS_APPROVE in granted
    assert Permission.BREAK_GLASS_APPROVE not in granted and Permission.WORKFLOWS_EXECUTE not in granted
    assert json.loads(user["attributes"]["dataobs_access"][0])["tenant_id"] == "tenant-a"
    assert "WORKFLOW_APPROVER" in (ROOT / "scripts/platform_certification/start_keycloak.sh").read_text()

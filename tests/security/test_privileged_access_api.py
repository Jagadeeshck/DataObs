"""API proof for the privileged-access lifecycle (SEC-PRIV-001/002): every transition and denial."""

from __future__ import annotations

import threading
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

import src.api.app as app_module
import src.api.privileged_access_routes as routes_module
import src.security.privileged_access as library_module
from services.security.privileged_access_repository import GrantConflict
from src.api.app import create_app
from src.security.errors import SecurityError
from src.security.models import Principal, TenantAccess
from src.security.permissions import Permission
from src.security.privileged_access import BreakGlassGrant
from src.security.roles import permissions_for_roles

ISS = "https://idp.example.test/realms/dataobs"
LOA2 = "urn:dataobs:loa:2"
BASE_URL = "/api/v1/iam/break-glass/requests"
ROLE_URL = "/api/v1/iam/privileged-access/requests"
START = datetime(2030, 1, 1, 12, 0, tzinfo=timezone.utc)


class Clock:
    def __init__(self) -> None:
        self.now = START

    def __call__(self) -> datetime:
        return self.now


class FakeAudit:
    def __init__(self) -> None:
        self.events: list = []
        self.fail = False

    def append(self, event) -> None:
        if self.fail:
            raise RuntimeError("audit store down")
        self.events.append(event)

    def actions(self, action: str) -> list:
        return [e for e in self.events if e.event_action == action]


class FakeAuthenticator:
    """Maps bearer names to principals; auth_time is relative to the controlled clock."""

    def __init__(self, clock: Clock) -> None:
        self.clock = clock
        self.table: dict[str, dict] = {}

    def add(self, name: str, **kwargs) -> None:
        self.table[name] = kwargs

    def authenticate(self, token):
        if token not in self.table:
            raise SecurityError("token_missing", "Bearer access token is required")
        spec = dict(self.table[token])
        age = spec.pop("auth_age", 30)
        tenant = spec.pop("tenant", "t1")
        envs = spec.pop("envs", frozenset({"prod", "staging"}))
        roles = frozenset(spec.pop("roles", ()))
        extra = frozenset(spec.pop("extra_permissions", ()))
        explicit = spec.pop("permissions", None)
        permissions = frozenset(explicit) if explicit is not None else permissions_for_roles(roles)
        if "auth_time" in spec:
            auth_time = spec.pop("auth_time")
        else:
            auth_time = None if age is None else self.clock.now - timedelta(seconds=age)
        return Principal(
            subject=spec.pop("subject", name_to_subject(token)),
            issuer=spec.pop("issuer", ISS),
            principal_type=spec.pop("principal_type", "user"),
            roles=roles,
            permissions=permissions | extra | {Permission.AUTH_READ},
            tenant_access=frozenset({TenantAccess(tenant, frozenset(envs))}),
            authentication_time=auth_time,
            acr=spec.pop("acr", LOA2),
            amr=frozenset(spec.pop("amr", ())),
            is_service=spec.pop("is_service", False),
        )


def name_to_subject(token: str) -> str:
    return f"sub-{token}"


BREAK_GLASS_REQUESTER = frozenset(
    {Permission.BREAK_GLASS_REQUEST, Permission.BREAK_GLASS_ACTIVATE, Permission.IAM_READ, Permission.AUTH_READ}
)


class Env:
    def __init__(self, monkeypatch) -> None:
        self.clock = Clock()
        for module in (app_module, routes_module, library_module):
            monkeypatch.setattr(module, "utcnow", self.clock)
        self.app = create_app()
        self.audit = FakeAudit()
        self.app.state.audit_repository = self.audit
        self.auth = FakeAuthenticator(self.clock)
        self.app.state.authenticator = self.auth
        self.client = TestClient(self.app, raise_server_exceptions=False)
        self.repo = self.app.state.privileged_access_repository
        # Requesters hold request/activate but NOT the elevatable permissions, so elevation is observable.
        for name in ("alice", "alice-weak", "alice-stale", "alice-noauth", "alice-amr"):
            self.auth.add(name, permissions=BREAK_GLASS_REQUESTER)
        self.auth.add("alice-weak", permissions=BREAK_GLASS_REQUESTER, acr="urn:dataobs:loa:1")
        self.auth.add("alice-stale", permissions=BREAK_GLASS_REQUESTER, auth_age=3600)
        self.auth.add("alice-noauth", permissions=BREAK_GLASS_REQUESTER, auth_age=None)
        self.auth.add("alice-noacr", permissions=BREAK_GLASS_REQUESTER, acr=None)
        # Approvers hold ONLY the role: read access to requests comes from break_glass:approve on GET.
        for name in ("approver1", "approver2", "approver3"):
            self.auth.add(name, roles={"privileged_access_approver"})
        self.auth.add("approver-weak", roles={"privileged_access_approver"}, acr="urn:dataobs:loa:1")
        self.auth.add("approver-stale", roles={"privileged_access_approver"}, auth_age=3600)
        self.auth.add("approver-t2", roles={"privileged_access_approver"}, tenant="t2", envs={"prod"})
        self.auth.add("alice-t2", permissions=BREAK_GLASS_REQUESTER, tenant="t2", envs={"prod"})
        self.auth.add("peer-admin", roles={"tenant_admin"})
        self.auth.add("svc", is_service=True, permissions=BREAK_GLASS_REQUESTER)
        self.auth.add("bob", permissions=BREAK_GLASS_REQUESTER)

    def call(self, method, path, who, *, env="prod", tenant="t1", headers=None, **kwargs):
        merged = {
            "Authorization": f"Bearer {who}",
            "X-DataObs-Tenant": tenant,
            "X-DataObs-Environment": env,
            "X-Request-ID": f"req-{method}-{who}".lower(),
        }
        merged.update(headers or {})
        return self.client.request(method, path, headers=merged, **kwargs)

    def body(self, **overrides):
        value = {
            "permissions": ["iam:write"],
            "justification": "Restore administrative access during IdP outage",
            "change_reference": "INC-1001",
            "duration_minutes": 60,
        }
        value.update(overrides)
        return value

    def create(self, who="alice", *, url=BASE_URL, key="k1", **kwargs):
        body = self.body(**kwargs.pop("body", {}))
        return self.call(
            "POST", url, who, headers={"Idempotency-Key": key, **kwargs.pop("headers", {})}, json=body, **kwargs
        )

    def verb(self, grant, verb, who, *, url=BASE_URL, etag=None, **kwargs):
        headers = {"If-Match": etag if etag is not None else grant["etag"]}
        return self.call("POST", f"{url}/{grant['grant_id']}/{verb}", who, headers=headers, **kwargs)

    def current(self, grant_id, who="approver1", url=BASE_URL):
        return self.call("GET", f"{url}/{grant_id}", who).json()

    def approved(self, who="alice", approvers=("approver1",), *, url=BASE_URL, **kwargs):
        grant = self.create(who, url=url, **kwargs).json()
        for approver in approvers:
            response = self.verb(grant, "approve", approver, url=url)
            assert response.status_code == 200, response.text
            grant = response.json()
        return grant

    def active(self, who="alice", *, url=BASE_URL, **kwargs):
        grant = self.approved(who, url=url, **kwargs)
        response = self.verb(grant, "activate", who, url=url)
        assert response.status_code == 200, response.text
        return response.json()


@pytest.fixture()
def env(monkeypatch):
    return Env(monkeypatch)


def error_code(response):
    return response.json()["error"]["code"]


def reason(response):
    return response.json()["error"]["details"]["reason"]


def binding_payload(**overrides):
    value = {
        "issuer": ISS,
        "principal_type": "user",
        "principal_id": "someone",
        "tenant_id": "t1",
        "environments": ["prod"],
        "roles": ["viewer"],
    }
    value.update(overrides)
    return value


# ---------------------------------------------------------------------------------------------- request
def test_create_persists_scoped_audited_request_without_leaking_justification(env):
    response = env.create()
    assert response.status_code == 201, response.text
    grant = response.json()
    assert grant["state"] == "requested" and grant["kind"] == "break_glass"
    assert (grant["tenant_id"], grant["environment"]) == ("t1", "prod")
    assert response.headers["ETag"] == grant["etag"]
    assert response.headers["Cache-Control"] == "no-store"
    event = env.audit.actions("privileged_access_requested")[0]
    assert (event.tenant_id, event.environment) == ("t1", "prod")
    assert event.request_id == "req-post-alice"
    assert (event.grant_id, event.grant_kind, event.to_state) == (grant["grant_id"], "break_glass", "requested")
    assert "outage" not in str(event.document())


def test_create_is_idempotent_and_conflicts_on_changed_content(env):
    first = env.create()
    again = env.create()
    assert (first.status_code, again.status_code) == (201, 200)
    assert first.json()["grant_id"] == again.json()["grant_id"]
    assert len(env.audit.actions("privileged_access_requested")) == 1
    changed = env.create(body={"justification": "A different justification text"})
    assert changed.status_code == 409 and error_code(changed) == "idempotency_conflict"


def test_create_requires_bounded_idempotency_key_and_if_match(env):
    assert env.call("POST", BASE_URL, "alice", json=env.body()).status_code == 400
    assert env.create(key="k" * 129).status_code == 400
    grant = env.create().json()
    no_header = env.call("POST", f"{BASE_URL}/{grant['grant_id']}/approve", "approver1")
    assert no_header.status_code == 428 and error_code(no_header) == "if_match_required"


@pytest.mark.parametrize(
    "overrides,code",
    [
        ({"permissions": ["credentials:approve"]}, "permission_not_eligible"),
        ({"permissions": ["not:a-permission"]}, "permission_not_eligible"),
        ({"permissions": []}, "permission_not_eligible"),
        ({"roles": ["tenant_admin"]}, "permission_not_eligible"),
        ({"duration_minutes": 121}, "duration_out_of_bounds"),
        ({"justification": "n/a"}, "justification_invalid"),
        ({"change_reference": "bad ref!"}, "change_reference_invalid"),
        ({"starts_at": (START + timedelta(hours=25)).isoformat()}, "start_out_of_bounds"),
        ({"starts_at": (START - timedelta(minutes=5)).isoformat()}, "start_out_of_bounds"),
        ({"starts_at": "2030-01-01T12:00:00"}, "start_out_of_bounds"),
    ],
)
def test_create_rejects_out_of_bounds_requests(env, overrides, code):
    response = env.create(body=overrides)
    assert response.status_code == 422, response.text
    assert error_code(response) == code


def test_create_rejects_unknown_fields_and_body_scope_cannot_override_context(env):
    response = env.create(body={"tenant_id": "t2", "environment": "staging"})
    assert response.status_code == 422
    assert env.repo.list("t2")[0] == []


def test_privileged_role_kind_bounds_and_two_approvers_for_platform_admin(env):
    too_long = env.create(url=ROLE_URL, body={"permissions": [], "roles": ["tenant_admin"], "duration_minutes": 481})
    assert too_long.status_code == 422 and error_code(too_long) == "duration_out_of_bounds"
    wrong = env.create(url=ROLE_URL, body={"permissions": ["iam:write"], "roles": ["tenant_admin"]})
    assert wrong.status_code == 422
    default_duration = env.create(
        url=ROLE_URL, key="k2", body={"permissions": [], "roles": ["security_auditor"], "duration_minutes": None}
    )
    assert default_duration.status_code == 201
    grant = default_duration.json()
    delta = datetime.fromisoformat(grant["expires_at"].replace("Z", "+00:00")) - datetime.fromisoformat(
        grant["starts_at"].replace("Z", "+00:00")
    )
    assert delta == timedelta(hours=4) and grant["kind"] == "privileged_role"
    admin = env.create(url=ROLE_URL, key="k3", body={"permissions": [], "roles": ["platform_admin"]}).json()
    assert admin["approvals_required"] == 2
    first = env.verb(admin, "approve", "approver1", url=ROLE_URL).json()
    assert first["state"] == "requested"
    assert env.verb(first, "approve", "approver2", url=ROLE_URL).json()["state"] == "approved"


def test_service_principals_cannot_request(env):
    response = env.create("svc")
    assert response.status_code == 403 and error_code(response) == "permission_denied"
    assert env.audit.actions("privileged_access_denied")[0].reason_code == "service_principal"


def test_request_limits_and_review_overdue_block(env):
    for index in range(5):
        assert env.create(key=f"k{index}", body={"change_reference": f"INC-{index}"}).status_code == 201
    limited = env.create(key="k9", body={"change_reference": "INC-9"})
    assert limited.status_code == 409 and error_code(limited) == "grant_limit_reached"


# ---------------------------------------------------------------------------------------------- approve / reject
def test_self_approval_is_denied_and_audited(env):
    env.auth.add(
        "alice-approver",
        subject="sub-alice",
        roles={"privileged_access_approver"},
        extra_permissions=BREAK_GLASS_REQUESTER,
    )
    grant = env.create("alice-approver").json()
    response = env.verb(grant, "approve", "alice-approver")
    assert response.status_code == 409 and reason(response) == "self_approval"
    denial = env.audit.actions("privileged_access_denied")[-1]
    assert denial.reason_code == "self_approval" and denial.event_outcome == "denied"
    assert env.current(grant["grant_id"])["state"] == "requested"
    assert env.verb(grant, "reject", "alice-approver").status_code == 409


def test_approval_requires_approver_role_not_just_permission(env):
    grant = env.create().json()
    response = env.verb(grant, "approve", "peer-admin")
    assert response.status_code == 403 and error_code(response) == "approver_role_required"
    assert env.verb(grant, "reject", "peer-admin").status_code == 403
    assert env.verb(grant, "revoke", "peer-admin").status_code == 403


def test_approver_holding_requested_role_is_denied(env):
    env.auth.add("approver-admin", roles={"privileged_access_approver", "tenant_admin"})
    grant = env.create(url=ROLE_URL, body={"permissions": [], "roles": ["tenant_admin"]}).json()
    response = env.verb(grant, "approve", "approver-admin", url=ROLE_URL)
    assert response.status_code == 409 and reason(response) == "approver_holds_role"


def test_approve_reaches_threshold_and_duplicate_or_late_approval_is_denied(env):
    grant = env.create(body={"permissions": ["iam:write"]}).json()
    approved = env.verb(grant, "approve", "approver1")
    assert approved.status_code == 200 and approved.json()["state"] == "approved"
    assert approved.json()["approvals"] == ["sub-approver1"]
    event = env.audit.actions("privileged_access_approved")[0]
    assert (event.from_state, event.to_state) == ("requested", "approved")
    assert event.approver_subject == "sub-approver1" and event.acr == LOA2 and event.auth_age_seconds == 30
    again = env.verb(approved.json(), "approve", "approver1")
    assert again.status_code == 409 and reason(again) == "duplicate_approver"
    late = env.verb(approved.json(), "approve", "approver2")
    assert late.status_code == 409 and reason(late) == "invalid_state"


def test_critical_risk_needs_two_distinct_approvers(env):
    grant = env.create(body={"risk": "critical"}).json()
    first = env.verb(grant, "approve", "approver1").json()
    assert first["state"] == "requested"
    duplicate = env.verb(first, "approve", "approver1")
    assert duplicate.status_code == 409 and reason(duplicate) == "duplicate_approver"
    assert env.verb(first, "approve", "approver2").json()["state"] == "approved"


@pytest.mark.parametrize(
    "who,failure",
    [
        ("approver-weak", "acr_not_accepted"),
        ("approver-stale", "stale"),
    ],
)
def test_approval_needs_strong_auth(env, who, failure):
    grant = env.create().json()
    response = env.verb(grant, "approve", who)
    assert response.status_code == 403 and error_code(response) == "strong_auth_required"
    assert reason(response) == failure
    event = env.audit.actions("privileged_access_strong_auth_failed")[0]
    assert event.reason_code == failure and event.acr is None
    assert env.current(grant["grant_id"])["state"] == "requested"


def test_reject_is_terminal(env):
    grant = env.create().json()
    rejected = env.verb(grant, "reject", "approver1")
    assert rejected.status_code == 200 and rejected.json()["state"] == "rejected"
    assert env.audit.actions("privileged_access_rejected")[0].to_state == "rejected"
    for verb in ("approve", "revoke", "reject"):
        denied = env.verb(rejected.json(), verb, "approver1")
        assert denied.status_code == 409 and reason(denied) in {"terminal", "invalid_state"}


# ---------------------------------------------------------------------------------------------- activate
def test_activation_requires_approval_requester_and_strong_auth(env):
    grant = env.create().json()
    early = env.verb(grant, "activate", "alice")
    assert early.status_code == 409 and reason(early) == "invalid_state"
    approved = env.verb(grant, "approve", "approver1").json()
    env.auth.add(
        "approver-activator",
        roles={"privileged_access_approver"},
        extra_permissions={Permission.BREAK_GLASS_REQUEST, Permission.BREAK_GLASS_ACTIVATE},
    )
    other = env.verb(approved, "activate", "approver-activator")
    assert other.status_code == 409 and reason(other) == "not_requester"
    for weak, failure in (
        ("alice-weak", "acr_not_accepted"),
        ("alice-stale", "stale"),
        ("alice-noauth", "missing_auth_time"),
        ("alice-noacr", "acr_not_accepted"),
    ):
        env.auth.add(weak, subject="sub-alice", **{**env.auth.table[weak]})
        response = env.verb(approved, "activate", weak)
        assert response.status_code == 403 and reason(response) == failure, (weak, response.text)
    activated = env.verb(approved, "activate", "alice")
    assert activated.status_code == 200 and activated.json()["state"] == "active"
    event = env.audit.actions("privileged_access_activated")[0]
    assert (event.from_state, event.to_state, event.acr) == ("approved", "active", LOA2)


def test_amr_is_required_only_when_configured(env):
    env.app.state.privileged_access_policy = type(env.app.state.privileged_access_policy)(amr_required=True)
    env.auth.add("alice", subject="sub-alice", permissions=BREAK_GLASS_REQUESTER)
    env.auth.add(
        "approver1",
        roles={"privileged_access_approver"},
        extra_permissions={Permission.BREAK_GLASS_REQUEST},
        amr=["otp"],
    )
    grant = env.approved()
    missing = env.verb(grant, "activate", "alice")
    assert missing.status_code == 403 and reason(missing) == "mfa_absent"
    env.auth.add("alice", subject="sub-alice", permissions=BREAK_GLASS_REQUESTER, amr=["pwd", "otp"])
    assert env.verb(grant, "activate", "alice").status_code == 200


def test_second_active_grant_for_same_requester_is_limited(env):
    env.active()
    second = env.approved(key="k2", body={"change_reference": "INC-2"})
    limited = env.verb(second, "activate", "alice")
    assert limited.status_code == 409 and error_code(limited) == "grant_limit_reached"


# ---------------------------------------------------------------------------------------------- expiry
def test_expired_grants_cannot_be_approved_activated_or_used_and_are_audited(env):
    pending = env.create().json()
    active = env.active(key="k2", body={"change_reference": "INC-2"})
    env.clock.now = START + timedelta(hours=3)
    for verb in ("approve", "reject"):
        response = env.verb(pending, verb, "approver1")
        assert response.status_code == 409 and reason(response) == "expired"
    assert env.current(pending["grant_id"])["state"] == "expired"
    assert env.current(active["grant_id"])["state"] == "review_required"
    assert env.current(active["grant_id"])["review_overdue"] is False
    env.clock.now = START + timedelta(hours=26)
    assert env.current(active["grant_id"])["review_overdue"] is True
    expired_events = env.audit.actions("privileged_access_expired")
    assert {e.to_state for e in expired_events} == {"expired", "review_required"}
    response = env.call(
        "POST", "/api/v1/iam/role-bindings", "alice", headers={"Idempotency-Key": "b"}, json=binding_payload()
    )
    assert response.status_code == 403


def test_expiry_boundary_denies_at_exact_expires_at(env):
    active = env.active(body={"duration_minutes": 1})
    env.clock.now = START + timedelta(seconds=59)
    ok = env.call(
        "POST", "/api/v1/iam/role-bindings", "alice", headers={"Idempotency-Key": "b1"}, json=binding_payload()
    )
    assert ok.status_code == 201, ok.text
    env.clock.now = START + timedelta(minutes=1)
    denied = env.call(
        "POST",
        "/api/v1/iam/role-bindings",
        "alice",
        headers={"Idempotency-Key": "b2"},
        json=binding_payload(principal_id="other"),
    )
    assert denied.status_code == 403
    assert active["state"] == "active"


# ---------------------------------------------------------------------------------------------- revoke / review
def test_revoke_is_immediate_and_break_glass_moves_to_review(env):
    active = env.active()
    used = env.call(
        "POST", "/api/v1/iam/role-bindings", "alice", headers={"Idempotency-Key": "b1"}, json=binding_payload()
    )
    assert used.status_code == 201
    revoked = env.verb(active, "revoke", "approver1")
    assert revoked.status_code == 200 and revoked.json()["state"] == "review_required"
    assert revoked.json()["ended_reason"] == "revoked"
    event = env.audit.actions("privileged_access_revoked")[0]
    assert (event.from_state, event.to_state) == ("active", "review_required")
    denied = env.call(
        "POST",
        "/api/v1/iam/role-bindings",
        "alice",
        headers={"Idempotency-Key": "b2"},
        json=binding_payload(principal_id="other"),
    )
    assert denied.status_code == 403 and error_code(denied) == "permission_denied"
    again = env.verb(revoked.json(), "revoke", "approver1")
    assert again.status_code == 409 and reason(again) == "terminal"


def test_revoke_of_unactivated_grant_is_plain_revoked_and_privileged_role_skips_review(env):
    pending = env.create().json()
    revoked = env.verb(pending, "revoke", "approver1")
    assert revoked.json()["state"] == "revoked"
    active_role = env.active(url=ROLE_URL, key="k2", body={"permissions": [], "roles": ["security_auditor"]})
    assert env.verb(active_role, "revoke", "approver1", url=ROLE_URL).json()["state"] == "revoked"


def test_review_and_close_require_independent_reviewer_and_order(env):
    active = env.active()
    ended = env.verb(active, "revoke", "approver1").json()
    close_first = env.verb(ended, "close", "approver2")
    assert close_first.status_code == 409 and reason(close_first) == "invalid_state"
    env.auth.add("alice-reviewer", subject="sub-alice", roles={"privileged_access_approver"})
    self_review = env.verb(ended, "review", "alice-reviewer")
    assert self_review.status_code == 409 and reason(self_review) == "self_approval"
    reviewed = env.verb(ended, "review", "approver2")
    assert reviewed.status_code == 200 and reviewed.json()["reviewed_by"] == "sub-approver2"
    assert env.verb(reviewed.json(), "review", "approver3").status_code == 409
    self_close = env.verb(reviewed.json(), "close", "alice-reviewer")
    assert self_close.status_code == 409
    closed = env.verb(reviewed.json(), "close", "approver3")
    assert closed.status_code == 200 and closed.json()["state"] == "closed"
    assert {e.event_action for e in env.audit.events} >= {"privileged_access_reviewed", "privileged_access_closed"}
    assert env.verb(closed.json(), "close", "approver3").status_code == 409


def test_overdue_review_blocks_new_break_glass_until_closed(env):
    active = env.active()
    ended = env.verb(active, "revoke", "approver1").json()
    env.clock.now = START + timedelta(hours=26)
    listing = env.call("GET", f"{BASE_URL}?state=review_required", "approver1").json()
    assert listing["items"][0]["review_overdue"] is True
    blocked = env.create(key="k2", body={"change_reference": "INC-2", "starts_at": env.clock.now.isoformat()})
    assert blocked.status_code == 409 and error_code(blocked) == "review_overdue"
    role_kind = env.create(
        url=ROLE_URL, key="k3", body={"permissions": [], "roles": ["security_auditor"], "change_reference": "INC-3"}
    )
    assert role_kind.status_code == 201
    fresh = env.current(ended["grant_id"])
    reviewed = env.verb(fresh, "review", "approver2").json()
    env.verb(reviewed, "close", "approver3")
    allowed = env.create(key="k4", body={"change_reference": "INC-4", "starts_at": env.clock.now.isoformat()})
    assert allowed.status_code == 201


# ---------------------------------------------------------------------------------------------- tenant scoping
def test_cross_tenant_reads_and_verbs_are_404_and_audited_in_callers_tenant(env):
    grant = env.approved()
    for method, suffix in (
        ("GET", ""),
        ("POST", "/approve"),
        ("POST", "/reject"),
        ("POST", "/revoke"),
        ("POST", "/review"),
    ):
        response = env.call(
            method,
            f"{BASE_URL}/{grant['grant_id']}{suffix}",
            "approver-t2",
            tenant="t2",
            env="prod",
            headers={"If-Match": grant["etag"]},
        )
        assert response.status_code == 404 and error_code(response) == "grant_not_found", suffix
    activate = env.call(
        "POST",
        f"{BASE_URL}/{grant['grant_id']}/activate",
        "alice-t2",
        tenant="t2",
        env="prod",
        headers={"If-Match": grant["etag"]},
    )
    assert activate.status_code == 404
    denials = env.audit.actions("privileged_access_denied")
    assert denials and all(d.tenant_id == "t2" and d.reason_code == "cross_tenant" for d in denials)
    assert env.current(grant["grant_id"])["state"] == "approved"
    assert env.call("GET", BASE_URL, "approver-t2", tenant="t2", env="prod").json()["items"] == []


def test_tenant_selector_outside_authorisation_is_denied_before_any_grant_access(env):
    response = env.call("GET", BASE_URL, "alice", tenant="t2")
    assert response.status_code == 403 and error_code(response) == "tenant_access_denied"


def test_out_of_scope_environment_cannot_read_use_or_elevate(env):
    active = env.active()
    staging_get = env.call("GET", f"{BASE_URL}/{active['grant_id']}", "approver1", env="staging")
    assert staging_get.status_code == 404
    staging_revoke = env.verb(active, "revoke", "approver1", env="staging")
    assert staging_revoke.status_code == 404
    denied = env.call(
        "POST",
        "/api/v1/iam/role-bindings",
        "alice",
        env="staging",
        headers={"Idempotency-Key": "b"},
        json=binding_payload(environments=["staging"]),
    )
    assert denied.status_code == 403
    assert env.audit.actions("privileged_access_denied")[0].reason_code == "out_of_scope"
    # The in-scope environment remains authorised.
    assert (
        env.call(
            "POST", "/api/v1/iam/role-bindings", "alice", headers={"Idempotency-Key": "b3"}, json=binding_payload()
        ).status_code
        == 201
    )


def test_other_identity_in_same_tenant_cannot_see_or_use_a_grant(env):
    active = env.active()
    assert env.call("GET", f"{BASE_URL}/{active['grant_id']}", "bob").status_code == 404
    assert env.call("GET", BASE_URL, "bob").json()["items"] == []
    assert len(env.call("GET", BASE_URL, "alice").json()["items"]) == 1
    assert (
        env.call(
            "POST", "/api/v1/iam/role-bindings", "bob", headers={"Idempotency-Key": "b"}, json=binding_payload()
        ).status_code
        == 403
    )
    other_issuer = {
        "permissions": BREAK_GLASS_REQUESTER,
        "subject": "sub-alice",
        "issuer": "https://other-idp.example.test",
    }
    env.auth.add("alice-other-idp", **other_issuer)
    assert (
        env.call(
            "POST",
            "/api/v1/iam/role-bindings",
            "alice-other-idp",
            headers={"Idempotency-Key": "b"},
            json=binding_payload(),
        ).status_code
        == 403
    )


def test_reviewer_sees_all_requests_with_filters_and_requester_sees_only_own(env):
    env.create("alice")
    env.create("bob", key="k2", body={"change_reference": "INC-2"})
    assert len(env.call("GET", BASE_URL, "approver1").json()["items"]) == 2
    only_bob = env.call("GET", f"{BASE_URL}?requester=sub-bob", "approver1").json()["items"]
    assert [i["requester"] for i in only_bob] == ["sub-bob"]
    assert len(env.call("GET", f"{BASE_URL}?limit=1", "approver1").json()["items"]) == 1
    assert [i["requester"] for i in env.call("GET", BASE_URL, "bob").json()["items"]] == ["sub-bob"]
    assert env.call("GET", f"{BASE_URL}?state=bogus", "approver1").status_code == 422
    assert env.call("GET", f"{ROLE_URL}", "approver1").json()["items"] == []


# ---------------------------------------------------------------------------------------------- elevation
def test_elevation_requires_active_grant_and_audits_each_use_with_grant_id(env):
    denied = env.call(
        "POST", "/api/v1/iam/role-bindings", "alice", headers={"Idempotency-Key": "b0"}, json=binding_payload()
    )
    assert denied.status_code == 403 and error_code(denied) == "permission_denied"
    approved = env.approved()
    still_denied = env.call(
        "POST", "/api/v1/iam/role-bindings", "alice", headers={"Idempotency-Key": "b1"}, json=binding_payload()
    )
    assert still_denied.status_code == 403
    active = env.verb(approved, "activate", "alice").json()
    ok = env.call(
        "POST", "/api/v1/iam/role-bindings", "alice", headers={"Idempotency-Key": "b2"}, json=binding_payload()
    )
    assert ok.status_code == 201, ok.text
    used = env.audit.actions("privileged_access_used")
    assert len(used) == 1
    assert (used[0].grant_id, used[0].permission_used, used[0].tenant_id, used[0].environment) == (
        active["grant_id"],
        "iam:write",
        "t1",
        "prod",
    )
    assert used[0].request_id == "req-post-alice"
    created = env.audit.actions("role_binding_created")[0]
    assert created.grant_id == active["grant_id"]
    # A permission outside the grant stays denied.
    other = env.call("GET", "/api/v1/platform/health", "alice")
    assert other.status_code == 403


def test_elevation_never_confers_grant_management_or_approval_authority(env):
    active = env.active("alice", url=ROLE_URL, body={"permissions": [], "roles": ["tenant_admin"]})
    approve = env.call(
        "POST", f"{ROLE_URL}/{active['grant_id']}/approve", "alice", headers={"If-Match": active["etag"]}
    )
    assert approve.status_code == 403 and error_code(approve) == "permission_denied"
    break_glass = env.call("POST", BASE_URL, "alice", headers={"Idempotency-Key": "z"}, json=env.body())
    assert break_glass.status_code == 201  # base BREAK_GLASS_REQUEST authority is unchanged, not elevated
    assert env.audit.actions("privileged_access_used") == []


def test_audit_failure_on_use_denies_before_the_handler_runs(env):
    env.active()
    env.audit.fail = True
    response = env.call(
        "POST", "/api/v1/iam/role-bindings", "alice", headers={"Idempotency-Key": "b1"}, json=binding_payload()
    )
    assert response.status_code == 503 and error_code(response) == "audit_unavailable"
    assert env.app.state.role_binding_repository.list("t1")[0] == []
    assert env.app.state.security_audit_write_failures >= 1


def test_store_failure_during_elevation_lookup_fails_closed(env):
    env.active()

    def boom(**_kwargs):
        raise RuntimeError("store down")

    env.repo.find_active = boom
    response = env.call(
        "POST", "/api/v1/iam/role-bindings", "alice", headers={"Idempotency-Key": "b1"}, json=binding_payload()
    )
    assert response.status_code == 503 and error_code(response) == "privileged_access_store_unavailable"


def test_service_principal_with_a_grant_document_is_never_elevated(env):
    active = env.active()
    env.auth.add("svc-alice", subject="sub-alice", is_service=True, permissions=BREAK_GLASS_REQUESTER)
    response = env.call(
        "POST", "/api/v1/iam/role-bindings", "svc-alice", headers={"Idempotency-Key": "b"}, json=binding_payload()
    )
    assert response.status_code == 403
    assert active["state"] == "active"


def test_role_grant_elevates_roles_but_never_approver_roles(env):
    active = env.active(url=ROLE_URL, body={"permissions": [], "roles": ["tenant_admin"]})
    assert active["kind"] == "privileged_role"
    ok = env.call(
        "POST", "/api/v1/iam/role-bindings", "alice", headers={"Idempotency-Key": "b"}, json=binding_payload()
    )
    assert ok.status_code == 201
    me = env.call("GET", "/api/v1/auth/me", "alice").json()
    assert "privileged_access_approver" not in me["roles"]


# ---------------------------------------------------------------------------------------------- D1 role-binding hardening
@pytest.mark.parametrize(
    "role", ["platform_admin", "tenant_admin", "privileged_access_approver", "credential_approver", "security_auditor"]
)
def test_role_binding_post_rejects_privileged_roles_without_covering_grant(env, role):
    env.auth.add(
        "iam-admin", permissions=frozenset({Permission.IAM_WRITE, Permission.IAM_READ}), roles={"platform_admin"}
    )
    response = env.call(
        "POST",
        "/api/v1/iam/role-bindings",
        "iam-admin",
        headers={"Idempotency-Key": "b"},
        json=binding_payload(roles=[role]),
    )
    assert response.status_code == 403 and error_code(response) == "privileged_role_requires_grant"
    assert env.audit.actions("privileged_access_denied")[-1].reason_code == "privileged_role_requires_grant"
    ok = env.call(
        "POST",
        "/api/v1/iam/role-bindings",
        "iam-admin",
        headers={"Idempotency-Key": "b2"},
        json=binding_payload(roles=["viewer"]),
    )
    assert ok.status_code == 201


def test_role_binding_patch_rejects_privileged_roles_and_allows_with_covering_grant(env):
    env.auth.add(
        "iam-user",
        subject="sub-alice",
        permissions=frozenset(
            {Permission.IAM_WRITE, Permission.IAM_READ, Permission.BREAK_GLASS_REQUEST, Permission.BREAK_GLASS_ACTIVATE}
        ),
    )
    created = env.call(
        "POST", "/api/v1/iam/role-bindings", "iam-user", headers={"Idempotency-Key": "b"}, json=binding_payload()
    ).json()

    def patch():
        return env.call(
            "PATCH",
            f"/api/v1/iam/role-bindings/{created['binding_id']}",
            "iam-user",
            headers={"If-Match": created["etag"]},
            json={"roles": ["security_auditor"]},
        )

    assert patch().status_code == 403
    env.active("iam-user", url=ROLE_URL, body={"permissions": [], "roles": ["security_auditor"]})
    assert patch().status_code == 200
    # A grant for a different role does not cover.
    other = env.call(
        "PATCH",
        f"/api/v1/iam/role-bindings/{created['binding_id']}",
        "iam-user",
        headers={"If-Match": created["etag"]},
        json={"roles": ["tenant_admin"]},
    )
    assert other.status_code == 403


# ---------------------------------------------------------------------------------------------- audit write failure
def test_audit_failure_on_request_activate_and_approve_compensates_by_revoking(env):
    env.audit.fail = True
    created = env.create()
    assert created.status_code == 503 and error_code(created) == "audit_unavailable"
    assert created.json()["error"]["details"] == {"applied": False, "compensated": True}
    stored, _ = env.repo.list("t1")
    assert [g.state.value for g in stored] == ["revoked"]
    env.audit.fail = False
    grant = env.create(key="k2", body={"change_reference": "INC-2"}).json()
    env.audit.fail = True
    approve = env.verb(grant, "approve", "approver1")
    assert approve.status_code == 503 and approve.json()["error"]["details"]["applied"] is False
    assert env.repo.get(grant["grant_id"], "t1").state.value == "revoked"
    env.audit.fail = False
    grant2 = env.approved(key="k3", body={"change_reference": "INC-3"})
    env.audit.fail = True
    activate = env.verb(grant2, "activate", "alice")
    assert activate.status_code == 503 and activate.json()["error"]["details"]["compensated"] is True
    assert env.repo.get(grant2["grant_id"], "t1").state.value == "revoked"
    env.audit.fail = False
    denied = env.call(
        "POST", "/api/v1/iam/role-bindings", "alice", headers={"Idempotency-Key": "b"}, json=binding_payload()
    )
    assert denied.status_code == 403
    assert env.app.state.security_audit_write_failures >= 3


def test_revoke_and_reject_always_apply_when_audit_fails_and_are_never_silent(env, caplog):
    active = env.active()
    pending = env.create(key="k2", body={"change_reference": "INC-2"}).json()
    env.audit.fail = True
    revoked = env.verb(active, "revoke", "approver1")
    assert revoked.status_code == 503 and error_code(revoked) == "audit_unavailable"
    assert revoked.json()["error"]["details"] == {"applied": True}
    rejected = env.verb(pending, "reject", "approver1")
    assert rejected.status_code == 503 and rejected.json()["error"]["details"] == {"applied": True}
    env.audit.fail = False
    assert env.current(active["grant_id"])["state"] == "review_required"
    assert env.current(pending["grant_id"])["state"] == "rejected"
    state = env.app.state
    assert state.security_audit_write_failures >= 2
    assert {d["event_action"] for d in state.security_audit_unpersisted} >= {
        "privileged_access_revoked",
        "privileged_access_rejected",
    }
    assert "security audit write failed" in caplog.text
    ready = env.client.get("/readyz")
    assert ready.status_code == 200 and ready.json()["security_audit"] == "degraded"
    denied = env.call(
        "POST", "/api/v1/iam/role-bindings", "alice", headers={"Idempotency-Key": "b"}, json=binding_payload()
    )
    assert denied.status_code == 403


def test_unpersisted_events_are_flushed_after_audit_recovers_and_signal_clears(env):
    env.audit.fail = True
    env.create()
    assert env.app.state.security_audit_unpersisted
    env.audit.fail = False
    assert env.client.get("/readyz").json()["security_audit"] == "degraded"
    env.create(key="k2", body={"change_reference": "INC-2"})
    assert not env.app.state.security_audit_unpersisted
    assert env.client.get("/readyz").json()["security_audit"] == "ok"


# ---------------------------------------------------------------------------------------------- concurrency
def test_stale_etag_loses_when_approve_and_revoke_race(env):
    grant = env.create().json()
    approve = env.verb(grant, "approve", "approver1")
    revoke = env.verb(grant, "revoke", "approver2")
    assert approve.status_code == 200
    assert revoke.status_code == 409 and error_code(revoke) == "etag_mismatch"
    assert env.current(grant["grant_id"])["state"] == "approved"
    fresh = env.verb(approve.json(), "revoke", "approver2")
    stale_activate = env.verb(approve.json(), "activate", "alice")
    assert fresh.status_code == 200
    assert stale_activate.status_code == 409 and error_code(stale_activate) == "etag_mismatch"


def test_concurrent_repository_writers_serialise_exactly_one_wins(env):
    stored, _ = env.repo.create(
        BreakGlassGrant.request(
            requester="sub-alice",
            requester_issuer=ISS,
            tenant_id="t1",
            environment="prod",
            permissions={Permission.IAM_WRITE},
            justification="Restore administrative access",
            change_reference="INC-5",
            starts_at=START,
            duration=timedelta(minutes=30),
        )
    )
    approved = stored.approve("sub-approver1", START, approver_issuer=ISS)
    revoked = stored.revoke(START)
    barrier, results = threading.Barrier(2), []

    def writer(candidate):
        barrier.wait()
        try:
            env.repo.update(candidate, stored.etag)
            results.append("ok")
        except GrantConflict:
            results.append("conflict")

    threads = [threading.Thread(target=writer, args=(c,)) for c in (approved, revoked)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(results) == ["conflict", "ok"]


# ---------------------------------------------------------------------------------------------- unauthenticated / route policy
def test_unauthenticated_and_underprivileged_callers_are_denied(env):
    assert env.client.get(BASE_URL).status_code == 401
    env.auth.add("viewer", roles={"viewer"})
    assert env.call("GET", BASE_URL, "viewer").status_code == 403
    assert env.call("POST", BASE_URL, "viewer", headers={"Idempotency-Key": "k"}, json=env.body()).status_code == 403
    grant = env.create().json()
    assert (
        env.call(
            "POST", f"{BASE_URL}/{grant['grant_id']}/activate", "approver1", headers={"If-Match": grant["etag"]}
        ).status_code
        == 403
    )


def test_both_route_families_are_registered_with_the_declared_permissions():
    from src.security.route_policy import permission_for_route

    for family in ("break-glass", "privileged-access"):
        base = f"/api/v1/iam/{family}/requests"
        assert permission_for_route("POST", base) == Permission.BREAK_GLASS_REQUEST
        assert permission_for_route("GET", base + "/{request_id}") == Permission.BREAK_GLASS_REQUEST
        assert permission_for_route("POST", base + "/{request_id}/approve") == Permission.BREAK_GLASS_APPROVE
        assert permission_for_route("POST", base + "/{request_id}/reject") == Permission.BREAK_GLASS_APPROVE
        assert permission_for_route("POST", base + "/{request_id}/activate") == Permission.BREAK_GLASS_ACTIVATE
        for verb in ("revoke", "review", "close"):
            assert permission_for_route("POST", base + f"/{{request_id}}/{verb}") == Permission.BREAK_GLASS_REVOKE


# ------------------------------------------------------------------------------------- approver read-only access
@pytest.mark.parametrize("url", [BASE_URL, "/api/v1/iam/break-glass/requests"])
def test_role_only_approver_lists_and_reads_in_own_tenant(env, url):
    grant = env.create(url=url).json()
    listed = env.call("GET", url, "approver1")
    assert listed.status_code == 200
    assert [i["grant_id"] for i in listed.json()["items"]] == [grant["grant_id"]]
    detail = env.call("GET", f"{url}/{grant['grant_id']}", "approver1")
    assert detail.status_code == 200 and detail.headers["etag"] == grant["etag"]
    text = detail.text + listed.text
    for leaked in ("Bearer", "approver1", "urn:dataobs:loa", "acr", "amr", "auth_time"):
        assert leaked not in text.replace("approvals", "")


def test_approver_in_another_tenant_cannot_read(env):
    grant = env.create().json()
    one = env.call("GET", f"{BASE_URL}/{grant['grant_id']}", "approver-t2", tenant="t1")
    assert one.status_code == 403 and one.json()["error"]["code"] == "tenant_access_denied"
    many = env.call("GET", BASE_URL, "approver-t2", tenant="t1")
    assert many.status_code == 403 and many.json()["error"]["code"] == "tenant_access_denied"
    own = env.call("GET", BASE_URL, "approver-t2", tenant="t2")
    assert own.status_code == 200 and own.json()["items"] == []
    assert env.call("GET", f"{BASE_URL}/{grant['grant_id']}", "approver-t2", tenant="t2").status_code == 404


def test_role_only_approver_cannot_create_or_activate(env):
    assert env.create("approver1", key="k-approver").status_code == 403
    grant = env.create().json()
    approved = env.verb(grant, "approve", "approver1")
    assert approved.status_code == 200
    activated = env.verb(approved.json(), "activate", "approver1", etag=approved.headers["etag"])
    assert activated.status_code == 403


def test_approver_read_does_not_open_other_get_routes_or_non_approvers(env):
    assert env.call("GET", "/api/v1/iam/role-bindings", "approver1").status_code == 403
    assert env.call("GET", BASE_URL, "peer-admin").status_code == 200  # admins unchanged
    assert env.call("GET", BASE_URL, "alice").status_code == 200  # requester read unchanged

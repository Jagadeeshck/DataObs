"""Unit proof that the token-claims, audit-coverage, audit-redaction and support-bundle live checks can fail."""

from __future__ import annotations

import json
import time as real_time
from pathlib import Path
from typing import Any

import pytest

from scripts.platform_certification import live_checks as lc

ISSUER = "https://kc.test/realms/dataobs"
ALT_ISSUER = "https://kc.test/realms/dataobs-alt"
SKEW = lc.OIDC_CLOCK_SKEW_SECONDS
REAL_TIME = real_time.time


def fake_token(**claims: Any) -> str:
    base = {"iss": ISSUER, "aud": [lc.AUDIENCE], "typ": "Bearer", "sub": "s", "groups": ["g"]}
    now = int(lc.time.time())
    payload = {"iat": now, "exp": now + 900, **base, **claims}
    return lc._compose({"alg": "RS256", "kid": "kid-1"}, payload, "sig")


class Clock:
    offset = 0.0

    def now(self) -> float:
        return REAL_TIME() + self.offset


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    c = Clock()
    monkeypatch.setattr(lc.time, "time", c.now)
    monkeypatch.setattr(lc.time, "sleep", lambda s: None)
    return c


class FakeOidc:
    def __init__(self, issuer: str, context: Any, client_id: str = lc.CLIENT_ID, redirect_uri: str = "") -> None:
        self.issuer, self.client_id = issuer, client_id

    def login_full(self, username: str, password: str) -> dict[str, Any]:
        now = int(lc.time.time())
        kwargs: dict[str, Any] = {"iss": self.issuer}
        if self.client_id == lc.CERT_SHORT_CLIENT:
            kwargs["exp"] = now + lc.SHORT_TOKEN_LIFESPAN_SECONDS
        if self.client_id == lc.CERT_WRONG_AUDIENCE_CLIENT:
            kwargs["aud"] = ["not-dataobs-api"]
        out = {"access_token": fake_token(**kwargs)}
        if self.client_id == lc.CERT_ID_TOKEN_CLIENT:
            out["id_token"] = fake_token(typ="ID")
            out["refresh_token"] = fake_token(typ="Refresh", aud=[ISSUER])
        return out


def fake_api_factory(skip: str = "") -> Any:
    """API double validating the claims the real validator checks. ``skip`` disables one check (a broken product)."""

    def fake_api(env_api: str, path: str, token: str | None = None, **_kw: Any) -> tuple[int, str]:
        def reject(code: str) -> tuple[int, str]:
            return 401, json.dumps({"error": {"code": code}})

        if token is None:
            return reject("token_missing")
        claims = lc.jwt_parts(token)[1]
        if lc.jwt_parts(token)[0].get("alg") != "RS256":
            return reject("algorithm_unsupported")
        if claims["exp"] + SKEW < lc.time.time() and skip != "expiry":
            return reject("token_expired")
        if claims["iss"] != ISSUER and skip != "issuer":
            return reject("issuer_mismatch")
        if lc.AUDIENCE not in claims["aud"] and skip != "audience":
            return reject("audience_mismatch")
        if claims["typ"] != "Bearer" and skip != "type":
            return reject("token_type_invalid")
        return 200, "{}"

    return fake_api


def token_env(tmp_path: Path) -> dict[str, Any]:
    return {
        "ca_file": tmp_path / "ca.crt",
        "issuer": ISSUER,
        "alt_issuer": ALT_ISSUER,
        "alt_password": "alt-pw-123456",
        "users": {"tenant-a-admin": "pw-a-123456"},
    }


def run_claims(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, clock: Clock, skip: str = "") -> lc.Recorder:
    monkeypatch.setattr(lc, "run_context", lambda ca: None)
    monkeypatch.setattr(lc, "OidcClient", FakeOidc)
    monkeypatch.setattr(lc, "api", fake_api_factory(skip))
    rec = lc.Recorder()

    def sleeper(seconds: float) -> None:
        clock.offset += seconds

    lc.phase_token_claims(token_env(tmp_path), "http://api", rec, sleeper=sleeper)
    return rec


def states(rec: lc.Recorder) -> dict[str, str]:
    return {name: state for state, name, _ in rec.lines}


def test_token_claims_passes_for_a_validating_api(monkeypatch, tmp_path, clock) -> None:
    rec = run_claims(monkeypatch, tmp_path, clock)
    assert rec.failed == 0, rec.lines
    joined = " ".join(states(rec))
    for code in ("audience_mismatch", "issuer_mismatch", "token_type_invalid", "token_expired"):
        assert code in joined
    assert len(rec.lines) == 9


@pytest.mark.parametrize(
    ("skip", "expected"),
    [
        ("expiry", "token_expired"),
        ("issuer", "issuer_mismatch"),
        ("audience", "audience_mismatch"),
        ("type", "token_type_invalid"),
    ],
)
def test_token_claims_fails_when_the_api_skips_one_claim_check(monkeypatch, tmp_path, clock, skip, expected) -> None:
    rec = run_claims(monkeypatch, tmp_path, clock, skip)
    failed = [name for state, name, _ in rec.lines if state == "fail"]
    assert len(failed) == 1 and expected in failed[0]


def test_token_claims_fails_when_the_alternate_realm_key_differs(monkeypatch, tmp_path, clock) -> None:
    class DifferentKey(FakeOidc):
        def login_full(self, username: str, password: str) -> dict[str, Any]:
            out = super().login_full(username, password)
            if self.issuer == ALT_ISSUER:
                payload = lc.jwt_parts(out["access_token"])[1]
                out["access_token"] = lc._compose({"alg": "RS256", "kid": "other"}, payload, "sig")
            return out

    monkeypatch.setattr(lc, "run_context", lambda ca: None)
    monkeypatch.setattr(lc, "OidcClient", DifferentKey)
    monkeypatch.setattr(lc, "api", fake_api_factory())
    rec = lc.Recorder()
    lc.phase_token_claims(token_env(tmp_path), "http://api", rec, sleeper=lambda s: setattr(clock, "offset", s))
    assert any(state == "fail" and "issuer_mismatch" in name for state, name, _ in rec.lines)


def test_token_claims_fails_when_the_alternate_realm_is_missing(monkeypatch, tmp_path, clock) -> None:
    monkeypatch.setattr(lc, "run_context", lambda ca: None)
    monkeypatch.setattr(lc, "OidcClient", FakeOidc)
    monkeypatch.setattr(lc, "api", fake_api_factory())
    env = {**token_env(tmp_path), "alt_issuer": None}
    rec = lc.Recorder()
    lc.phase_token_claims(env, "http://api", rec, sleeper=lambda s: setattr(clock, "offset", s))
    assert any(state == "fail" and "issuer_mismatch" in name for state, name, _ in rec.lines)


# --- scan_leaks ---------------------------------------------------------------------------------------------------
def test_scan_leaks_detects_cookies_keys_canaries_and_stays_quiet_on_clean_text() -> None:
    assert lc.scan_leaks('{"event_action": "role_binding_created", "tenant_id": "tenant-a"}', ["secret-value"]) == []
    assert "cookie value" in lc.scan_leaks('{"cookie": "dataobs_session=abcdef123456"}', [])
    assert "cookie value" in lc.scan_leaks("Set-Cookie: sid=abcdef123456; Path=/", [])
    assert "private key block" in lc.scan_leaks("-----BEGIN RSA PRIVATE KEY----- x", [])
    assert "planted canary" in lc.scan_leaks("note CANARY-1", [], ["CANARY-1"])
    assert "JWT-shaped token" in lc.scan_leaks(lc.make_fake_jwt(), [])


def test_scan_leaks_does_not_flag_redacted_cookie_markers() -> None:
    assert lc.scan_leaks('{"cookie": "[REDACTED]"}', []) == []


# --- audit-coverage --------------------------------------------------------------------------------------------------
class FakeAuditStack:
    """API plus security stream: a request with an ``X-Request-ID`` stores an event unless its action is muted."""

    def __init__(
        self, muted: set[str] | None = None, missing_env: bool = False, mute_remediation: set[str] | None = None
    ) -> None:
        self.events: dict[str, dict[str, Any]] = {}
        self.rem_events: dict[tuple[str, str], dict[str, Any]] = {}
        self.mute_remediation = mute_remediation or set()
        self.executions_queued = False
        self.self_approval_allowed = False
        self.approvals = 0
        self.muted, self.missing_env = muted or set(), missing_env
        self.next_etag = 1

    ROUTES = {
        ("POST", "/api/v1/iam/role-bindings"): ("iam", "role_binding_created", 201),
        ("PATCH", "binding"): ("iam", "role_binding_updated", 200),
        ("DELETE", "binding"): ("iam", "role_binding_disabled", 204),
        ("POST", "/api/v1/platform/environments"): ("tenant", "platform_environment_created", 201),
        ("POST", "env-transition"): ("tenant", "platform_environment_transitioned", 200),
        ("POST", "/api/v1/platform/tenants"): ("tenant", "platform_tenant_requested", 201),
        ("POST", "tenant-approve"): ("tenant", "platform_tenant_transitioned", 200),
        ("POST", "/api/v1/platform/clusters/register"): ("tenant", "platform_cluster_registered", 201),
        ("POST", "/api/v1/platform/installations"): ("tenant", "platform_installation_registered", 201),
        ("POST", "/api/v1/platform/deployment-plans"): ("release", "platform_deployment_plan_created", 201),
        ("POST", "plan-transition"): ("release", "platform_deployment_plan_transitioned", 200),
        ("POST", "/api/v1/platform/promotions"): ("release", "platform_promotion_validated", 201),
    }

    def _rem_event(self, event_type: str, request_id: str) -> None:
        if event_type in self.mute_remediation:
            return
        self.rem_events[(event_type, request_id)] = {
            "event_type": event_type,
            "tenant_id": "tenant-a",
            "environment": "production",
            "request_id": request_id,
        }

    def remediation_api(self, path, token, method, extra, body):  # type: ignore[no-untyped-def]
        rid = (extra or {})["X-Request-ID"]
        route = path.split("?")[0]
        if method == "GET" and "/approvals/" in route:
            return 200, json.dumps({"state": "approved" if self.approvals else "requested"})
        if method == "GET":
            return 200, json.dumps({"revision": "1:1"})
        if route.endswith("/actions/preview"):
            self._rem_event("action_previewed", rid)
            self.preview_rid = rid
            return 200, json.dumps(
                {
                    "preview_id": "prv_1",
                    "approval_required": True,
                    "allowed": False,
                    "provider_state": "not_configured",
                }
            )
        if route.endswith("/approvals"):
            self._rem_event("approval_requested", self.preview_rid)
            return 201, json.dumps({"approval_id": "apr_1", "state": "requested"})
        if route.endswith("/approve"):
            if token == "t":
                return (200, json.dumps({"state": "approved"})) if self.self_approval_allowed else (403, "{}")
            self.approvals += 1
            self._rem_event("approval_approved", rid)
            return 200, json.dumps({"state": "approved"})
        if route.endswith("/executions"):
            if self.executions_queued:
                self._rem_event("execution_queued", rid)
                return 201, "{}"
            return 503, "{}"
        raise AssertionError(route)

    def api(self, env_api: str, path: str, token: str | None = None, *, method: str = "GET", tenant=None, extra=None, body=None):  # type: ignore[no-untyped-def]
        if path.startswith(("/api/v1/incident-workbench", "/api/v1/incident-automation")):
            return self.remediation_api(path, token, method, extra, body)
        if path == "/openapi.json":
            return 200, json.dumps({"paths": {"/api/v1/platform/{section}": {"get": {}}}})
        key = (method, path)
        if path.startswith("/api/v1/iam/role-bindings/"):
            key = (method, "binding")
        elif path.endswith("/transition") and "environments" in path:
            key = ("POST", "env-transition")
        elif path.endswith("/transition"):
            key = ("POST", "plan-transition")
        elif path.endswith("/approve"):
            key = ("POST", "tenant-approve")
        category, action, status = self.ROUTES[key]
        request_id = (extra or {})["X-Request-ID"]
        if action not in self.muted:
            tenant_id = "tenant-a" if category == "iam" else (body or {}).get("tenant_id") or lc.PLATFORM_TENANT
            if action == "platform_tenant_transitioned":
                tenant_id = path.split("/")[-2]
            self.events[request_id] = {
                "event_category": category,
                "event_action": action,
                "event_outcome": "success",
                "tenant_id": tenant_id,
                "environment": "" if self.missing_env else "production",
                "request_id": request_id,
            }
        payload = {"binding_id": "b1", "etag": "e1", "plan_id": "p1"}
        return status, "" if status == 204 else json.dumps(payload)

    def http_request(self, method: str, url: str, **kwargs: Any):  # type: ignore[no-untyped-def]
        if "dataobs-incidents-v1-write" in url:
            return 200, {}, "{}"
        if "remediation_action" in url or "approval_event" in url:
            filters = json.loads(kwargs["body"])["query"]["bool"]["filter"]
            rid = filters[0]["term"]["request_id"]
            kind = filters[2]["term"]["event_type"]
            event = self.rem_events.get((kind, rid))
            return 200, {}, json.dumps({"hits": {"hits": [{"_source": event}] if event else []}})
        wanted = json.loads(kwargs["body"])["query"]["bool"]["filter"][0]["term"]["request_id"]
        hits = [{"_source": self.events[wanted]}] if wanted in self.events else []
        return 200, {}, json.dumps({"hits": {"hits": hits}})


def run_coverage(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, stack: FakeAuditStack, clock: Clock, no_approver: bool = False
) -> lc.Recorder:
    monkeypatch.setattr(lc, "api", stack.api)
    monkeypatch.setattr(lc, "http_request", stack.http_request)
    monkeypatch.setattr(lc, "run_context", lambda ca: None)
    monkeypatch.setattr(lc, "get_tokens", lambda env, rec: {"tenant-a-admin": "t", "platform-admin": "p"})
    monkeypatch.setattr(lc.time, "sleep", lambda _s: None)

    class FakeOidc:
        def __init__(self, *_a: Any) -> None: ...

        def login(self, *_a: Any, **_k: Any) -> str:
            return "approver-token"

    monkeypatch.setattr(lc, "OidcClient", FakeOidc)
    env = {
        "ca_file": tmp_path / "ca",
        "es_ip": "127.0.0.1",
        "es_password": "es-secret-pw",
        "issuer": ISSUER,
        "workflow_approver_password": None if no_approver else "approver-pw",
    }
    rec = lc.Recorder()
    lc.phase_audit_coverage(env, "http://api", rec)
    return rec


def test_audit_coverage_passes_when_every_action_is_audited(monkeypatch, tmp_path, clock) -> None:
    rec = run_coverage(monkeypatch, tmp_path, FakeAuditStack(), clock)
    assert rec.failed == 0, [line for line in rec.lines if line[0] == "fail"]
    assert len(rec.lines) == 21


@pytest.mark.parametrize("muted", ["platform_tenant_requested", "platform_promotion_validated", "role_binding_created"])
def test_audit_coverage_fails_when_an_action_emits_no_event(monkeypatch, tmp_path, clock, muted) -> None:
    rec = run_coverage(monkeypatch, tmp_path, FakeAuditStack({muted}), clock)
    failed = [name for state, name, _ in rec.lines if state == "fail"]
    assert failed, "a silent mutation must fail the phase"
    assert any("inventory" in n or "every audited" in n for n in failed)


@pytest.mark.parametrize("muted", ["action_previewed", "approval_requested", "approval_approved"])
def test_remediation_fails_when_an_event_is_not_durable(monkeypatch, tmp_path, clock, muted) -> None:
    rec = run_coverage(monkeypatch, tmp_path, FakeAuditStack(mute_remediation={muted}), clock)
    assert rec.failed > 0, "a remediation step with no durable event must fail"


def test_remediation_fails_when_the_requester_can_self_approve(monkeypatch, tmp_path, clock) -> None:
    stack = FakeAuditStack()
    stack.self_approval_allowed = True
    rec = run_coverage(monkeypatch, tmp_path, stack, clock)
    assert any(state == "fail" and "own remediation" in name for state, name, _ in rec.lines)


def test_remediation_fails_when_an_execution_is_queued(monkeypatch, tmp_path, clock) -> None:
    stack = FakeAuditStack()
    stack.executions_queued = True
    rec = run_coverage(monkeypatch, tmp_path, stack, clock)
    assert any(state == "fail" and "no executor" in name for state, name, _ in rec.lines)


def test_remediation_fails_closed_without_a_second_principal(monkeypatch, tmp_path, clock) -> None:
    rec = run_coverage(monkeypatch, tmp_path, FakeAuditStack(), clock, no_approver=True)
    assert any(state == "fail" and "second principal" in name for state, name, _ in rec.lines)


def test_audit_coverage_fails_when_an_event_has_no_environment(monkeypatch, tmp_path, clock) -> None:
    rec = run_coverage(monkeypatch, tmp_path, FakeAuditStack(missing_env=True), clock)
    assert rec.failed > 0


# --- support-bundle --------------------------------------------------------------------------------------------------
SECTION_BODY = {"state": "unknown", "items": [{"id": "a", "state": "healthy"}]}


def run_bundle(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, bodies: dict[str, Any] | None = None) -> lc.Recorder:
    sections = {**{s: SECTION_BODY for s in lc.BUNDLE_SECTION_FILES}, **(bodies or {})}

    def fake_api(env_api: str, path: str, token: str | None = None, **_kw: Any) -> tuple[int, str]:
        section = path.rsplit("/", 1)[-1]
        return (200, json.dumps(sections[section])) if section in sections else (404, "{}")

    monkeypatch.setattr(lc, "api", fake_api)
    monkeypatch.setattr(lc, "get_tokens", lambda env, rec: {"platform-admin": "tok"})
    rec = lc.Recorder(["run-secret-value"])
    lc.phase_support_bundle({"work_dir": tmp_path}, "http://api", rec, repo_root=Path("."))
    return rec


def test_support_bundle_passes_and_publishes_a_clean_bundle(monkeypatch, tmp_path) -> None:
    rec = run_bundle(monkeypatch, tmp_path)
    assert rec.failed == 0, rec.lines
    assert (tmp_path / "diagnostics/support-bundle/support-bundle.tar.gz").is_file()
    assert (tmp_path / "diagnostics/support-bundle/redaction-report.json").is_file()


def test_support_bundle_fails_when_a_section_leaks_a_token_under_a_harmless_key(monkeypatch, tmp_path) -> None:
    leaky = {"components": {"note": lc.make_fake_jwt()}}
    rec = run_bundle(monkeypatch, tmp_path, leaky)
    assert any(state == "fail" and "no run secrets" in name for state, name, _ in rec.lines)
    assert not (tmp_path / "diagnostics/support-bundle").exists()


def test_support_bundle_fails_when_the_collector_stops_redacting(monkeypatch, tmp_path) -> None:
    from scripts.operations import collect_support_bundle as collector

    monkeypatch.setattr(collector, "redact", lambda value, path="$", depth=0, findings=None: value)
    rec = run_bundle(monkeypatch, tmp_path)
    assert any(state == "fail" and "negative control" in name for state, name, _ in rec.lines)


def test_support_bundle_fails_with_too_few_platform_sections(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(lc, "BUNDLE_SECTION_FILES", {"health": "platform-health.json", "components": "components.json"})
    rec = run_bundle(monkeypatch, tmp_path)
    assert rec.failed >= 1


# --- audit-redaction extension (SEC-AUDIT-002) -----------------------------------------------------------------------
CHECK_NAME = "audit events exclude cookies, private keys and a planted business-payload canary (scan can detect them)"


def run_audit_redaction(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, leak: str = "", empty: bool = False
) -> dict[str, str]:
    seen: dict[str, Any] = {}

    def fake_api(env_api: str, path: str, token: str | None = None, *, method: str = "GET", extra=None, body=None, **_kw):  # type: ignore[no-untyped-def]
        if method == "POST" and path == "/api/v1/iam/role-bindings":
            seen.update(extra=extra or {}, body=body)
            return 201, "{}"
        return 200, "{}"

    def fake_http(method: str, url: str, **kwargs: Any):  # type: ignore[no-untyped-def]
        query = json.loads(kwargs["body"]) if kwargs.get("body") else {}
        event = {
            "request_id": seen["extra"]["X-Request-ID"],
            "tenant_id": "tenant-a",
            "event_outcome": "success",
            "event_action": "role_binding_created",
            "note": leak.replace("{cookie}", seen["extra"]["Cookie"]).replace("{canary}", seen["body"]["description"]),
        }
        hits = [] if empty and "terms" in json.dumps(query) else [{"_source": event}]
        return 200, {}, json.dumps({"hits": {"hits": hits}})

    monkeypatch.setattr(lc, "api", fake_api)
    monkeypatch.setattr(lc, "http_request", fake_http)
    monkeypatch.setattr(lc, "run_context", lambda ca: None)
    monkeypatch.setattr(lc, "get_tokens", lambda env, rec: {"tenant-a-admin": "ta"})
    monkeypatch.setattr(lc, "kubectl_json", lambda *a, **k: {"items": []})
    env = {"ca_file": tmp_path / "ca", "es_ip": "127.0.0.1", "es_password": "es-secret-pw", "issuer": ISSUER}
    rec = lc.Recorder()
    lc.phase_audit(env, "http://api", rec, kube_context="x", namespace="ns")
    assert seen["extra"]["Cookie"].startswith("dataobs_session=") and "PRIVATE KEY" in seen["extra"]["X-Cert-Key-Probe"]
    assert seen["body"]["description"].startswith("CANARY-BUSINESS-")
    return {name: state for state, name, _ in rec.lines}


def test_audit_redaction_probe_check_passes_on_clean_events(monkeypatch, tmp_path) -> None:
    assert run_audit_redaction(monkeypatch, tmp_path)[CHECK_NAME] == "pass"


@pytest.mark.parametrize("leak", ["cookie dataobs={cookie}", "{canary}"])
def test_audit_redaction_probe_check_fails_when_a_probe_reaches_the_event(monkeypatch, tmp_path, leak) -> None:
    assert run_audit_redaction(monkeypatch, tmp_path, leak)[CHECK_NAME] == "fail"


def test_audit_redaction_probe_check_fails_on_an_empty_probe_result(monkeypatch, tmp_path) -> None:
    assert run_audit_redaction(monkeypatch, tmp_path, empty=True)[CHECK_NAME] == "fail"


def test_audit_redaction_probe_check_fails_when_the_scan_is_blind(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(lc, "COOKIE_RE", __import__("re").compile(r"(?!x)x"))
    assert run_audit_redaction(monkeypatch, tmp_path)[CHECK_NAME] == "fail"


# --- iam-governance ----------------------------------------------------------------------------------------------------
class FakeGovernance:
    """Role-binding API and its Elasticsearch store. ``patch_unguarded`` / ``accept_unknown`` model the pre-fix product."""

    def __init__(
        self, patch_unguarded: bool = False, accept_unknown: bool = False, preexisting_admin: bool = False
    ) -> None:
        self.docs: dict[str, dict[str, Any]] = {}
        self.patch_unguarded, self.accept_unknown = patch_unguarded, accept_unknown
        if preexisting_admin:
            self.docs["pre"] = {
                "active": True,
                "roles": ["platform_admin"],
                "environments": ["production"],
                "etag": "e",
            }

    def count(self) -> int:
        return sum(
            d["active"] and "platform_admin" in d["roles"] and bool(d["environments"]) for d in self.docs.values()
        )

    def http_request(self, method: str, url: str, **kwargs: Any):  # type: ignore[no-untyped-def]
        path = url.split(":9200", 1)[1].split("?")[0]
        if path.endswith("/_count"):
            return 200, {}, json.dumps({"count": self.count()})
        doc_id = path.rsplit("/", 1)[-1]
        if method == "PUT":
            self.docs[doc_id] = json.loads(kwargs["body"])
            return 201, {}, "{}"
        if method == "DELETE":
            self.docs.pop(doc_id, None)
            return 200, {}, "{}"
        return 200, {}, json.dumps({"_source": self.docs[doc_id]})

    def api(self, env_api: str, path: str, token=None, *, method="GET", extra=None, body=None, **_kw):  # type: ignore[no-untyped-def]
        def err(status: int, code: str) -> tuple[int, str]:
            return status, json.dumps({"error": {"code": code}})

        if method == "POST":
            if "not-a-canonical-role" in body["roles"] and not self.accept_unknown:
                return err(422, "unknown_role")
            self.docs["viewer-b"] = {
                "active": True,
                "roles": body["roles"],
                "environments": ["production"],
                "etag": "e",
            }
            return 201, json.dumps({"binding_id": "viewer-b", "etag": "e"})
        doc = self.docs[path.rsplit("/", 1)[-1]]
        changes = {"active": False} if method == "DELETE" else dict(body)
        if "roles" in changes and "root" in changes["roles"] and not self.accept_unknown:
            return err(422, "unknown_role")
        after = {**doc, **changes}
        removes = (
            doc["active"]
            and "platform_admin" in doc["roles"]
            and not (after["active"] and "platform_admin" in after["roles"] and after["environments"])
        )
        if removes and self.count() <= 1 and not (self.patch_unguarded and method == "PATCH"):
            return err(409, "last_administrator")
        doc.update(changes)
        return 204 if method == "DELETE" else 200, ""


def run_governance(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, stack: FakeGovernance) -> dict[str, str]:
    monkeypatch.setattr(lc, "api", stack.api)
    monkeypatch.setattr(lc, "http_request", stack.http_request)
    monkeypatch.setattr(lc, "run_context", lambda ca: None)
    monkeypatch.setattr(lc, "get_tokens", lambda env, rec: {"platform-admin": "p", "tenant-a-admin": "a"})
    env = {"ca_file": tmp_path / "ca", "es_ip": "127.0.0.1", "es_password": "es-secret-pw", "issuer": ISSUER}
    rec = lc.Recorder()
    lc.phase_iam_governance(env, "http://api", rec)
    assert not any(k.startswith(("cert-admin", "cert-roles")) for k in stack.docs), "fixtures must be removed"
    return {name: state for state, name, _ in rec.lines}


def test_iam_governance_passes_for_a_guarded_product(monkeypatch, tmp_path) -> None:
    result = run_governance(monkeypatch, tmp_path, FakeGovernance())
    assert set(result.values()) == {"pass"} and len(result) == 9, result


def test_iam_governance_fails_when_patch_can_remove_the_last_admin(monkeypatch, tmp_path) -> None:
    result = run_governance(monkeypatch, tmp_path, FakeGovernance(patch_unguarded=True))
    failed = {n for n, s in result.items() if s == "fail"}
    assert any("PATCH" in n for n in failed) and not any("DELETE of" in n for n in failed)


def test_iam_governance_fails_when_unknown_roles_are_accepted(monkeypatch, tmp_path) -> None:
    result = run_governance(monkeypatch, tmp_path, FakeGovernance(accept_unknown=True))
    assert [n for n, s in result.items() if s == "fail" and "unknown role" in n]


def test_iam_governance_fails_without_a_single_administrator_precondition(monkeypatch, tmp_path) -> None:
    result = run_governance(monkeypatch, tmp_path, FakeGovernance(preexisting_admin=True))
    assert list(result.values()) == ["pass", "fail"]


# --- realm, scripts and workflow wiring --------------------------------------------------------------------------------
ROOT = Path(__file__).resolve().parents[2]
REALM_TEMPLATE = ROOT / "tests/platform/keycloak-realm.json.tmpl"


def rendered_realm() -> dict[str, Any]:
    from scripts.platform_certification import render

    values = {"CONSOLE_ORIGIN": "http://127.0.0.1:18081", "SIGNING_KEY": "KEYBODY", "SIGNING_CERT": "CERTBODY"}
    for name in ("PLATFORM_ADMIN", "TENANT_A", "TENANT_B", "TENANT_C", "NO_ROLE", "WORKFLOW_APPROVER"):
        values[f"PASSWORD_{name}"] = "pw"
    for name in ("TENANT_A_REQUESTER", "TENANT_A_APPROVER_1", "TENANT_A_APPROVER_2", "TENANT_B_APPROVER"):
        values[f"PASSWORD_{name}"], values[f"OTP_SECRET_{name}"] = "pw", "otp"
    return dict(json.loads(render.render_template(REALM_TEMPLATE.read_text(), values)))


def test_realm_template_holds_placeholders_for_the_signing_key_never_a_key() -> None:
    text = REALM_TEMPLATE.read_text()
    assert "@@SIGNING_KEY@@" in text and "@@SIGNING_CERT@@" in text
    assert "PRIVATE KEY" not in text and "BEGIN CERTIFICATE" not in text


def test_certification_clients_differ_from_the_console_client_only_in_the_intended_claim() -> None:
    realm = rendered_realm()
    clients = {c["clientId"]: c for c in realm["clients"]}
    console = clients["dataobs-console"]
    assert realm["clients"][0] is not None and realm["clients"][0]["clientId"] == "dataobs-console"
    assert clients[lc.CERT_SHORT_CLIENT]["attributes"]["access.token.lifespan"] == "5"
    assert clients[lc.CERT_SHORT_CLIENT]["defaultClientScopes"] == console["defaultClientScopes"]
    wrong = clients[lc.CERT_WRONG_AUDIENCE_CLIENT]["defaultClientScopes"]
    assert "dataobs-api-access" not in wrong and "dataobs-wrong-audience" in wrong
    scopes = {s["name"]: s for s in realm["clientScopes"]}
    audience = [
        m["config"].get("included.custom.audience") for m in scopes["dataobs-wrong-audience"]["protocolMappers"]
    ]
    assert [a for a in audience if a] == ["not-dataobs-api"]
    claims = {m["config"].get("claim.name") for m in scopes["dataobs-wrong-audience"]["protocolMappers"]}
    assert {"groups", "dataobs_access"} <= claims
    idtoken = clients[lc.CERT_ID_TOKEN_CLIENT]["defaultClientScopes"]
    assert "dataobs-api-access" in idtoken and "dataobs-cert-id-audience" in idtoken
    mapper = scopes["dataobs-cert-id-audience"]["protocolMappers"][0]["config"]
    assert mapper["id.token.claim"] == "true" and mapper["access.token.claim"] == "false"
    for client in clients.values():
        assert client["publicClient"] is True and client["directAccessGrantsEnabled"] is False
        assert set(client["defaultClientScopes"]) <= set(scopes) | {"web-origins", "profile", "basic", "acr", "dataobs"}


def test_alt_realm_shares_the_signing_key_provider_and_differs_by_realm_name() -> None:
    from scripts.platform_certification import render

    main = rendered_realm()
    alt = render.derive_alt_realm(main, "alt-pw")
    assert main["realm"] == "dataobs" and alt["realm"] == render.ALT_REALM == "dataobs-alt"
    assert alt["components"] == main["components"] and alt["clientScopes"] == main["clientScopes"]
    assert [c["clientId"] for c in alt["clients"]] == ["dataobs-console"]
    assert [u["username"] for u in alt["users"]] == [lc.ALT_REALM_USER]
    assert alt["users"][0]["credentials"][0]["value"] == "alt-pw"
    assert (
        alt["users"][0]["attributes"]
        == next(u for u in main["users"] if u["username"] == "tenant-a-admin")["attributes"]
    )
    assert main["users"][0]["credentials"][0]["value"] == "pw"  # the main realm is untouched


def test_keycloak_script_generates_the_key_at_run_time_and_removes_it() -> None:
    import subprocess

    script = ROOT / "scripts/platform_certification/start_keycloak.sh"
    subprocess.run(["bash", "-n", str(script)], check=True)
    text = script.read_text()
    assert "openssl genpkey" in text and 'rm -f "$signing_key_file"' in text and 'mask "$signing_key"' in text
    assert "dataobs-alt-realm.json" in text and "alt_issuer" in text


def test_new_phases_are_wired_in_scripts_workflow_and_verifier() -> None:
    from scripts.release import verify_supported_platform as verifier

    new = ("token-claims", "audit-coverage", "support-bundle", "telemetry-leak", "iam-governance", "route-authz")
    shell = (ROOT / "scripts/platform_certification/live_phase.sh").read_text()
    workflow = (ROOT / ".github/workflows/team-0-first-supported-platform-release-v1.yml").read_text()
    for phase in new:
        assert phase in verifier.MANDATORY_PHASES
        assert f"live_phase.sh {phase}" in workflow and f'"{phase}":' in shell
        assert f" {phase} " in workflow.split("for phase in")[1].split(";")[0]
        assert phase in shell.split('case "$phase" in')[1].split(")")[0]

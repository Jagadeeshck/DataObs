from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import subprocess
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest
import yaml

from scripts.platform_certification import dr, junit_checks, phases
from scripts.platform_certification import live_checks as lc

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github/workflows/team-0-first-supported-platform-release-v1.yml"
SCRIPTS = ROOT / "scripts/platform_certification"
LIVE_PHASES = [
    "oidc",
    "hosted-tls",
    "tenant",
    "network-policy",
    "audit-redaction",
    "privileged-access",
    "browser",
    "backup-restore",
    "restore-drill",
]
KEY = b"fake-signing-key-for-tests-only"
ISSUER = "http://127.0.0.1:0/realms/dataobs"  # replaced per server
USERS = {
    "platform-admin": "pw-admin-1",
    "tenant-a-admin": "pw-a-12345",
    "tenant-b-operator": "pw-b-12345",
    "tenant-c-viewer": "pw-c-12345",
}
ACCESS = {"tenant-a-admin": "tenant-a", "tenant-b-operator": "tenant-b", "tenant-c-viewer": "tenant-c"}


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def make_token(issuer: str, user: str, *, key: bytes = KEY) -> str:
    header = _b64(json.dumps({"alg": "HS256", "typ": "JWT"}).encode())
    payload = _b64(
        json.dumps(
            {
                "iss": issuer,
                "aud": ["dataobs-api"],
                "sub": f"sub-{user}",
                "preferred_username": user,
                "groups": ["g"],
                "dataobs_access": ACCESS.get(user, ""),
                "iat": 1,
                "exp": 4_000_000_000,
            }
        ).encode()
    )
    sig = _b64(hmac.new(key, f"{header}.{payload}".encode(), hashlib.sha256).digest())
    return f"{header}.{payload}.{sig}"


class FakeStack(BaseHTTPRequestHandler):
    """Keycloak-like provider plus an API enforcing tenant isolation. ``leaky`` makes the API ignore tenant checks."""

    leaky = False
    codes: dict[str, dict[str, Any]] = {}
    server_version = "fake"

    def log_message(self, *_: Any) -> None:
        return

    @property
    def issuer(self) -> str:
        return f"http://127.0.0.1:{self.server.server_port}/realms/dataobs"

    def _send(self, status: int, body: Any = "", headers: dict[str, str] | None = None) -> None:
        raw = body if isinstance(body, str) else json.dumps(body)
        self.send_response(status)
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(raw.encode())))
        self.end_headers()
        self.wfile.write(raw.encode())

    def do_GET(self) -> None:  # noqa: N802
        url = urllib.parse.urlsplit(self.path)
        if url.path.endswith("/.well-known/openid-configuration"):
            return self._send(
                200,
                {
                    "issuer": self.issuer,
                    "authorization_endpoint": f"{self.issuer}/protocol/openid-connect/auth",
                    "token_endpoint": f"{self.issuer}/protocol/openid-connect/token",
                    "code_challenge_methods_supported": ["S256"],
                },
            )
        if url.path.endswith("/protocol/openid-connect/auth"):
            query = urllib.parse.parse_qs(url.query)
            if query["code_challenge_method"] != ["S256"] or query["redirect_uri"][0] != lc.REDIRECT_URI:
                return self._send(400, "Invalid parameter")
            token = _b64(json.dumps({k: v[0] for k, v in query.items()}).encode())
            return self._send(
                200,
                f'<html><form id="kc-form-login" action="{self.issuer}/login-actions/authenticate?session={token}&amp;x=1" method="post"></form></html>',
            )
        return self.api_get(url)

    def do_POST(self) -> None:  # noqa: N802
        url = urllib.parse.urlsplit(self.path)
        raw = self.rfile.read(int(self.headers.get("Content-Length", 0))).decode()
        if url.path.endswith("/login-actions/authenticate"):
            form = urllib.parse.parse_qs(raw)
            session = json.loads(base64.urlsafe_b64decode(urllib.parse.parse_qs(url.query)["session"][0] + "=="))
            user = form["username"][0]
            if USERS.get(user) != form["password"][0]:
                return self._send(200, "<html>invalid</html>")
            code = _b64(hashlib.sha256(raw.encode() + session["state"].encode()).digest())[:16] + str(len(self.codes))
            self.codes[code] = {"challenge": session["code_challenge"], "user": user}
            return self._send(302, "", {"Location": f"{session['redirect_uri']}?code={code}&state={session['state']}"})
        if url.path.endswith("/protocol/openid-connect/token"):
            form = {k: v[0] for k, v in urllib.parse.parse_qs(raw).items()}
            if form.get("grant_type") != "authorization_code":
                return self._send(400, {"error": "unauthorized_client"})
            entry = self.codes.pop(form.get("code", ""), None)
            verifier = form.get("code_verifier")
            if not entry or not verifier or _b64(hashlib.sha256(verifier.encode()).digest()) != entry["challenge"]:
                return self._send(400, {"error": "invalid_grant"})
            return self._send(200, {"access_token": make_token(self.issuer, entry["user"])})
        return self.api_post(url, raw)

    # --- API -----------------------------------------------------------------
    def _principal(self) -> dict[str, Any] | None:
        auth = self.headers.get("Authorization", "")
        if not auth.startswith("Bearer ") or len(auth) > 8000:
            return None
        try:
            header, payload, sig = auth[7:].split(".")
            expected = _b64(hmac.new(KEY, f"{header}.{payload}".encode(), hashlib.sha256).digest())
            claims = json.loads(base64.urlsafe_b64decode(payload + "=="))
            if json.loads(base64.urlsafe_b64decode(header + "=="))["alg"] != "HS256" or not hmac.compare_digest(
                sig, expected
            ):
                return None
        except Exception:
            return None
        if claims["iss"] != self.issuer or "dataobs-api" not in claims["aud"]:
            return None
        return claims

    def _tenant(self, claims: dict[str, Any]) -> tuple[int, Any, str | None]:
        own = claims["dataobs_access"]
        selector = self.headers.get("X-DataObs-Tenant")
        if selector is not None and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", selector):
            return 403, {"detail": {"code": "tenant_access_denied"}}, None
        if selector and selector != own and not self.leaky:
            return 403, {"detail": {"code": "tenant_access_denied", "message": "Tenant access is denied"}}, None
        return 200, None, selector or own

    def api_get(self, url: urllib.parse.SplitResult) -> None:
        if url.path == "/api/v1/auth/config":
            return self._send(200, {"provider": "oidc"})
        claims = self._principal()
        if claims is None:
            return self._send(401, {"detail": {"code": "token_invalid"}})
        status, body, tenant = self._tenant(claims)
        if status != 200:
            return self._send(status, body)
        env_sel = (
            self.headers.get("X-DataObs-Environment") or urllib.parse.parse_qs(url.query).get("environment", [None])[0]
        )
        if env_sel and env_sel != "production":
            return self._send(403, {"detail": {"code": "environment_access_denied"}})
        if url.path == "/api/v1/auth/me":
            return self._send(
                200,
                {
                    "subject": claims.get("sub"),
                    "authentication_provider": "oidc",
                    "authorised_access": [{"tenant_id": claims["dataobs_access"], "environments": ["production"]}],
                    "active_tenant": tenant,
                },
            )
        return self._send(200, {"items": []})

    def api_post(self, url: urllib.parse.SplitResult, raw: str) -> None:
        claims = self._principal()
        if claims is None:
            return self._send(401, {"detail": {"code": "token_invalid"}})
        status, body, _ = self._tenant(claims)
        if status != 200:
            return self._send(status, body)
        if (
            claims["preferred_username"] != "tenant-a-admin"
            or json.loads(raw or "{}").get("tenant_id") != "tenant-a"
            or "platform_admin" in json.loads(raw or "{}").get("roles", [])
        ):
            return self._send(403, {"detail": {"code": "forbidden"}})
        return self._send(201, {})


@pytest.fixture
def stack():
    started: list[ThreadingHTTPServer] = []

    def start(leaky: bool = False) -> str:
        handler = type("H", (FakeStack,), {"leaky": leaky, "codes": {}})
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        started.append(server)
        return f"http://127.0.0.1:{server.server_port}"

    yield start
    for server in started:
        server.shutdown()


def fake_env(base: str, tmp_path: Path) -> dict[str, Any]:
    ca = tmp_path / "ca.crt"
    if not ca.exists():
        subprocess.run(
            [
                "openssl",
                "req",
                "-x509",
                "-newkey",
                "rsa:2048",
                "-nodes",
                "-keyout",
                str(tmp_path / "ca.key"),
                "-out",
                str(ca),
                "-days",
                "1",
                "-subj",
                "/CN=test-ca",
            ],
            check=True,
            capture_output=True,
        )
    return {
        "work_dir": tmp_path,
        "ca_file": tmp_path / "ca.crt",
        "issuer": f"{base}/realms/dataobs",
        "users": dict(USERS),
        "es_password": "es-secret-pw",
        "keycloak_ip": "127.0.0.1",
        "es_ip": "127.0.0.1",
        "es_fingerprint": "0" * 64,
    }


def names(rec: lc.Recorder, state: str) -> list[str]:
    return [name for s, name, _ in rec.lines if s == state]


# --- recorder ---------------------------------------------------------------------------------------------------------
def test_recorder_records_exceptions_as_failures_and_scrubs_secrets(tmp_path: Path) -> None:
    rec = lc.Recorder(["hunter2-secret"])
    token = make_token("https://i", "tenant-a-admin")
    assert rec.run("ok", lambda: "fine") is True
    assert rec.run("boom", lambda: (_ for _ in ()).throw(RuntimeError(f"leaked hunter2-secret and {token}"))) is False
    assert rec.run("assertion", lambda: lc.require(False, "nope")) is False
    out = tmp_path / "checks.tsv"
    rec.write(out)
    text = out.read_text()
    assert "hunter2-secret" not in text and token not in text and "[REDACTED" in text
    document = phases.build_phase(
        phase="oidc",
        checks=phases.parse_checks(text),
        started_at="a",
        finished_at="b",
        target_sha="a" * 40,
        run_id="1",
        run_attempt="1",
    )
    assert document["status"] == "fail" and document["failed_tests"] == 2 and document["skipped"] == 0


# --- pure helpers -----------------------------------------------------------------------------------------------------
def test_pkce_pair_is_s256_of_the_verifier() -> None:
    verifier, challenge = lc.pkce_pair()
    assert challenge == _b64(hashlib.sha256(verifier.encode()).digest()) and len(verifier) >= 43


def test_login_form_parser_requires_a_form() -> None:
    page = '<form id="kc-form-login" action="https://kc/login-actions/authenticate?a=1&amp;b=2" method="post"></form>'
    assert lc.parse_login_form(page) == "https://kc/login-actions/authenticate?a=1&b=2"
    with pytest.raises(ValueError):
        lc.parse_login_form("<html>Sorry, an error occurred</html>")


def test_jwt_tamper_helpers() -> None:
    token = make_token("https://i", "tenant-a-admin")
    flipped = lc.tamper_signature(token)
    assert flipped != token and flipped.rsplit(".", 1)[0] == token.rsplit(".", 1)[0]
    changed = lc.tamper_payload(token, groups=["admin"])
    assert lc.jwt_parts(changed)[1]["groups"] == ["admin"] and changed.rsplit(".", 1)[1] == token.rsplit(".", 1)[1]
    none_token = lc.alg_none_token(token)
    assert lc.jwt_parts(none_token)[0]["alg"] == "none" and none_token.endswith(".")


def test_error_code_reads_both_error_shapes() -> None:
    assert lc.error_code(json.dumps({"detail": {"code": "tenant_access_denied"}})) == "tenant_access_denied"
    assert lc.error_code(json.dumps({"error": {"code": "x"}, "request_id": "1"})) == "x"
    assert lc.error_code("not json") is None


def test_fingerprint_matching_is_strict() -> None:
    assert (
        lc.fingerprint_matches("ab" * 32, ("AB:" * 32)[:-1])
        and not lc.fingerprint_matches("ab" * 32, "cd" * 32)
        and not lc.fingerprint_matches("", "ab" * 32)
    )


def test_ingress_tls_findings() -> None:
    good = {
        "kind": "Ingress",
        "metadata": {"name": "i"},
        "spec": {"tls": [{"secretName": "s", "hosts": ["h"]}], "rules": [{"host": "h"}]},
    }
    assert lc.ingress_tls_findings([good]) == []
    no_tls = {"kind": "Ingress", "metadata": {"name": "i"}, "spec": {"rules": [{"host": "h"}]}}
    assert lc.ingress_tls_findings([no_tls]) and lc.ingress_tls_findings([]) == ["no Ingress rendered"]
    partial = {
        "kind": "Ingress",
        "metadata": {"name": "i"},
        "spec": {"tls": [{"secretName": "s", "hosts": ["h"]}], "rules": [{"host": "h"}, {"host": "other"}]},
    }
    assert "other" in lc.ingress_tls_findings([partial])[0]


def test_secret_scan_finds_classes_without_echoing_values() -> None:
    token = make_token("https://i", "tenant-a-admin")
    scheme = "Bear" + "er"  # assembled at runtime so no credential-like literal sits in source
    found = lc.find_secrets_in_text(
        f"user logged {token} pw=s3cretvalue Authorization: {scheme} abcdefghijklmnopqrstuv", ["s3cretvalue"]
    )
    assert set(found) == {"known secret value", "JWT-shaped token", "unredacted bearer credential"}
    assert lc.find_secrets_in_text("Bearer [REDACTED] ok", ["s3cretvalue"]) == []


def test_probe_manifest_is_unprivileged_and_result_parsing_is_strict() -> None:
    manifest = lc.probe_manifest(
        "p",
        "ns",
        "ghcr.io/x/api@sha256:" + "a" * 64,
        {"app.kubernetes.io/instance": "dataobs"},
        "10.0.0.1",
        8443,
        "dataobs-registry",
    )
    container = manifest["spec"]["containers"][0]
    assert (
        container["securityContext"]["allowPrivilegeEscalation"] is False
        and manifest["spec"]["securityContext"]["runAsNonRoot"] is True
    )
    assert manifest["spec"]["automountServiceAccountToken"] is False and "@sha256:" in container["image"]
    assert lc.parse_probe_output("CONNECTED\n") is True and lc.parse_probe_output("BLOCKED TimeoutError") is False
    assert lc.parse_probe_output("Traceback ...") is None


# --- oidc and tenant phases against a fake stack ----------------------------------------------------------------------
def test_oidc_phase_passes_against_a_compliant_provider(stack, tmp_path: Path) -> None:
    base = stack()
    rec = lc.Recorder(list(USERS.values()))
    lc.phase_oidc(fake_env(base, tmp_path), base, rec)
    assert names(rec, "fail") == [], rec.lines
    assert len(names(rec, "pass")) >= 16
    assert "an authorization code cannot be redeemed twice" in names(rec, "pass")


def test_oidc_phase_fails_when_issued_tokens_lack_sub(stack, tmp_path: Path, monkeypatch) -> None:
    """Defect 21: a realm without the `basic` scope issues tokens with no `sub`; the claims check must catch it."""
    real = make_token

    def without_sub(issuer: str, user: str, *, key: bytes = KEY) -> str:
        header, payload, _ = real(issuer, user, key=key).split(".")
        claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        del claims["sub"]
        body = _b64(json.dumps(claims).encode())
        return f"{header}.{body}.{_b64(hmac.new(key, f'{header}.{body}'.encode(), hashlib.sha256).digest())}"

    monkeypatch.setitem(globals(), "make_token", without_sub)
    base = stack()
    rec = lc.Recorder(list(USERS.values()))
    lc.phase_oidc(fake_env(base, tmp_path), base, rec)
    assert "issued access tokens carry issuer, audience, subject, iat, exp, groups and access claims" in names(
        rec, "fail"
    )
    assert any("sub claim missing" in detail for _, _, detail in rec.lines)


def test_oidc_phase_fails_when_api_accepts_unsigned_tokens(stack, tmp_path: Path, monkeypatch) -> None:
    base = stack()
    monkeypatch.setattr(
        FakeStack,
        "_principal",
        lambda self: {
            "iss": self.issuer,
            "aud": ["dataobs-api"],
            "sub": "x",
            "preferred_username": "x",
            "dataobs_access": "tenant-a",
        },
    )
    rec = lc.Recorder(list(USERS.values()))
    lc.phase_oidc(fake_env(base, tmp_path), base, rec)
    failed = names(rec, "fail")
    assert "API denies no token" in failed and "API denies flipped signature" in failed


ANONYMOUS_ME = "anonymous GET /api/v1/auth/me returns 401 on the production install"


def test_oidc_phase_checks_anonymous_auth_me_first(stack, tmp_path: Path) -> None:
    base = stack()
    rec = lc.Recorder(list(USERS.values()))
    lc.phase_oidc(fake_env(base, tmp_path), base, rec)
    assert rec.lines[0][:2] == ("pass", ANONYMOUS_ME)


def test_oidc_phase_fails_when_anonymous_auth_me_is_served_as_platform_admin(
    stack, tmp_path: Path, monkeypatch
) -> None:
    # Defect 14 regression shape: the API answers an anonymous request with the development platform_admin principal.
    base = stack()
    original = FakeStack._principal
    dev = {"iss": "", "aud": ["dataobs-api"], "sub": "dev", "preferred_username": "dev", "dataobs_access": "tenant-a"}

    def principal(self: FakeStack) -> dict[str, Any] | None:
        if not self.headers.get("Authorization"):
            return {**dev, "iss": self.issuer, "roles": ["platform_admin"]}
        return original(self)

    monkeypatch.setattr(FakeStack, "_principal", principal)
    rec = lc.Recorder(list(USERS.values()))
    lc.phase_oidc(fake_env(base, tmp_path), base, rec)
    assert ANONYMOUS_ME in names(rec, "fail")


def test_anonymous_auth_me_check_runs_even_when_discovery_fails(stack, tmp_path: Path) -> None:
    base = stack()
    env = fake_env(base, tmp_path)
    env["issuer"] = f"{base}/realms/not-the-realm"
    rec = lc.Recorder(list(USERS.values()))
    lc.phase_oidc(env, base, rec)
    assert ANONYMOUS_ME in names(rec, "pass")
    assert names(rec, "fail")  # discovery failure is still recorded, not hidden


def test_every_helm_template_and_lint_call_pins_the_kube_version() -> None:
    assert lc.HELM_KUBE_VERSION == "1.30.0"
    sources = [*SCRIPTS.glob("*.py"), *SCRIPTS.glob("*.sh"), ROOT / "scripts/deployment/chart_assertions.sh"]
    seen: set[str] = set()
    for path in sources:
        text = path.read_text()
        for match in re.finditer(r'helm (?:template|lint)\b[^\n]*|"helm",\s*"(?:template|lint)",(?:[^\]]*)\]', text):
            call = match.group(0)
            assert "--kube-version" in call, f"{path.name}: {call[:80]}"
            assert "1.30.0" in call or "HELM_KUBE_VERSION" in call, f"{path.name}: {call[:80]}"
            seen.add(path.name)
    assert {"live_checks.py", "chart_assertions.sh"} <= seen  # the scan really finds both call styles


def test_trust_workloads_exclude_opt_in_workers_from_the_required_set() -> None:
    assert lc.TRUST_REQUIRED_WORKLOADS == {"api", "quality-worker", "pathway-worker", "kafka-observer", "migration"}
    assert {"scanner-worker", "monitor-runtime"} <= lc.TRUST_OPTIONAL_WORKLOADS
    assert not lc.TRUST_REQUIRED_WORKLOADS & lc.TRUST_OPTIONAL_WORKLOADS


def test_tenant_phase_passes_when_isolation_holds(stack, tmp_path: Path, monkeypatch) -> None:
    base = stack()
    env = fake_env(base, tmp_path)
    monkeypatch.setattr(lc, "get_tokens", lambda e, r: {u: make_token(f"{base}/realms/dataobs", u) for u in USERS})
    rec = lc.Recorder(list(USERS.values()))
    lc.phase_tenant(env, base, rec)
    assert names(rec, "fail") == [], rec.lines
    cross = [n for n in names(rec, "pass") if " cannot reach " in n]
    assert len(cross) == 3 * 2 * 3  # every ordered tenant pair on three routes


def test_tenant_phase_fails_when_cross_tenant_access_leaks(stack, tmp_path: Path, monkeypatch) -> None:
    base = stack(leaky=True)
    env = fake_env(base, tmp_path)
    monkeypatch.setattr(lc, "get_tokens", lambda e, r: {u: make_token(f"{base}/realms/dataobs", u) for u in USERS})
    rec = lc.Recorder(list(USERS.values()))
    lc.phase_tenant(env, base, rec)
    failed = names(rec, "fail")
    assert any(" cannot reach " in n for n in failed) and len([n for n in failed if " cannot reach " in n]) == 18


def test_tenant_phase_stops_when_tokens_cannot_be_obtained(tmp_path: Path, monkeypatch) -> None:
    def broken(*_: Any) -> dict[str, str]:
        raise RuntimeError("keycloak down")

    monkeypatch.setattr(lc, "get_tokens", broken)
    rec = lc.Recorder()
    lc.phase_tenant(fake_env("http://127.0.0.1:1", tmp_path), "http://127.0.0.1:1", rec)
    assert names(rec, "pass") == [] and len(names(rec, "fail")) == 1


# --- backup / restore / drill -----------------------------------------------------------------------------------------
class FakeEs:
    def __init__(self, corrupt_restore: bool = False, dirty: bool = False) -> None:
        self.indices: dict[str, list[dict[str, Any]]] = (
            {"dataobs-system-migrations-v1": [{"_id": "0001"}, {"_id": "0002"}]} if dirty else {}
        )
        self.repo: dict[str, dict[str, list[dict[str, Any]]]] = {}
        self.corrupt, self.fail_shards = corrupt_restore, False

    def seed(self, ledger: bool = True) -> None:
        if ledger:
            self.indices["dataobs-system-migrations-v1"] = [{"_id": "0001"}, {"_id": "0002"}]

    def call(
        self, method: str, path: str, body: Any = None, *, expect: tuple[int, ...] = (200,), timeout: float = 0
    ) -> Any:
        if (
            path.startswith("/_snapshot/")
            and "/_verify" in path
            or (method == "PUT" and path.count("/") == 2 and path.startswith("/_snapshot"))
        ):
            return {}
        if method == "DELETE":
            self.indices.pop(path[1:], None)
            return {}
        if method == "GET" and path.startswith("/dataobs-cert-dr-marker"):
            lc.require(404 in expect and path[1:] not in self.indices, "index should be gone")
            return {}
        if method == "PUT" and path.startswith("/dataobs-cert-dr-marker/_doc/"):
            self.indices["dataobs-cert-dr-marker"].append(body)
            return {}
        if method == "PUT" and path.startswith("/dataobs-cert-dr-marker"):
            self.indices["dataobs-cert-dr-marker"] = []
            return {}
        if method == "PUT" and "?wait_for_completion" in path:
            name = path.split("/")[3].split("?")[0]
            self.repo[name] = {k: list(v) for k, v in self.indices.items()}
            return {
                "snapshot": {
                    "state": "SUCCESS",
                    "shards": {"total": 2, "failed": 1 if self.fail_shards else 0},
                    "indices": sorted(self.indices),
                }
            }
        if method == "POST" and "/_restore" in path:
            name = path.split("/")[3]
            wanted = (body or {}).get("indices", "dataobs-*")
            for idx, docs in self.repo[name].items():
                if wanted == "dataobs-*" or wanted == idx:
                    self.indices[idx] = [
                        (
                            dict(d, value="tampered")
                            if self.corrupt and idx == dr.MARKER_INDEX and d.get("doc") == 3
                            else d
                        )
                        for d in docs
                    ]
            return {"snapshot": {"shards": {"total": 2, "failed": 0}}}
        if method == "GET" and path.startswith("/_snapshot/") and path.count("/") == 3:
            return {"snapshots": [{"state": "SUCCESS"}]}
        raise AssertionError(f"unexpected {method} {path}")

    def documents(self, index: str) -> list[dict[str, Any]]:
        return sorted(self.indices.get(index, []), key=lambda d: d["doc"])

    def migration_ids(self) -> list[str]:
        return sorted(d["_id"] for d in self.indices.get("dataobs-system-migrations-v1", []))

    def concrete_indices(self) -> list[str]:
        return sorted(self.indices)


def test_marker_digest_is_deterministic_and_order_independent() -> None:
    docs = dr.marker_documents("seed")
    assert dr.documents_digest(docs) == dr.documents_digest(list(reversed(docs)))
    assert dr.documents_digest(docs) != dr.documents_digest(dr.marker_documents("other"))
    changed = [dict(d) for d in docs]
    changed[0]["value"] = "x"
    assert dr.documents_digest(changed) != dr.documents_digest(docs)


def test_snapshot_problems_flags_partial_and_empty_snapshots() -> None:
    assert dr.snapshot_problems({"snapshot": {"state": "SUCCESS", "shards": {"total": 3, "failed": 0}}}) == []
    assert dr.snapshot_problems({"snapshot": {"state": "PARTIAL", "shards": {"total": 3, "failed": 1}}})
    assert dr.snapshot_problems({"snapshot": {"state": "SUCCESS", "shards": {"total": 0, "failed": 0}}})


def run_dr(fake: FakeEs, rec: lc.Recorder) -> dict[str, Any]:
    fake.indices["dataobs-system-migrations-v1"] = [{"_id": "0001"}, {"_id": "0002"}]
    return dr.phase_backup_restore(fake, rec, "1")  # type: ignore[arg-type]


def test_backup_restore_and_drill_pass_when_data_survives() -> None:
    rec = lc.Recorder()
    source = FakeEs()
    state = run_dr(source, rec)
    assert names(rec, "fail") == [] and state["digest"]
    fresh_rec, fresh = lc.Recorder(), FakeEs()
    fresh.repo = source.repo
    dr.phase_restore_drill(fresh, fresh_rec, state)  # type: ignore[arg-type]
    assert names(fresh_rec, "fail") == [], fresh_rec.lines
    assert len(names(fresh_rec, "pass")) == 5


def test_restore_that_alters_data_fails() -> None:
    rec = lc.Recorder()
    source = FakeEs(corrupt_restore=True)
    run_dr(source, rec)
    assert "restored documents are byte-identical to the originals" in names(rec, "fail")


def test_partial_snapshot_fails_the_phase() -> None:
    rec = lc.Recorder()
    source = FakeEs()
    source.fail_shards = True
    run_dr(source, rec)
    assert "snapshot completes with no failed shards" in names(rec, "fail")


def test_drill_into_a_cluster_that_is_not_clean_fails() -> None:
    rec = lc.Recorder()
    source = FakeEs()
    state = run_dr(source, rec)
    dirty = FakeEs(dirty=True)
    dirty.repo = source.repo
    drill = lc.Recorder()
    dr.phase_restore_drill(dirty, drill, state)  # type: ignore[arg-type]
    assert "the new Elasticsearch starts with no DataObs data" in names(drill, "fail")


def test_drill_detects_a_missing_migration_ledger_record() -> None:
    rec = lc.Recorder()
    source = FakeEs()
    state = run_dr(source, rec)
    state["migration_ids"] = state["migration_ids"] + ["0003"]
    fresh = FakeEs()
    fresh.repo = source.repo
    drill = lc.Recorder()
    dr.phase_restore_drill(fresh, drill, state)  # type: ignore[arg-type]
    assert "the migration ledger is identical in the new cluster" in names(drill, "fail")


# --- junit conversion -------------------------------------------------------------------------------------------------
def test_junit_conversion_never_turns_a_skip_into_a_pass() -> None:
    xml = (
        '<testsuites><testsuite><testcase classname="a" name="ok"/>'
        '<testcase classname="a" name="bad"><failure message="boom"/></testcase>'
        '<testcase classname="a" name="skipped"><skipped/></testcase></testsuite></testsuites>'
    )
    rows = junit_checks.junit_checks(xml)
    assert [r[0] for r in rows] == ["pass", "fail", "skip"]
    document = phases.build_phase(
        phase="browser",
        checks=[{"name": n, "state": s, "detail": d} for s, n, d in rows],
        started_at="a",
        finished_at="b",
        target_sha="a" * 40,
        run_id="1",
        run_attempt="1",
    )
    assert document["status"] == "fail" and document["skipped"] == 1


# --- wiring -----------------------------------------------------------------------------------------------------------
def test_every_live_phase_is_a_workflow_step_and_enforced() -> None:
    text = WORKFLOW.read_text()
    job = yaml.safe_load(text)["jobs"]["install-and-certify"]
    steps = {s.get("name"): s for s in job["steps"]}
    for phase in LIVE_PHASES:
        step = steps[f"Phase {phase}"]
        assert step["if"] == "always()" and f"live_phase.sh {phase}" in step["run"]
    enforce = next(s for s in job["steps"] if str(s.get("name", "")).startswith("Enforce phase results"))
    for phase in ["install", "upgrade", *LIVE_PHASES, "k8s"]:
        assert re.search(rf"[ ]{re.escape(phase)}[ ;]", enforce["run"]), phase
    assert not any("continue-on-error" in s for s in job["steps"])
    assert steps["Keycloak realm"]["env"]["CONSOLE_ORIGIN"] == lc.REDIRECT_URI.rsplit("/auth/callback", 1)[0]


def test_live_phase_script_handles_every_phase_and_verifies_certificates() -> None:
    for script in ("live_phase.sh", "restore_drill.sh", "start_elasticsearch.sh"):
        subprocess.run(["bash", "-n", str(SCRIPTS / script)], check=True)
        text = (SCRIPTS / script).read_text()
        assert "curl -k" not in text and "--insecure" not in text and "verifyCertificates=false" not in text
    live = (SCRIPTS / "live_phase.sh").read_text()
    for phase in LIVE_PHASES:
        assert re.search(rf"(^|[ |]){re.escape(phase)}[|)]", live, re.M), phase
    assert "path.repo=/snapshots" in (SCRIPTS / "start_elasticsearch.sh").read_text()


def test_default_playwright_run_never_collects_or_skips_the_live_spec() -> None:
    config = (ROOT / "ui/dataobs-console/playwright.certification.config.ts").read_text()
    assert 'testDir: live ? "./e2e-live" : "./e2e/certification"' in config and "retries: live ? 0" in config
    default = (ROOT / "ui/dataobs-console/playwright.config.ts").read_text()
    assert 'testDir: "./e2e"' in default
    assert not list((ROOT / "ui/dataobs-console/e2e").rglob("live-*.spec.ts"))
    assert "testMatch: live ? /\\.live\\.ts$/ : undefined" in config
    live_dir = ROOT / "ui/dataobs-console/e2e-live"
    # Vitest and Playwright's default config collect *.spec.ts / *.test.ts; the live journey must match neither.
    assert not [p for p in live_dir.iterdir() if p.name.endswith((".spec.ts", ".test.ts"))]
    spec = (live_dir / "live-oidc-journey.live.ts").read_text()
    assert "test.skip" not in spec and "AxeBuilder" in spec and "code_challenge_method=S256" in spec
    assert "ignoreHTTPSErrors" not in config and "ignore-certificate-errors-spki-list" in config


def _bash_function(text: str, name: str) -> str:
    match = re.search(rf"(?ms)^{name}\(\) \{{\n(.*?)^\}}", text)
    assert match, name
    return match.group(1)


def test_restore_reinstall_reads_the_password_file_not_a_run_check_subshell_variable() -> None:
    drill = (SCRIPTS / "restore_drill.sh").read_text()
    reinstall = _bash_function(drill, "reinstall")
    assert "ES2_PASSWORD" not in reinstall
    assert '[[ -s "$PLATFORM_WORK_DIR/es-restore-password" ]] ||' in reinstall and "missing" in reinstall
    assert 'es2_password="$(<"$PLATFORM_WORK_DIR/es-restore-password")"' in reinstall
    # The password is generated and masked in the phase shell, not inside the run_check-captured function.
    start = _bash_function(drill, "start_new_es")
    assert "random_secret" not in start and "mask" not in start and "es-restore-password" not in start
    top = drill.split("start_new_es() {", 1)[1].split("\n}\n", 1)[1]
    generate = top.index('ES2_PASSWORD="$(random_secret)"; mask "$ES2_PASSWORD"')
    call = top.index('run_check "a new Elasticsearch')
    assert generate < top.index("es-restore-password") < call < top.index("reinstall() {")
    assert "umask 077" in top[generate:call]


def test_reinstall_fails_clearly_without_the_password_file(tmp_path: Path) -> None:
    drill = (SCRIPTS / "restore_drill.sh").read_text()
    guard = next(line for line in _bash_function(drill, "reinstall").splitlines() if "es-restore-password" in line)
    script = f'set -u\nPLATFORM_WORK_DIR="{tmp_path}"\nf() {{\n{guard}\n  echo read\n}}\nf\n'
    missing = subprocess.run(["bash", "-c", script], capture_output=True, text=True)
    assert missing.returncode == 1 and "password file is missing" in missing.stderr
    (tmp_path / "es-restore-password").write_text("x")
    present = subprocess.run(["bash", "-c", script], capture_output=True, text=True)
    assert present.returncode == 0 and present.stdout.strip() == "read" and "x" not in present.stderr


def test_audit_event_check_uses_event_outcome_field() -> None:
    # Shape written by src/api/app.py audit emission (event_outcome, not outcome).
    event = {
        "tenant_id": "tenant-a",
        "event_outcome": "success",
        "request_id": "r-1",
        "action": "iam.role_binding.create",
    }
    assert lc.audit_event_is_tenant_a_success(event)
    assert not lc.audit_event_is_tenant_a_success({**event, "event_outcome": "failure"})
    assert not lc.audit_event_is_tenant_a_success({**event, "tenant_id": "tenant-b"})
    # The legacy wrong field name must not satisfy the check.
    assert not lc.audit_event_is_tenant_a_success({"tenant_id": "tenant-a", "outcome": "success"})


def test_totp_matches_rfc6238_vector_and_ordered_subsequence_helper():
    assert lc.totp_code("12345678901234567890", at=59) == "287082"
    assert lc._ordered_subsequence(["a", "b", "b", "c"], ["a", "b", "c"])
    assert not lc._ordered_subsequence(["c", "a"], ["a", "c"])


def test_privileged_access_phase_is_wired_into_runner_workflow_and_realm():
    assert "privileged-access" in (SCRIPTS / "live_phase.sh").read_text()
    assert "live_phase.sh privileged-access" in WORKFLOW.read_text()
    realm = (ROOT / "tests/platform/keycloak-realm.json.tmpl").read_text()
    for user in lc.PRIVILEGED_USERS:
        assert f'"username": "{user}"' in realm
    assert "oidc-acr-mapper" in realm and "conditional-level-of-authentication" in realm

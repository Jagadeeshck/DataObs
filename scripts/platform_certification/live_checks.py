#!/usr/bin/env python3
"""Live-deployment security checks for the platform install-and-certify job (stdlib only).

Each subcommand runs one phase against the running stack and appends ``<state>\\t<name>\\t<detail>`` lines to the
phase checks file consumed by ``phases.py``. A check that raises is recorded as ``fail``; nothing is skipped and no
check result is derived from source files. Secrets and issued tokens are scrubbed from every recorded detail.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import html
import http.cookiejar
import json
import re
import secrets
import ssl
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Callable

REDIRECT_URI = "http://127.0.0.1:18081/auth/callback"
CLIENT_ID = "dataobs-console"
AUDIENCE = "dataobs-api"
# Every Helm render/lint call targets the certified Kind Kubernetes version (bootstrap_kind.sh, k8s_report.py).
HELM_KUBE_VERSION = "1.30.0"
# Workloads that must carry the Elasticsearch CA trust env. scanner-worker and monitor-runtime are opt-in (outside the
# v1.0.0 supported set) and are checked only when an operator enabled them.
TRUST_REQUIRED_WORKLOADS = frozenset({"api", "quality-worker", "pathway-worker", "kafka-observer", "migration"})
TRUST_OPTIONAL_WORKLOADS = frozenset({"scanner-worker", "monitor-runtime"})
JWT_RE = re.compile(r"eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]*")
TENANTS = {"tenant-a": "tenant-a-admin", "tenant-b": "tenant-b-operator", "tenant-c": "tenant-c-viewer"}
USER_PASSWORD_KEYS = {
    "platform-admin": "PASSWORD_PLATFORM_ADMIN",
    "tenant-a-admin": "PASSWORD_TENANT_A",
    "tenant-b-operator": "PASSWORD_TENANT_B",
    "tenant-c-viewer": "PASSWORD_TENANT_C",
}


# --- recording ---------------------------------------------------------------------------------------------------
class Recorder:
    """Collects check results. ``run`` never lets an exception escape, so a failure cannot abort later checks."""

    def __init__(self, secrets_to_scrub: list[str] | None = None) -> None:
        self.secrets: list[str] = [s for s in (secrets_to_scrub or []) if s and len(s) >= 6]
        self.lines: list[tuple[str, str, str]] = []

    def add_secret(self, value: str | None) -> None:
        if value and len(value) >= 6 and value not in self.secrets:
            self.secrets.append(value)

    def scrub(self, text: str) -> str:
        text = JWT_RE.sub("[REDACTED-JWT]", str(text))
        for value in self.secrets:
            text = text.replace(value, "[REDACTED]")
        return re.sub(r"\s+", " ", text).strip()[:300]

    def run(self, name: str, fn: Callable[[], Any]) -> bool:
        try:
            detail = fn()
        except Exception as exc:  # noqa: BLE001 - every failure, including unexpected ones, is a failed check
            self.lines.append(("fail", name, self.scrub(f"{type(exc).__name__}: {exc}")))
            return False
        self.lines.append(("pass", name, self.scrub(detail) if isinstance(detail, str) else ""))
        return True

    def write(self, path: Path) -> None:
        with path.open("a") as handle:
            for state, name, detail in self.lines:
                handle.write(f"{state}\t{self.scrub(name)}\t{detail}\n")

    @property
    def failed(self) -> int:
        return sum(1 for state, _, _ in self.lines if state == "fail")


def require(condition: object, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def audit_event_is_tenant_a_success(event: dict[str, Any]) -> bool:
    """Security events carry the outcome in ``event_outcome`` (see elastic_store manifest and api app)."""
    return event.get("tenant_id") == "tenant-a" and event.get("event_outcome") == "success"


# --- HTTP --------------------------------------------------------------------------------------------------------
class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_args: Any, **_kwargs: Any) -> None:
        return None


def http_request(
    method: str,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    body: bytes | None = None,
    context: ssl.SSLContext | None = None,
    timeout: float = 20.0,
    opener: urllib.request.OpenerDirector | None = None,
) -> tuple[int, dict[str, str], str]:
    """Return ``(status, lower-cased headers, text)``; HTTP error statuses are returned, transport errors raise."""
    request = urllib.request.Request(url, data=body, method=method, headers=headers or {})
    if opener is None:
        handlers: list[Any] = [_NoRedirect()]
        if context is not None:
            handlers.append(urllib.request.HTTPSHandler(context=context))
        opener = urllib.request.build_opener(*handlers)
    try:
        with opener.open(request, timeout=timeout) as response:
            return (
                response.status,
                {k.lower(): v for k, v in response.headers.items()},
                response.read().decode("utf-8", "replace"),
            )
    except urllib.error.HTTPError as err:
        return err.code, {k.lower(): v for k, v in err.headers.items()}, err.read().decode("utf-8", "replace")


def run_context(ca_file: Path) -> ssl.SSLContext:
    return ssl.create_default_context(cafile=str(ca_file))


def find_code(payload: Any) -> str | None:
    """Find the machine reason code in either ``{"detail": {"code": ..}}`` or ``{"error": {"code": ..}}`` bodies."""
    if isinstance(payload, dict):
        if isinstance(payload.get("code"), str):
            return payload["code"]
        for value in payload.values():
            found = find_code(value)
            if found:
                return found
    return None


def error_code(text: str) -> str | None:
    try:
        return find_code(json.loads(text))
    except ValueError:
        return None


# --- JWT helpers (inspection and tamper cases only; signatures are verified by the API, never here) --------------------
def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _b64url_decode(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def jwt_parts(token: str) -> tuple[dict[str, Any], dict[str, Any], str]:
    header, payload, signature = token.split(".")
    return json.loads(_b64url_decode(header)), json.loads(_b64url_decode(payload)), signature


def _compose(header: dict[str, Any], payload: dict[str, Any], signature: str) -> str:
    encode = lambda doc: _b64url(json.dumps(doc, separators=(",", ":")).encode())  # noqa: E731
    return f"{encode(header)}.{encode(payload)}.{signature}"


def tamper_signature(token: str) -> str:
    header, payload, signature = token.split(".")
    flipped = ("A" if signature[:1] != "A" else "B") + signature[1:]
    return f"{header}.{payload}.{flipped}"


def tamper_payload(token: str, **changes: Any) -> str:
    """Change claims but keep the original signature."""
    header, payload, signature = jwt_parts(token)
    return _compose(header, {**payload, **changes}, signature)


def alg_none_token(token: str) -> str:
    _, payload, _ = jwt_parts(token)
    return _compose({"alg": "none", "typ": "JWT"}, payload, "")


# --- Authorization Code + PKCE against Keycloak -------------------------------------------------------------------------
def pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(48)
    return verifier, _b64url(hashlib.sha256(verifier.encode()).digest())


class _LoginForm(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.action: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        if (
            tag == "form"
            and self.action is None
            and (values.get("id") == "kc-form-login" or "login-actions" in (values.get("action") or ""))
        ):
            self.action = html.unescape(values.get("action") or "")


def parse_login_form(page: str) -> str:
    parser = _LoginForm()
    parser.feed(page)
    if not parser.action:
        raise ValueError("login form not found in identity provider response")
    return parser.action


class OidcClient:
    def __init__(
        self, issuer: str, context: ssl.SSLContext, client_id: str = CLIENT_ID, redirect_uri: str = REDIRECT_URI
    ) -> None:
        self.issuer, self.context, self.client_id, self.redirect_uri = (
            issuer.rstrip("/"),
            context,
            client_id,
            redirect_uri,
        )
        status, _, text = http_request("GET", f"{self.issuer}/.well-known/openid-configuration", context=context)
        require(status == 200, f"discovery returned {status}")
        self.discovery = json.loads(text)

    def _opener(self) -> urllib.request.OpenerDirector:
        jar = http.cookiejar.CookieJar()
        return urllib.request.build_opener(
            _NoRedirect(), urllib.request.HTTPCookieProcessor(jar), urllib.request.HTTPSHandler(context=self.context)
        )

    def authorize_url(
        self, challenge: str, method: str = "S256", redirect_uri: str | None = None, state: str = "st"
    ) -> str:
        query = {
            "client_id": self.client_id,
            "response_type": "code",
            "scope": "openid",
            "redirect_uri": redirect_uri or self.redirect_uri,
            "state": state,
            "nonce": secrets.token_urlsafe(12),
            "code_challenge": challenge,
            "code_challenge_method": method,
        }
        return f"{self.discovery['authorization_endpoint']}?{urllib.parse.urlencode(query)}"

    def authorize(self, username: str, password: str, challenge: str, *, state: str = "st") -> str:
        """Run the login form and return the authorization code from the redirect (never follows it)."""
        opener = self._opener()
        status, _, page = http_request("GET", self.authorize_url(challenge, state=state), opener=opener)
        require(status == 200, f"authorization endpoint returned {status}")
        action = parse_login_form(page)
        form = urllib.parse.urlencode({"username": username, "password": password, "credentialId": ""}).encode()
        status, headers, _ = http_request(
            "POST", action, headers={"Content-Type": "application/x-www-form-urlencoded"}, body=form, opener=opener
        )
        require(status == 302, f"login did not redirect (status {status})")
        location = headers.get("location", "")
        require(location.startswith(self.redirect_uri), "login redirected outside the registered redirect URI")
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(location).query)
        require(query.get("state") == [state], "state not echoed")
        require("code" in query, f"no authorization code in redirect ({sorted(query)})")
        return query["code"][0]

    def exchange(self, code: str, verifier: str | None) -> tuple[int, dict[str, Any]]:
        fields = {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": self.redirect_uri,
            "client_id": self.client_id,
        }
        if verifier is not None:
            fields["code_verifier"] = verifier
        status, _, text = http_request(
            "POST",
            self.discovery["token_endpoint"],
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            body=urllib.parse.urlencode(fields).encode(),
            context=self.context,
        )
        try:
            return status, json.loads(text)
        except ValueError:
            return status, {}

    def login(self, username: str, password: str) -> str:
        verifier, challenge = pkce_pair()
        status, tokens = self.exchange(self.authorize(username, password, challenge), verifier)
        require(status == 200 and "access_token" in tokens, f"token exchange failed ({status})")
        return tokens["access_token"]


# --- environment -------------------------------------------------------------------------------------------------
def load_env(work_dir: Path) -> dict[str, Any]:
    keycloak = json.loads((work_dir / "keycloak.json").read_text())
    elasticsearch = json.loads((work_dir / "elasticsearch.json").read_text())
    passwords: dict[str, str] = {}
    for line in (work_dir / "keycloak-users.env").read_text().splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            passwords[key] = value
    return {
        "work_dir": work_dir,
        "ca_file": work_dir / "tls" / "ca.crt",
        "issuer": keycloak["issuer"],
        "keycloak_ip": keycloak["address"],
        "es_ip": elasticsearch["address"],
        "es_fingerprint": elasticsearch["ca_fingerprint_sha256"],
        "es_password": (work_dir / "es-password").read_text().strip(),
        "users": {user: passwords[key] for user, key in USER_PASSWORD_KEYS.items()},
    }


def make_recorder(env: dict[str, Any]) -> Recorder:
    return Recorder([env["es_password"], *env["users"].values()])


def get_tokens(env: dict[str, Any], rec: Recorder) -> dict[str, str]:
    client = OidcClient(env["issuer"], run_context(env["ca_file"]))
    tokens = {user: client.login(user, password) for user, password in env["users"].items()}
    for token in tokens.values():
        rec.add_secret(token)
    return tokens


def api(
    env_api: str,
    path: str,
    token: str | None = None,
    *,
    method: str = "GET",
    tenant: str | None = None,
    extra: dict[str, str] | None = None,
    body: Any = None,
) -> tuple[int, str]:
    headers = dict(extra or {})
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if tenant is not None:
        headers["X-DataObs-Tenant"] = tenant
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    status, _, text = http_request(method, f"{env_api}{path}", headers=headers, body=data)
    return status, text


# --- phase: oidc -------------------------------------------------------------------------------------------------
def phase_oidc(env: dict[str, Any], api_url: str, rec: Recorder) -> None:
    context = run_context(env["ca_file"])
    holder: dict[str, Any] = {}

    def anonymous_me() -> str:
        # Defect 14: a production install served anonymous requests as the development platform_admin principal.
        # Runs before any identity-provider step so it is evaluated even when discovery or login fails.
        status, text = api(api_url, "/api/v1/auth/me")
        require(status == 401, f"anonymous GET /api/v1/auth/me returned {status}, expected 401")
        require("platform_admin" not in text, "anonymous response names platform_admin")
        return "401, no principal"

    rec.run("anonymous GET /api/v1/auth/me returns 401 on the production install", anonymous_me)

    def discovery() -> str:
        holder["client"] = OidcClient(env["issuer"], context)
        doc = holder["client"].discovery
        require(doc["issuer"] == env["issuer"], "issuer mismatch")
        require("S256" in doc.get("code_challenge_methods_supported", []), "PKCE S256 not advertised")
        return "issuer and S256 advertised"

    if not rec.run("discovery advertises the pinned issuer and PKCE S256", discovery):
        return
    client: OidcClient = holder["client"]
    tokens: dict[str, str] = {}

    def logins() -> str:
        for user, password in env["users"].items():
            tokens[user] = client.login(user, password)
            rec.add_secret(tokens[user])
        return f"{len(tokens)} users completed Authorization Code + PKCE"

    if not rec.run("Authorization Code + PKCE login succeeds for every realm user", logins):
        return

    def claims() -> str:
        for user, token in tokens.items():
            _, payload, _ = jwt_parts(token)
            aud = payload.get("aud")
            require(payload.get("iss") == env["issuer"], f"{user}: iss")
            require(AUDIENCE in ([aud] if isinstance(aud, str) else aud or []), f"{user}: aud")
            # Claim names only in messages: the API requires sub, exp, iat, iss and aud (Defect 21: sub was missing).
            subject = payload.get("sub")
            require(isinstance(subject, str) and bool(subject), f"{user}: sub claim missing")
            require(all(isinstance(payload.get(c), int) for c in ("iat", "exp")), f"{user}: iat/exp claim missing")
            require(payload.get("groups"), f"{user}: groups claim missing")
            require("dataobs_access" in payload, f"{user}: dataobs_access claim missing")
            require(payload["exp"] > payload["iat"], f"{user}: exp")
        return "iss, aud, sub, iat, exp, groups, dataobs_access present"

    rec.run("issued access tokens carry issuer, audience, subject, iat, exp, groups and access claims", claims)

    def wrong_verifier() -> str:
        verifier, challenge = pkce_pair()
        code = client.authorize("tenant-a-admin", env["users"]["tenant-a-admin"], challenge)
        status, _ = client.exchange(code, pkce_pair()[0])
        require(status == 400, f"wrong code_verifier returned {status}")
        return "400"

    rec.run("token exchange with a wrong code_verifier is refused", wrong_verifier)

    def missing_verifier() -> str:
        _, challenge = pkce_pair()
        code = client.authorize("tenant-a-admin", env["users"]["tenant-a-admin"], challenge)
        status, _ = client.exchange(code, None)
        require(status == 400, f"missing code_verifier returned {status}")
        return "400"

    rec.run("token exchange without a code_verifier is refused", missing_verifier)

    def replay() -> str:
        verifier, challenge = pkce_pair()
        code = client.authorize("tenant-a-admin", env["users"]["tenant-a-admin"], challenge)
        first, _ = client.exchange(code, verifier)
        second, _ = client.exchange(code, verifier)
        require(first == 200 and second == 400, f"first={first} second={second}")
        return "second use refused"

    rec.run("an authorization code cannot be redeemed twice", replay)

    def plain_method() -> str:
        verifier, _ = pkce_pair()
        status, _, text = http_request("GET", client.authorize_url(verifier, method="plain"), opener=client._opener())
        require("login-actions" not in text and "kc-form-login" not in text, "plain PKCE accepted a login form")
        require(status in (302, 400), f"status {status}")
        return f"status {status}, no login form"

    rec.run("PKCE method plain is refused", plain_method)

    def bad_redirect() -> str:
        _, challenge = pkce_pair()
        url = client.authorize_url(challenge, redirect_uri="https://evil.example.invalid/cb")
        status, _, text = http_request("GET", url, opener=client._opener())
        require(status in (302, 400) and "kc-form-login" not in text, f"status {status}")
        return f"status {status}"

    rec.run("an unregistered redirect URI is refused", bad_redirect)

    def password_grant() -> str:
        body = urllib.parse.urlencode(
            {
                "grant_type": "password",
                "client_id": CLIENT_ID,
                "username": "tenant-a-admin",
                "password": env["users"]["tenant-a-admin"],
            }
        ).encode()
        status, _, _ = http_request(
            "POST",
            client.discovery["token_endpoint"],
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            body=body,
            context=context,
        )
        require(status in (400, 401), f"direct password grant returned {status}")
        return str(status)

    rec.run("direct password grant is disabled for the console client", password_grant)

    token = tokens["tenant-a-admin"]

    def valid_token() -> str:
        status, text = api(api_url, "/api/v1/auth/me", token)
        require(status == 200, f"valid token returned {status}")
        me = json.loads(text)
        require(me["subject"] == jwt_parts(token)[1]["sub"], "subject does not match token")
        require(me["authentication_provider"] == "oidc", "provider is not oidc")
        return "200, subject matches token sub"

    rec.run("API accepts a valid token and binds the principal to its subject", valid_token)

    denial_cases = {
        "no token": lambda: api(api_url, "/api/v1/auth/me"),
        "garbage token": lambda: api(api_url, "/api/v1/auth/me", "not-a-jwt"),
        "flipped signature": lambda: api(api_url, "/api/v1/auth/me", tamper_signature(token)),
        "modified groups claim with the original signature": lambda: api(
            api_url, "/api/v1/auth/me", tamper_payload(token, groups=["dataobs-platform-admins"])
        ),
        "alg none": lambda: api(api_url, "/api/v1/auth/me", alg_none_token(token)),
        "modified issuer claim (signature no longer valid)": lambda: api(
            api_url, "/api/v1/auth/me", tamper_payload(token, iss="https://evil.example.invalid/realms/dataobs")
        ),
        "modified audience claim (signature no longer valid)": lambda: api(
            api_url, "/api/v1/auth/me", tamper_payload(token, aud="another-api")
        ),
        "modified expiry claim (signature no longer valid)": lambda: api(
            api_url, "/api/v1/auth/me", tamper_payload(token, exp=1)
        ),
        "oversized header": lambda: api(api_url, "/api/v1/auth/me", extra={"Authorization": "Bearer " + "A" * 20000}),
    }
    for name, call in denial_cases.items():

        def denied(call: Callable[[], tuple[int, str]] = call, name: str = name) -> str:
            status, _ = call()
            require(status == 401, f"{name} returned {status}")
            return "401"

        rec.run(f"API denies {name}", denied)


# --- phase: tenant -----------------------------------------------------------------------------------------------
MALFORMED_SELECTORS = [
    "*",
    "../tenant-b",
    "tenant-a,tenant-b",
    "tenant-a%0d%0aX-Injected:1",
    "t" * 200,
    "tenant a",
    "'; DROP--",
]


def phase_tenant(env: dict[str, Any], api_url: str, rec: Recorder) -> None:
    tokens: dict[str, str] = {}
    if not rec.run(
        "tokens obtained for tenant A, B, C and the platform administrator",
        lambda: tokens.update(get_tokens(env, rec)) or "4 tokens",
    ):
        return
    by_tenant = {tenant: tokens[user] for tenant, user in TENANTS.items()}
    for tenant, token in by_tenant.items():

        def own(tenant: str = tenant, token: str = token) -> str:
            for selector in (tenant, None):
                status, text = api(api_url, "/api/v1/auth/me", token, tenant=selector)
                require(status == 200, f"own tenant ({selector}) returned {status}")
                me = json.loads(text)
                require(
                    [a["tenant_id"] for a in me["authorised_access"]] == [tenant],
                    f"authorised access is {me['authorised_access']}",
                )
                require(me["active_tenant"] == tenant, "active tenant differs")
            return "200 for explicit and implicit selector, only own tenant authorised"

        rec.run(f"{tenant} principal sees only its own tenant", own)
    for owner, token in by_tenant.items():
        for target in by_tenant:
            if target == owner:
                continue
            for path in ("/api/v1/auth/me", "/api/v1/assets", "/api/v1/iam/role-bindings"):

                def cross(owner: str = owner, target: str = target, token: str = token, path: str = path) -> str:
                    status, text = api(api_url, path, token, tenant=target)
                    require(status == 403, f"{owner} -> {target} {path} returned {status}")
                    require(error_code(text) == "tenant_access_denied", f"reason code {error_code(text)}")
                    leaked = [other for other in TENANTS.values() if other != TENANTS[owner] and other in text]
                    require(not leaked, "denial body names another tenant's principal")
                    return "403 tenant_access_denied"

                rec.run(f"{owner} cannot reach {target} via {path}", cross)

    token_a = by_tenant["tenant-a"]
    for selector in MALFORMED_SELECTORS:

        def malformed(selector: str = selector) -> str:
            status, _ = api(api_url, "/api/v1/auth/me", token_a, extra={"X-DataObs-Tenant": selector})
            require(status in (400, 403), f"selector {selector[:20]!r} returned {status}")
            return str(status)

        rec.run(f"malformed tenant selector {selector[:24]!r} fails closed", malformed)

    def other_environment() -> str:
        header_status, _ = api(
            api_url, "/api/v1/auth/me", token_a, tenant="tenant-a", extra={"X-DataObs-Environment": "staging"}
        )
        query_status, _ = api(api_url, "/api/v1/auth/me?environment=staging", token_a, tenant="tenant-a")
        require(header_status == 403 and query_status == 403, f"header {header_status}, query {query_status}")
        return "403 for header and query selector"

    rec.run("an environment the tenant is not granted is denied", other_environment)

    def own_environment() -> str:
        status, _ = api(
            api_url, "/api/v1/auth/me", token_a, tenant="tenant-a", extra={"X-DataObs-Environment": "production"}
        )
        require(status == 200, f"granted environment returned {status}")
        return "200"

    rec.run("the granted environment is allowed", own_environment)

    def viewer_cannot_write() -> str:
        binding = {
            "issuer": env["issuer"],
            "principal_type": "user",
            "principal_id": "cert-probe",
            "tenant_id": "tenant-c",
            "environments": ["production"],
            "roles": ["viewer"],
        }
        status, _ = api(
            api_url,
            "/api/v1/iam/role-bindings",
            by_tenant["tenant-c"],
            method="POST",
            tenant="tenant-c",
            extra={"Idempotency-Key": "cert-viewer-write"},
            body=binding,
        )
        require(status == 403, f"viewer role-binding write returned {status}")
        return "403"

    rec.run("a viewer cannot create role bindings", viewer_cannot_write)

    def no_escalation() -> str:
        binding = {
            "issuer": env["issuer"],
            "principal_type": "user",
            "principal_id": "cert-probe",
            "tenant_id": "tenant-a",
            "environments": ["production"],
            "roles": ["platform_admin"],
        }
        status, text = api(
            api_url,
            "/api/v1/iam/role-bindings",
            token_a,
            method="POST",
            tenant="tenant-a",
            extra={"Idempotency-Key": "cert-escalation"},
            body=binding,
        )
        require(status == 403, f"platform_admin grant by a tenant admin returned {status}")
        return f"403 {error_code(text)}"

    rec.run("a tenant administrator cannot grant platform_admin", no_escalation)

    def no_cross_tenant_binding() -> str:
        binding = {
            "issuer": env["issuer"],
            "principal_type": "user",
            "principal_id": "cert-probe",
            "tenant_id": "tenant-b",
            "environments": ["production"],
            "roles": ["viewer"],
        }
        status, _ = api(
            api_url,
            "/api/v1/iam/role-bindings",
            token_a,
            method="POST",
            tenant="tenant-a",
            extra={"Idempotency-Key": "cert-cross-binding"},
            body=binding,
        )
        require(status == 403, f"cross-tenant binding returned {status}")
        return "403"

    rec.run("a tenant administrator cannot create a binding in another tenant", no_cross_tenant_binding)

    def platform_routes_denied() -> str:
        for tenant, token in by_tenant.items():
            status, _ = api(api_url, "/api/v1/platform/tenants", token, method="POST", tenant=tenant, body={})
            require(status in (403,), f"{tenant} POST /platform/tenants returned {status}")
        return "403 for every tenant principal"

    rec.run("tenant principals cannot provision tenants", platform_routes_denied)


# --- phase: hosted-tls -------------------------------------------------------------------------------------------
def served_fingerprint(host: str, port: int, context: ssl.SSLContext) -> tuple[str, str]:
    import socket

    with socket.create_connection((host, port), timeout=15) as sock, context.wrap_socket(
        sock, server_hostname=host
    ) as tls:
        return hashlib.sha256(tls.getpeercert(binary_form=True) or b"").hexdigest(), tls.version() or ""


def fingerprint_matches(served: str, pinned: str) -> bool:
    return bool(served) and served.lower() == pinned.replace(":", "").lower()


def kubectl_json(context_name: str, *args: str) -> Any:
    out = subprocess.run(
        ["kubectl", "--context", context_name, *args, "-o", "json"],
        capture_output=True,
        text=True,
        check=True,
        timeout=120,
    ).stdout
    return json.loads(out)


def ingress_tls_findings(rendered_yaml_docs: list[dict[str, Any]]) -> list[str]:
    """Return problems found in rendered Ingress objects (empty list means every Ingress terminates TLS)."""
    problems: list[str] = []
    ingresses = [d for d in rendered_yaml_docs if isinstance(d, dict) and d.get("kind") == "Ingress"]
    if not ingresses:
        return ["no Ingress rendered"]
    for ingress in ingresses:
        name = ingress["metadata"]["name"]
        spec = ingress.get("spec", {})
        tls_hosts = {h for entry in spec.get("tls") or [] if entry.get("secretName") for h in entry.get("hosts", [])}
        rule_hosts = {r.get("host") for r in spec.get("rules", [])}
        if not tls_hosts:
            problems.append(f"{name}: no TLS section with a secretName")
        if not rule_hosts <= tls_hosts:
            problems.append(f"{name}: hosts without TLS {sorted(h for h in rule_hosts - tls_hosts if h)}")
    return problems


def phase_tls(
    env: dict[str, Any], api_url: str, rec: Recorder, *, kube_context: str, namespace: str, repo_root: Path
) -> None:
    ca_context = run_context(env["ca_file"])
    es = f"https://{env['es_ip']}:9200"
    auth = {"Authorization": "Basic " + base64.b64encode(f"elastic:{env['es_password']}".encode()).decode()}
    rec.add_secret(auth["Authorization"].split()[1])

    def es_with_ca() -> str:
        status, _, text = http_request("GET", es, headers=auth, context=ca_context)
        require(status == 200 and json.loads(text)["version"]["number"] == "9.5.7", f"status {status}")
        return "9.5.7 over verified TLS"

    rec.run("Elasticsearch answers over TLS verified against the run CA", es_with_ca)

    def es_system_trust() -> str:
        try:
            http_request("GET", es, headers=auth, context=ssl.create_default_context())
        except (urllib.error.URLError, ssl.SSLError) as exc:
            require(
                "CERTIFICATE_VERIFY_FAILED" in str(exc)
                or isinstance(getattr(exc, "reason", None), ssl.SSLCertVerificationError),
                f"unexpected error {exc}",
            )
            return "rejected by the system trust store"
        raise AssertionError("Elasticsearch certificate was accepted without the run CA")

    rec.run("Elasticsearch certificate is not trusted without the run CA", es_system_trust)

    def es_anonymous() -> str:
        status, _, _ = http_request("GET", es, context=ca_context)
        require(status == 401, f"anonymous returned {status}")
        return "401"

    rec.run("Elasticsearch refuses anonymous requests", es_anonymous)

    def es_plain_http() -> str:
        try:
            status, _, text = http_request("GET", f"http://{env['es_ip']}:9200", headers=auth, timeout=10)
        except (urllib.error.URLError, ConnectionError, OSError):
            return "plain HTTP connection failed"
        require(status >= 400 and "version" not in text, f"plain HTTP answered {status}")
        return f"plain HTTP refused with {status}"

    rec.run("Elasticsearch does not serve plain HTTP", es_plain_http)

    pinned: dict[str, str] = {}

    def pin() -> str:
        served, version = served_fingerprint(env["es_ip"], 9200, ca_context)
        secret = kubectl_json(kube_context, "-n", namespace, "get", "secret", "dataobs-elasticsearch-fingerprint")
        pinned["value"] = base64.b64decode(secret["data"]["fingerprint"]).decode().strip()
        require(
            fingerprint_matches(served, pinned["value"]), "served certificate does not match the pinned fingerprint"
        )
        require(
            fingerprint_matches(served, env["es_fingerprint"]),
            "served certificate does not match the recorded fingerprint",
        )
        require(
            not fingerprint_matches(served, "0" * 64) and not fingerprint_matches("", pinned["value"]),
            "pin comparison is not discriminating",
        )
        require(version in ("TLSv1.2", "TLSv1.3"), f"negotiated {version}")
        return f"fingerprint matches cluster secret; {version}"

    rec.run("served Elasticsearch certificate matches the pinned fingerprint secret", pin)

    def workload_env() -> str:
        checked = []
        components_seen: set[str] = set()
        for kind in ("deployments", "jobs"):
            for item in kubectl_json(kube_context, "-n", namespace, "get", kind)["items"]:
                labels = item["metadata"].get("labels", {})
                component = labels.get("app.kubernetes.io/component")
                # Opt-in workers (scanner-worker, monitor-runtime) are checked when an operator enabled them.
                if component not in TRUST_REQUIRED_WORKLOADS | TRUST_OPTIONAL_WORKLOADS:
                    continue
                components_seen.add(component)
                env_list = {
                    e["name"]: e for c in item["spec"]["template"]["spec"]["containers"] for e in c.get("env", [])
                }
                name = item["metadata"]["name"]
                require(
                    env_list.get("ELASTICSEARCH_CA_CERTS", {}).get("value") == "/etc/dataobs/tls/ca.crt",
                    f"{name}: CA not configured",
                )
                require(
                    "ELASTICSEARCH_SSL_ASSERT_FINGERPRINT" not in env_list,
                    f"{name}: CA and fingerprint are both configured; the client accepts exactly one trust mode",
                )
                require(
                    env_list.get("ELASTICSEARCH_VERIFY_TLS", {"value": "true"}).get("value", "true").lower() != "false",
                    f"{name}: TLS verification disabled",
                )
                require(
                    env_list.get("ELASTICSEARCH_URL", {}).get("value", "").startswith("https://"),
                    f"{name}: Elasticsearch URL is not https",
                )
                checked.append(name)
        missing = sorted(TRUST_REQUIRED_WORKLOADS - components_seen)
        require(not missing, f"required workloads not found: {missing}")
        return f"{len(checked)} workloads trust the CA only and keep verification on"

    rec.run("every DataObs workload trusts the CA (no fingerprint) and keeps verification on", workload_env)

    def api_reaches_es() -> str:
        status, _, text = http_request("GET", f"{api_url}/readyz")
        require(
            status == 200 and json.loads(text).get("migration_status", {}).get("ready") is True,
            f"readyz returned {status}",
        )
        return "readyz ok through the pinned TLS connection"

    rec.run("the API reaches Elasticsearch through the pinned connection and migrations are ready", api_reaches_es)

    def keycloak_tls() -> str:
        host = env["keycloak_ip"]
        served, version = served_fingerprint(host, 8443, ca_context)
        require(version in ("TLSv1.2", "TLSv1.3") and served, f"negotiated {version}")
        try:
            http_request(
                "GET",
                f"https://{host}:8443/realms/dataobs/.well-known/openid-configuration",
                context=ssl.create_default_context(),
            )
        except (urllib.error.URLError, ssl.SSLError):
            pass
        else:
            raise AssertionError("Keycloak certificate accepted without the run CA")
        try:
            status, _, text = http_request("GET", f"http://{host}:8443/realms/dataobs", timeout=10)
            require(status >= 400 and "issuer" not in text, f"plain HTTP answered {status}")
        except (urllib.error.URLError, ConnectionError, OSError):
            pass
        return f"{version}; untrusted without the run CA; no plain HTTP"

    rec.run("the identity provider only serves verified TLS", keycloak_tls)

    def ingress_tls() -> str:
        import yaml

        common = ["--set", "api.ingress.enabled=true", "--set", "console.ingress.enabled=true"]
        overlay = env["work_dir"] / "overlay.yaml"
        rendered = subprocess.run(
            [
                "helm",
                "template",
                "dataobs",
                str(repo_root / "helm/dataobs"),
                "--kube-version",
                HELM_KUBE_VERSION,
                "-f",
                str(repo_root / "helm/dataobs/values-production.yaml"),
                "-f",
                str(overlay),
                *common,
            ],
            capture_output=True,
            text=True,
            check=True,
            timeout=120,
        ).stdout
        problems = ingress_tls_findings([d for d in yaml.safe_load_all(rendered) if d])
        require(not problems, "; ".join(problems))
        return "rendered Ingress objects terminate TLS (controller not deployed in this topology)"

    rec.run("production values render TLS-terminating Ingress objects", ingress_tls)


# --- phase: network-policy ---------------------------------------------------------------------------------------
def probe_manifest(
    name: str, namespace: str, image: str, labels: dict[str, str], host: str, port: int, pull_secret: str
) -> dict[str, Any]:
    """A short-lived pod that attempts one TCP connect from inside the cluster and prints CONNECTED or BLOCKED."""
    script = (
        "import socket,sys\n"
        "s=socket.socket(); s.settimeout(6)\n"
        "try:\n s.connect((sys.argv[1],int(sys.argv[2]))); print('CONNECTED')\n"
        "except Exception as e:\n print('BLOCKED', type(e).__name__)\n"
    )
    return {
        "apiVersion": "v1",
        "kind": "Pod",
        "metadata": {"name": name, "namespace": namespace, "labels": labels},
        "spec": {
            "restartPolicy": "Never",
            "imagePullSecrets": [{"name": pull_secret}],
            "automountServiceAccountToken": False,
            "securityContext": {"runAsNonRoot": True, "runAsUser": 10001, "seccompProfile": {"type": "RuntimeDefault"}},
            "containers": [
                {
                    "name": "probe",
                    "image": image,
                    "command": ["python", "-c", script, host, str(port)],
                    "securityContext": {
                        "allowPrivilegeEscalation": False,
                        "capabilities": {"drop": ["ALL"]},
                        "readOnlyRootFilesystem": True,
                    },
                }
            ],
        },
    }


def parse_probe_output(output: str) -> bool | None:
    """True when connected, False when blocked, None when the probe produced neither marker (an error, not a result)."""
    lines = [line.strip() for line in output.splitlines()]
    if "CONNECTED" in lines:
        return True
    if any(line.startswith("BLOCKED") for line in lines):
        return False
    return None


def run_probe(
    kube_context: str,
    namespace: str,
    name: str,
    image: str,
    labels: dict[str, str],
    host: str,
    port: int,
    pull_secret: str,
) -> bool:
    manifest = probe_manifest(name, namespace, image, labels, host, port, pull_secret)
    kubectl = ["kubectl", "--context", kube_context, "-n", namespace]
    subprocess.run(
        [*kubectl, "apply", "-f", "-"],
        input=json.dumps(manifest),
        text=True,
        check=True,
        capture_output=True,
        timeout=60,
    )
    try:
        subprocess.run(
            [*kubectl, "wait", "--for=jsonpath={.status.phase}=Succeeded", f"pod/{name}", "--timeout=120s"],
            check=True,
            capture_output=True,
            timeout=150,
        )
        logs = subprocess.run([*kubectl, "logs", name], check=True, capture_output=True, text=True, timeout=60).stdout
    finally:
        subprocess.run(
            [*kubectl, "delete", "pod", name, "--ignore-not-found", "--wait=false"], capture_output=True, timeout=60
        )
    result = parse_probe_output(logs)
    if result is None:
        raise RuntimeError("probe produced no result")
    return result


def phase_network_policy(
    env: dict[str, Any], rec: Recorder, *, kube_context: str, namespace: str, release: str, image: str, run_id: str
) -> None:
    selected = {"app.kubernetes.io/instance": release, "app.kubernetes.io/name": "dataobs-cert-probe"}
    unselected = {"app.kubernetes.io/name": "dataobs-cert-probe-control"}
    nodes = kubectl_json(kube_context, "get", "nodes")["items"]
    node_ip = next(a["address"] for a in nodes[0]["status"]["addresses"] if a["type"] == "InternalIP")
    api_service = f"{release}-dataobs-api"
    policies = {}

    def policy_present() -> str:
        for item in kubectl_json(kube_context, "-n", namespace, "get", "networkpolicies")["items"]:
            policies[item["metadata"]["name"]] = item
        require(policies, "no NetworkPolicy exists in the release namespace")
        require(
            any("Egress" in p["spec"].get("policyTypes", []) for p in policies.values()), "no policy restricts egress"
        )
        return f"{len(policies)} policy objects, egress restricted"

    rec.run("a default-deny style NetworkPolicy restricts egress for the release", policy_present)
    counter = iter(range(100))

    def probe(labels: dict[str, str], host: str, port: int) -> bool:
        return run_probe(
            kube_context,
            namespace,
            f"cert-probe-{run_id}-{next(counter)}"[:60],
            image,
            labels,
            host,
            port,
            "dataobs-registry",
        )

    def allow_identity_provider() -> str:
        require(probe(selected, env["keycloak_ip"], 8443) is True, "release pod could not reach the identity provider")
        return "connected"

    def allow_elasticsearch() -> str:
        require(probe(selected, env["es_ip"], 9200) is True, "release pod could not reach Elasticsearch")
        return "connected"

    def allow_api() -> str:
        require(probe(selected, api_service, 8080) is True, "release pod could not reach the API service")
        return "connected"

    def deny_other_destination() -> str:
        require(probe(selected, node_ip, 6443) is False, "release pod reached an address outside the allow list")
        return "blocked"

    def control_reaches_destination() -> str:
        require(
            probe(unselected, node_ip, 6443) is True,
            "control pod could not reach the node, so the denial above proves nothing",
        )
        return "connected (the same destination is reachable without the policy)"

    rec.run("allow: release pod reaches the identity provider CIDR", allow_identity_provider)
    rec.run("allow: release pod reaches the Elasticsearch CIDR", allow_elasticsearch)
    rec.run("allow: release pod reaches the API service in the release", allow_api)
    rec.run("deny: release pod cannot reach an address outside the allow list", deny_other_destination)
    rec.run(
        "control: an unselected pod reaches that address (denial is caused by the policy)", control_reaches_destination
    )


# --- phase: audit-redaction --------------------------------------------------------------------------------------
SECURITY_STREAM = "logs-dataobs.security-event-default"


def find_secrets_in_text(text: str, secrets_list: list[str]) -> list[str]:
    """Names of leak classes found (never the values)."""
    found = []
    if any(s and s in text for s in secrets_list):
        found.append("known secret value")
    if JWT_RE.search(text):
        found.append("JWT-shaped token")
    if re.search(r"(?i)bearer\s+(?!\[REDACTED\])[A-Za-z0-9._~+/-]{20,}", text):
        found.append("unredacted bearer credential")
    return found


def phase_audit(env: dict[str, Any], api_url: str, rec: Recorder, *, kube_context: str, namespace: str) -> None:
    tokens: dict[str, str] = {}
    if not rec.run(
        "tokens obtained for audit and redaction probes", lambda: tokens.update(get_tokens(env, rec)) or "4 tokens"
    ):
        return
    ca_context = run_context(env["ca_file"])
    auth = {"Authorization": "Basic " + base64.b64encode(f"elastic:{env['es_password']}".encode()).decode()}
    rec.add_secret(auth["Authorization"].split()[1])
    marker = secrets.token_hex(6)
    ids = {"allowed": f"cert-allow-{marker}", "denied": f"cert-deny-{marker}", "create": f"cert-create-{marker}"}
    api(api_url, "/api/v1/auth/me", tokens["tenant-a-admin"], tenant="tenant-a", extra={"X-Request-ID": ids["allowed"]})
    api(api_url, "/api/v1/auth/me", tokens["tenant-a-admin"], tenant="tenant-b", extra={"X-Request-ID": ids["denied"]})
    binding = {
        "issuer": env["issuer"],
        "principal_type": "user",
        "principal_id": f"cert-{marker}",
        "tenant_id": "tenant-a",
        "environments": ["production"],
        "roles": ["viewer"],
    }
    created_status, _ = api(
        api_url,
        "/api/v1/iam/role-bindings",
        tokens["tenant-a-admin"],
        method="POST",
        tenant="tenant-a",
        extra={"Idempotency-Key": f"cert-{marker}", "X-Request-ID": ids["create"]},
        body=binding,
    )

    def request_id_echoed() -> str:
        status, headers, _ = http_request(
            "GET",
            f"{api_url}/api/v1/auth/me",
            headers={"Authorization": f"Bearer {tokens['tenant-a-admin']}", "X-Request-ID": ids["allowed"]},
        )
        require(status == 200 and headers.get("x-request-id") == ids["allowed"], "request id was not propagated")
        return "X-Request-ID propagated"

    rec.run("request ids are propagated for correlation", request_id_echoed)

    def audit_event_durable() -> str:
        require(
            created_status in (200, 201),
            f"role binding create returned {created_status}; no auditable action took place",
        )
        query = {"size": 5, "query": {"bool": {"filter": [{"term": {"request_id": ids["create"]}}]}}}
        for _ in range(10):
            status, _, text = http_request(
                "POST",
                f"https://{env['es_ip']}:9200/{SECURITY_STREAM}/_search",
                headers={**auth, "Content-Type": "application/json"},
                body=json.dumps(query).encode(),
                context=ca_context,
            )
            if status == 200 and json.loads(text)["hits"]["hits"]:
                event = json.loads(text)["hits"]["hits"][0]["_source"]
                require(audit_event_is_tenant_a_success(event), f"unexpected event {sorted(event)}")
                return "event found with tenant, outcome and request id"
            import time

            time.sleep(2)
        raise AssertionError(f"no event with request_id for the role-binding create reached {SECURITY_STREAM}")

    rec.run(
        "a security-relevant API action emits a durable audit event with tenant and request id", audit_event_durable
    )

    def secrets_not_in_audit() -> str:
        query = {"size": 50, "query": {"match_all": {}}}
        status, _, text = http_request(
            "POST",
            f"https://{env['es_ip']}:9200/{SECURITY_STREAM}/_search",
            headers={**auth, "Content-Type": "application/json"},
            body=json.dumps(query).encode(),
            context=ca_context,
        )
        require(status == 200, f"audit stream search returned {status}")
        leaks = find_secrets_in_text(text, rec.secrets)
        require(not leaks, f"audit events contain: {', '.join(leaks)}")
        return "no secret values or token-shaped strings in audit events"

    rec.run("audit events contain no secrets or bearer credentials", secrets_not_in_audit)

    def logs_clean() -> str:
        pods = [p["metadata"]["name"] for p in kubectl_json(kube_context, "-n", namespace, "get", "pods")["items"]]
        require(pods, "no pods found")
        combined = ""
        for pod in pods:
            result = subprocess.run(
                ["kubectl", "--context", kube_context, "-n", namespace, "logs", pod, "--all-containers", "--tail=3000"],
                capture_output=True,
                text=True,
                timeout=120,
            )
            combined += result.stdout + result.stderr
        require(len(combined) > 0, "no log output collected")
        leaks = find_secrets_in_text(combined, rec.secrets)
        require(not leaks, f"pod logs contain: {', '.join(leaks)}")
        return f"{len(pods)} pods, {len(combined)} bytes scanned, no leaks"

    rec.run("pod logs contain no passwords, tokens or bearer credentials", logs_clean)

    def responses_clean() -> str:
        for path in ("/api/v1/auth/me", "/api/v1/auth/config", "/api/v1/platform/configuration"):
            status, text = api(api_url, path, tokens["tenant-a-admin"], tenant="tenant-a")
            require(status in (200, 403), f"{path} returned {status}")
            leaks = find_secrets_in_text(text, rec.secrets)
            require(not leaks, f"{path} contains: {', '.join(leaks)}")
        return "responses free of secret values"

    rec.run("API responses contain no secret values", responses_clean)


# --- CLI ---------------------------------------------------------------------------------------------------------
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=["oidc", "hosted-tls", "tenant", "network-policy", "audit-redaction"])
    parser.add_argument("--work-dir", required=True, type=Path)
    parser.add_argument("--checks", required=True, type=Path, help="TSV file appended to")
    parser.add_argument("--api-url", default="http://127.0.0.1:18088")
    parser.add_argument("--kube-context", default="")
    parser.add_argument("--namespace", default="dataobs")
    parser.add_argument("--release", default="dataobs")
    parser.add_argument("--image", default="", help="staged api image reference used by in-cluster probes")
    parser.add_argument("--run-id", default="0")
    parser.add_argument("--repo-root", type=Path, default=Path(__file__).resolve().parents[2])
    args = parser.parse_args(argv)
    env = load_env(args.work_dir)
    rec = make_recorder(env)
    if args.phase == "oidc":
        phase_oidc(env, args.api_url, rec)
    elif args.phase == "tenant":
        phase_tenant(env, args.api_url, rec)
    elif args.phase == "hosted-tls":
        phase_tls(
            env, args.api_url, rec, kube_context=args.kube_context, namespace=args.namespace, repo_root=args.repo_root
        )
    elif args.phase == "network-policy":
        phase_network_policy(
            env,
            rec,
            kube_context=args.kube_context,
            namespace=args.namespace,
            release=args.release,
            image=args.image,
            run_id=args.run_id,
        )
    else:
        phase_audit(env, args.api_url, rec, kube_context=args.kube_context, namespace=args.namespace)
    rec.write(args.checks)
    for state, name, detail in rec.lines:
        print(f"{state}: {name}" + (f" ({detail})" if state == "fail" else ""), file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

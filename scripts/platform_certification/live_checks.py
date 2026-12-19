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
import hmac
import html
import http.cookiejar
import json
import re
import secrets
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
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
# Privileged-access step-up users (password + run-scoped TOTP secret); present only when the realm was rendered with them.
PRIVILEGED_USERS = {
    "tenant-a-requester": "TENANT_A_REQUESTER",
    "tenant-a-approver-1": "TENANT_A_APPROVER_1",
    "tenant-a-approver-2": "TENANT_A_APPROVER_2",
    "tenant-b-approver": "TENANT_B_APPROVER",
}
LOA2 = "urn:dataobs:loa:2"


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


TOTP_PERIOD = 30


def totp_code(secret: str, at: float | None = None) -> str:
    """RFC 6238 SHA-1 6-digit code. Keycloak keys HMAC with the UTF-8 bytes of the stored secret string."""
    counter = int((time.time() if at is None else at) // TOTP_PERIOD)
    digest = hmac.new(secret.encode(), counter.to_bytes(8, "big"), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    value = int.from_bytes(digest[offset : offset + 4], "big") & 0x7FFFFFFF
    return f"{value % 1_000_000:06d}"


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
        self,
        challenge: str,
        method: str = "S256",
        redirect_uri: str | None = None,
        state: str = "st",
        acr_values: str | None = None,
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
        if acr_values:
            query["acr_values"] = acr_values
        return f"{self.discovery['authorization_endpoint']}?{urllib.parse.urlencode(query)}"

    def authorize(
        self,
        username: str,
        password: str,
        challenge: str,
        *,
        state: str = "st",
        acr_values: str | None = None,
        otp_secret: str | None = None,
    ) -> str:
        """Run the login form (and the OTP step when ``otp_secret`` is given) and return the authorization code."""
        opener = self._opener()
        status, _, page = http_request(
            "GET", self.authorize_url(challenge, state=state, acr_values=acr_values), opener=opener
        )
        require(status == 200, f"authorization endpoint returned {status}")
        action = parse_login_form(page)
        form = urllib.parse.urlencode({"username": username, "password": password, "credentialId": ""}).encode()
        status, headers, body = http_request(
            "POST", action, headers={"Content-Type": "application/x-www-form-urlencoded"}, body=form, opener=opener
        )
        for attempt in range(2 if otp_secret is not None else 0):
            if status != 200:
                break
            if attempt:  # the first code was refused (window boundary or reuse): wait for the next time step
                time.sleep(TOTP_PERIOD - (time.time() % TOTP_PERIOD) + 1)
            otp_action = parse_login_form(body)
            otp_form = urllib.parse.urlencode({"otp": totp_code(otp_secret or ""), "login": "Sign In"}).encode()
            status, headers, body = http_request(
                "POST",
                otp_action,
                headers={"Content-Type": "application/x-www-form-urlencoded"},
                body=otp_form,
                opener=opener,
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

    def login_full(self, username: str, password: str) -> dict[str, Any]:
        """Password login returning the whole token response (access, ID and refresh tokens)."""
        verifier, challenge = pkce_pair()
        code = self.authorize(username, password, challenge)
        status, tokens = self.exchange(code, verifier)
        require(status == 200 and "access_token" in tokens, f"token exchange failed ({status})")
        return tokens

    def login(self, username: str, password: str, *, otp_secret: str | None = None) -> str:
        """Password login; with ``otp_secret`` the LoA 2 (OTP step-up) level is requested and completed."""
        verifier, challenge = pkce_pair()
        code = self.authorize(
            username, password, challenge, acr_values=LOA2 if otp_secret else None, otp_secret=otp_secret
        )
        status, tokens = self.exchange(code, verifier)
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
    privileged = {u: passwords[f"PASSWORD_{k}"] for u, k in PRIVILEGED_USERS.items() if f"PASSWORD_{k}" in passwords}
    otp = {u: passwords[f"OTP_SECRET_{k}"] for u, k in PRIVILEGED_USERS.items() if f"OTP_SECRET_{k}" in passwords}
    return {
        "privileged_users": privileged,
        "otp_secrets": otp,
        "work_dir": work_dir,
        "ca_file": work_dir / "tls" / "ca.crt",
        "issuer": keycloak["issuer"],
        "alt_issuer": keycloak.get("alt_issuer"),
        "alt_password": passwords.get("PASSWORD_ALT_REALM_USER"),
        "no_role_password": passwords.get("PASSWORD_NO_ROLE"),
        "workflow_approver_password": passwords.get("PASSWORD_WORKFLOW_APPROVER"),
        "keycloak_ip": keycloak["address"],
        "es_ip": elasticsearch["address"],
        "es_fingerprint": elasticsearch["ca_fingerprint_sha256"],
        "es_password": (work_dir / "es-password").read_text().strip(),
        "users": {user: passwords[key] for user, key in USER_PASSWORD_KEYS.items()},
    }


def make_recorder(env: dict[str, Any]) -> Recorder:
    return Recorder(
        [
            env["es_password"],
            *env["users"].values(),
            *env.get("privileged_users", {}).values(),
            *env.get("otp_secrets", {}).values(),
            env.get("alt_password") or "",
            env.get("no_role_password") or "",
            env.get("workflow_approver_password") or "",
        ]
    )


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
    raw: bytes | None = None,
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
    if raw is not None:
        data = raw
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


# --- phase: token-claims (SEC-AUTHN-001) -------------------------------------------------------------------------------
CERT_SHORT_CLIENT = "dataobs-cert-short"  # realm attribute access.token.lifespan = 5 seconds
CERT_WRONG_AUDIENCE_CLIENT = "dataobs-cert-wrongaud"  # audience mapper emits "not-dataobs-api" only
CERT_ID_TOKEN_CLIENT = "dataobs-cert-idtoken"  # ID token carries the API audience, so only its type is wrong
ALT_REALM_USER = "alt-realm-user"
SHORT_TOKEN_LIFESPAN_SECONDS = 5
OIDC_CLOCK_SKEW_SECONDS = 30  # DATAOBS_OIDC_CLOCK_SKEW_SECONDS default; the chart overlay does not override it
# Keycloak signs refresh tokens with its realm HMAC key (HS512): the API refuses the algorithm before it reads the type
# or the audience. Any of these codes is a fail-closed rejection; the exact code is recorded, never assumed.
REFRESH_TOKEN_REJECTION_CODES = frozenset(
    {"algorithm_unsupported", "token_type_invalid", "audience_mismatch", "signing_key_unknown"}
)


def audiences(payload: dict[str, Any]) -> list[str]:
    aud = payload.get("aud")
    return [aud] if isinstance(aud, str) else [a for a in aud or [] if isinstance(a, str)]


def expect_rejection(api_url: str, token: str, codes: set[str] | frozenset[str]) -> str:
    """The API must answer 401 with one of ``codes``. Returns the observed code (never the token)."""
    status, text = api(api_url, "/api/v1/auth/me", token)
    code = error_code(text)
    require(status == 401, f"expected 401, got {status} (code {code})")
    require(code in codes, f"expected reason code in {sorted(codes)}, got {code}")
    return str(code)


def phase_token_claims(
    env: dict[str, Any], api_url: str, rec: Recorder, *, sleeper: Callable[[float], None] = time.sleep
) -> None:
    """Validly signed realm tokens that each carry exactly one defect must be refused with the specific reason code."""
    context = run_context(env["ca_file"])
    admin, password = "tenant-a-admin", env["users"]["tenant-a-admin"]
    held: dict[str, Any] = {}

    def client_for(client_id: str) -> OidcClient:
        return OidcClient(env["issuer"], context, client_id=client_id)

    def good_token() -> str:
        full = client_for(CLIENT_ID).login_full(admin, password)
        held["good"], held["good_header"] = full["access_token"], jwt_parts(full["access_token"])[0]
        rec.add_secret(full["access_token"])
        status, _ = api(api_url, "/api/v1/auth/me", full["access_token"])
        require(status == 200, f"control: a normal access token returned {status}")
        payload = jwt_parts(full["access_token"])[1]
        require(payload.get("iss") == env["issuer"] and AUDIENCE in audiences(payload), "control token claims")
        return "normal access token accepted (200); every negative case below differs from it by one defect"

    if not rec.run("control: a normal realm access token is accepted", good_token):
        return

    def short_token() -> str:
        full = client_for(CERT_SHORT_CLIENT).login_full(admin, password)
        token = full["access_token"]
        rec.add_secret(token)
        payload = jwt_parts(token)[1]
        require(payload["exp"] - payload["iat"] <= SHORT_TOKEN_LIFESPAN_SECONDS + 5, "client lifespan is not short")
        status, _ = api(api_url, "/api/v1/auth/me", token)
        require(status == 200, f"control: the short-lived token returned {status} before it expired")
        held["short"], held["short_exp"] = token, int(payload["exp"])
        return f"valid for {payload['exp'] - payload['iat']} s; accepted before expiry"

    short_ok = rec.run("control: a short-lived realm token is accepted before it expires", short_token)

    def wrong_audience() -> str:
        token = client_for(CERT_WRONG_AUDIENCE_CLIENT).login_full(admin, password)["access_token"]
        rec.add_secret(token)
        payload = jwt_parts(token)[1]
        require(AUDIENCE not in audiences(payload) and audiences(payload), "audience is not the wrong one")
        require(payload.get("iss") == env["issuer"] and payload.get("groups"), "token has other defects")
        require(payload["exp"] > time.time(), "token is already expired")
        return expect_rejection(api_url, token, {"audience_mismatch"})

    rec.run("a validly signed token with the wrong audience is refused with audience_mismatch", wrong_audience)

    def wrong_issuer() -> str:
        alt_issuer, alt_password = env.get("alt_issuer"), env.get("alt_password")
        require(alt_issuer and alt_password, "alternate realm is not part of this install (start_keycloak.sh)")
        require(alt_issuer != env["issuer"], "alternate issuer equals the API issuer")
        token = OidcClient(str(alt_issuer), context).login_full(ALT_REALM_USER, str(alt_password))["access_token"]
        rec.add_secret(token)
        header, payload, _ = jwt_parts(token)
        require(payload.get("iss") == alt_issuer, "token was not issued by the alternate realm")
        require(AUDIENCE in audiences(payload), "alternate token audience is wrong, so issuer is not the only defect")
        # Prove the signature is valid for the API: the alternate realm signs with the key the API's JWKS publishes.
        require(header.get("kid") == held["good_header"].get("kid"), "alternate realm key differs from the API's key")
        return expect_rejection(api_url, token, {"issuer_mismatch"})

    rec.run("a validly signed token from another realm is refused with issuer_mismatch", wrong_issuer)

    def id_and_refresh() -> str:
        full = client_for(CERT_ID_TOKEN_CLIENT).login_full(admin, password)
        held["id_token"], held["refresh_token"] = full.get("id_token", ""), full.get("refresh_token", "")
        rec.add_secret(held["id_token"])
        rec.add_secret(held["refresh_token"])
        return "issued"

    id_ok = rec.run("an ID token and a refresh token are issued by the realm", id_and_refresh)

    def id_token() -> str:
        require(held.get("id_token"), "the realm issued no ID token")
        header, payload, _ = jwt_parts(held["id_token"])
        require(header.get("kid") == held["good_header"].get("kid"), "ID token is not signed with the realm key")
        require(payload.get("typ") == "ID", "token is not an ID token")
        require(payload.get("iss") == env["issuer"] and AUDIENCE in audiences(payload), "other defects present")
        return expect_rejection(api_url, held["id_token"], {"token_type_invalid"})

    if id_ok:
        rec.run("an ID token is refused with token_type_invalid", id_token)

    def refresh_token() -> str:
        require(held.get("refresh_token"), "the realm issued no refresh token")
        payload = jwt_parts(held["refresh_token"])[1]
        require(payload.get("typ") in ("Refresh", "Offline"), "token is not a refresh token")
        code = expect_rejection(api_url, held["refresh_token"], REFRESH_TOKEN_REJECTION_CODES)
        return f"refused with {code}"

    if id_ok:
        rec.run("a refresh token is refused (reason code recorded)", refresh_token)

    def expired() -> str:
        require("short" in held, "no short-lived token to expire")
        wait = held["short_exp"] + OIDC_CLOCK_SKEW_SECONDS + 10 - time.time()
        if wait > 0:
            sleeper(wait)
        return expect_rejection(api_url, held["short"], {"token_expired"})

    if short_ok:
        rec.run("a validly signed token past expiry and clock skew is refused with token_expired", expired)

    def good_still_valid() -> str:
        status, _ = api(api_url, "/api/v1/auth/me", held["good"])
        require(status == 200, f"the normal token returned {status} after the negative cases")
        return "200"

    rec.run("control: the normal token is still accepted after the negative cases", good_still_valid)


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


def _has_nonempty_list(value: Any) -> bool:
    if isinstance(value, list):
        return bool(value) or False
    if isinstance(value, dict):
        return any(_has_nonempty_list(v) for v in value.values())
    return False


def openlineage_cross_tenant_problem(
    *,
    path: str,
    status: int,
    text: str,
    requested_ids: tuple[str, ...],
    marker: str,
    by_id: bool,
    must_be_absent: bool = False,
) -> str | None:
    """Why a reader's response exposes another tenant's OpenLineage data, or None when it is isolated.

    The reader may echo identifiers it sent itself (for example a 404 detail or an empty graph naming the requested
    asset), so those are removed before searching for the run marker; anything else carrying the marker came from
    the other tenant. A by-id route must also return no data: 403/404, or 200 with no non-empty collections.
    """
    if status not in (200, 403, 404):
        return f"{path} returned {status}"
    if must_be_absent and status == 200:
        return f"{path} returned another tenant's asset (status 200): {text[:300]}"
    scrubbed = text
    for value in sorted(set(requested_ids), key=len, reverse=True):
        for form in (value, json.dumps(value)[1:-1], urllib.parse.quote(value, safe=":/.")):
            scrubbed = scrubbed.replace(form, "")
    if marker in scrubbed:
        return f"{path} exposes tenant-a OpenLineage data (status {status}): {scrubbed[:300]}"
    if by_id and status == 200:
        try:
            parsed = json.loads(text) if text.strip() else {}
        except ValueError:
            return f"{path} returned a non-JSON 200 for another tenant's asset id"
        if _has_nonempty_list(parsed) or (isinstance(parsed, dict) and parsed.get("asset")):
            return f"{path} returned data for another tenant's asset id (status 200): {scrubbed[:300]}"
    return None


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

    # OpenLineage cross-tenant isolation (D1-D3). Tenant A (tenant_admin, may ingest) posts an event with a run-unique
    # dataset and eventId; tenants B and C must not see any of its assets, runs or lineage. Tenant B's operator role
    # cannot ingest (collection:ingest), so the same-eventId dedup case is covered by unit tests and the demo harness.
    run_marker = "certol" + secrets.token_hex(5)
    dataset_in, dataset_out = f"{run_marker}.raw", f"{run_marker}.out"
    out_asset = f"cert:{dataset_out}"
    quoted = urllib.parse.quote(out_asset, safe=":/.")
    event = {
        "eventId": f"{run_marker}-event",
        "eventType": "COMPLETE",
        "eventTime": "2026-07-08T00:05:00Z",
        "producer": "https://dataobs.example/openlineage/platform-certification",
        "run": {"runId": f"{run_marker}-run"},
        "job": {"namespace": "cert", "name": f"{run_marker}_job"},
        "inputs": [{"namespace": "cert", "name": dataset_in}],
        "outputs": [{"namespace": "cert", "name": dataset_out}],
    }
    read_paths = (
        f"/api/data-observability/assets/{quoted}",
        f"/api/v1/lineage/{quoted}/upstream",
        "/api/data-observability/assets?limit=1000",
        "/api/data-observability/job-runs?limit=1000",
        "/api/v1/runs",
        "/api/v1/jobs",
    )
    by_id_paths = set(read_paths[:2])

    def openlineage_ingest() -> str:
        status, _ = api(api_url, "/api/v1/openlineage/events", token_a, method="POST", tenant="tenant-a", body=event)
        require(status in (200, 201, 202), f"tenant-a OpenLineage ingest returned {status}")
        return f"{status}"

    ingested = rec.run("tenant-a ingests an OpenLineage event", openlineage_ingest)

    def own_read() -> str:
        status, text = api(api_url, read_paths[0], token_a, tenant="tenant-a")
        require(status == 200 and run_marker in text, f"tenant-a cannot read its own ingested asset ({status})")
        return "200"

    if ingested:
        rec.run("tenant-a reads back its own OpenLineage asset", own_read)
    for reader in ("tenant-b", "tenant-c"):
        for path in read_paths if ingested else ():

            def openlineage_isolated(reader: str = reader, path: str = path) -> str:
                status, text = api(api_url, path, by_tenant[reader], tenant=reader)
                # The reader asked for out_asset by id on the by-id routes, so an echo of that id is not a leak.
                # Only the exact requested id may be echoed; the bare dataset name or any other marker is a leak.
                requested = (out_asset,) if path in by_id_paths else ()
                problem = openlineage_cross_tenant_problem(
                    path=path,
                    status=status,
                    text=text,
                    requested_ids=requested,
                    marker=run_marker,
                    by_id=path in by_id_paths,
                    must_be_absent=path == read_paths[0],
                )
                require(problem is None, f"{reader} {problem}")
                return f"{status} {text[:160]}"

            rec.run(f"{reader} cannot read tenant-a OpenLineage data via {path.split('?')[0]}", openlineage_isolated)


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


PEM_PRIVATE_KEY_RE = re.compile(r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----")
COOKIE_RE = re.compile(
    r"(?i)(?:\"|\b)(?:set-)?cookie(?:\"|\b)?\s*[:=]\s*\"?(?!\[REDACTED\])[A-Za-z0-9_.-]+=[^\s;\"]{6,}"
)


def scan_leaks(text: str, secrets_list: list[str], canaries: list[str] | None = None) -> list[str]:
    """Names of leak classes found (never the values): everything ``find_secrets_in_text`` finds, plus cookie
    values, PEM private-key blocks and caller-supplied canaries (planted business payloads, cookie values)."""
    found = find_secrets_in_text(text, secrets_list)
    if PEM_PRIVATE_KEY_RE.search(text):
        found.append("private key block")
    if COOKIE_RE.search(text):
        found.append("cookie value")
    if any(c and c in text for c in (canaries or [])):
        found.append("planted canary")
    return found


def make_fake_jwt() -> str:
    """JWT-shaped string with a random body: only ever used to prove a scanner can see the shape."""
    return f"eyJ{secrets.token_urlsafe(12)}.{secrets.token_urlsafe(16)}.{secrets.token_urlsafe(16)}"


def audit_probes() -> dict[str, str]:
    marker = secrets.token_hex(8)
    return {
        "cookie_value": f"sess-{secrets.token_hex(12)}",
        "canary": f"CANARY-BUSINESS-{marker}",
        "pem_marker": f"FAKEKEY{marker}",
        "pem_header": f"-----BEGIN PRIVATE KEY----- FAKEKEY{marker} -----END PRIVATE KEY-----",
    }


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
    # SEC-AUDIT-002 probes planted in the audited create request: a session cookie, a (fake, generated) private-key block in
    # a header and a business-payload canary in the binding description. None of them may reach an audit document.
    probes = audit_probes()
    rec.add_secret(probes["cookie_value"])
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
        extra={
            "Idempotency-Key": f"cert-{marker}",
            "X-Request-ID": ids["create"],
            "Cookie": f"dataobs_session={probes['cookie_value']}",
            "X-Cert-Key-Probe": probes["pem_header"],
        },
        body={**binding, "description": probes["canary"]},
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

    def audit_excludes_cookies_keys_and_payloads() -> str:
        require(created_status in (200, 201), f"probe request returned {created_status}; nothing was audited")
        ids_query = {"size": 20, "query": {"terms": {"request_id": list(ids.values())}}}
        recent_query = {"size": 200, "sort": [{"@timestamp": "desc"}], "query": {"match_all": {}}}
        texts = []
        for query in (ids_query, recent_query):
            status, _, text = http_request(
                "POST",
                f"https://{env['es_ip']}:9200/{SECURITY_STREAM}/_search",
                headers={**auth, "Content-Type": "application/json"},
                body=json.dumps(query).encode(),
                context=ca_context,
            )
            require(status == 200, f"audit stream search returned {status}")
            texts.append(text)
        probe_hits = json.loads(texts[0])["hits"]["hits"]
        require(
            any(h["_source"].get("request_id") == ids["create"] for h in probe_hits),
            "no audit event for the probe request: the scan would pass on an empty result",
        )
        scanned = "\n".join(texts)
        planted = [probes["canary"], probes["cookie_value"], probes["pem_marker"]]
        leaks = scan_leaks(scanned, rec.secrets, planted)
        require(not leaks, f"audit events contain: {', '.join(leaks)}")
        # Negative control: the same scan must detect each planted class, or a clean result proves nothing.
        control = (
            f"{scanned}\n{{\"cookie\": \"session={secrets.token_hex(8)}\"}}\n{probes['pem_header']}\n"
            f"{probes['canary']}\n{make_fake_jwt()}"
        )
        detected = set(scan_leaks(control, rec.secrets, planted))
        blind = {"cookie value", "private key block", "planted canary", "JWT-shaped token"} - detected
        require(not blind, f"the audit scan is blind to: {', '.join(sorted(blind))}")
        return f"{len(probe_hits)} probe events and up to 200 recent events scanned; negative control detects 4 classes"

    rec.run(
        "audit events exclude cookies, private keys and a planted business-payload canary (scan can detect them)",
        audit_excludes_cookies_keys_and_payloads,
    )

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


# --- phase: audit-coverage (SEC-AUDIT-001) -----------------------------------------------------------------------
PLATFORM_TENANT = "platform-no-tenant"
# Audited actions the product declares that this phase deliberately does not drive, with the reason (never silent).
AUDIT_NOT_EXERCISED = {
    "platform_tenant_deletion_approved": "needs a tenant already in the deleting state; transition path is exercised",
}
AUDIT_ACTION_PREFIXES = ("role_binding_", "platform_")
AUDIT_READ_ONLY_ACTIONS = frozenset({"platform_operations_viewed"})
PROMOTION_EVIDENCE = (
    "signature_valid",
    "digests_match",
    "source_certified",
    "destination_supported",
    "migration_compatible",
    "backup_ready",
    "security_certified",
    "slo_healthy",
)


def declared_audit_actions() -> set[str]:
    """Mutation actions the product declares in SECURITY_ACTIONS (stdlib-only module, imported from the checkout)."""
    from services.security.audit_repository import SECURITY_ACTIONS

    return {a for a in SECURITY_ACTIONS if a.startswith(AUDIT_ACTION_PREFIXES) and a not in AUDIT_READ_ONLY_ACTIONS}


REMEDIATION_ENV = "production"
REMEDIATION_ACTION = "suppress_notifications"
REMEDIATION_STREAMS = {
    "remediation_action": "logs-dataobs.remediation_action-default",
    "approval_event": "logs-dataobs.approval_event-default",
}
# Second tenant-a principal holding workflows:approve (role workflow_approver); the step-up approvers hold only
# privileged_access_approver, which cannot decide remediation approvals.
REMEDIATION_APPROVER = "tenant-a-workflow-approver"


def remediation_flow(
    env: dict[str, Any],
    api_url: str,
    rec: Recorder,
    tokens: dict[str, str],
    auth: dict[str, str],
    context: Any,
    marker: str,
) -> None:
    """Approval-bound incident automation, driven through the real API (SEC-AUDIT-001 remediation category).

    The only approval-governed catalogue action is ``suppress_notifications``; its executor is not configured in v1.0.0,
    so no external side effect can occur and execution is asserted to be refused. The flow is: preview, approval request,
    self-approval refused, approval by a second principal, execution refused. Preview, request and decision events must
    reach the remediation_action / approval_event streams with tenant, environment and the exact request id. Nothing is
    mocked here because nothing external can run; the incident is a tagged ES fixture removed afterwards."""
    incident_id = f"cert-rem-inc-{marker}"
    preview_rid, decide_rid, exec_rid = (f"cert-rem-{step}-{marker}" for step in ("preview", "decide", "exec"))
    state: dict[str, Any] = {}
    now = datetime.now(timezone.utc).isoformat()

    def es(method: str, path: str, body: Any = None) -> tuple[int, Any]:
        status, _, text = http_request(
            method,
            f"https://{env['es_ip']}:9200/{path}",
            headers={**auth, "Content-Type": "application/json"},
            body=json.dumps(body).encode() if body is not None else None,
            context=context,
        )
        try:
            return status, json.loads(text)
        except ValueError:
            return status, {}

    def find(stream: str, request_id: str, event_type: str | None, attempts: int = 12) -> dict[str, Any] | None:
        filters: list[dict[str, Any]] = [{"term": {"request_id": request_id}}, {"term": {"tenant_id": "tenant-a"}}]
        if event_type:
            filters.append({"term": {"event_type": event_type}})
        for _ in range(attempts):
            status, body = es("POST", f"{stream}/_search", {"size": 5, "query": {"bool": {"filter": filters}}})
            hits = body.get("hits", {}).get("hits", []) if status == 200 else []
            if hits:
                return dict(hits[0]["_source"])
            time.sleep(2)
        return None

    def require_event(stream: str, request_id: str, event_type: str) -> str:
        event = find(REMEDIATION_STREAMS[stream], request_id, event_type)
        require(event is not None, f"no durable {event_type} event for request {request_id} in {stream}")
        require(event.get("tenant_id") == "tenant-a", "tenant_id differs")
        require(event.get("environment") == REMEDIATION_ENV, "environment differs")
        require(event.get("request_id") == request_id, "request id differs")
        require(event.get("event_type") == event_type, "event type differs")
        return f"{stream}/{event_type}: event with tenant, environment and request id"

    def call(who: str, method: str, path: str, rid: str, body: Any = None) -> tuple[int, dict[str, Any]]:
        code, text = api(
            api_url,
            path,
            tokens[who],
            method=method,
            tenant="tenant-a",
            extra={"X-Request-ID": rid, "Idempotency-Key": f"{rid}-key"},
            body=body,
        )
        try:
            return code, json.loads(text) if text else {}
        except ValueError:
            return code, {}

    q = f"?environment={REMEDIATION_ENV}"
    doc = {
        "id": incident_id,
        "tenant_id": "tenant-a",
        "environment": REMEDIATION_ENV,
        "title": f"certification remediation fixture {marker}",
        "incident_state": "open",
        "severity": "medium",
        "deduplication_key": f"cert-rem-{marker}",
        "affected_assets": [f"cert-asset-{marker}"],
        "created_at": now,
        "updated_at": now,
        "opened_at": now,
        "first_observed_at": now,
        "last_observed_at": now,
    }

    def seed() -> str:
        status, _ = es("PUT", f"dataobs-incidents-v1-write/_doc/{incident_id}?refresh=wait_for", doc)
        require(status in (200, 201), f"incident fixture write returned {status}")
        return "tagged incident fixture written"

    if not rec.run("remediation: incident fixture for the approval-bound flow", seed):
        return
    try:

        def preview() -> str:
            code, detail = call("tenant-a-admin", "GET", f"/api/v1/incident-workbench/{incident_id}{q}", preview_rid)
            require(code == 200 and detail.get("revision"), f"incident detail returned {code}")
            code, body = call(
                "tenant-a-admin",
                "POST",
                f"/api/v1/incident-workbench/{incident_id}/actions/preview{q}",
                preview_rid,
                {"action_type": REMEDIATION_ACTION, "incident_revision": detail["revision"]},
            )
            require(code == 200, f"action preview returned {code}")
            require(body.get("approval_required") is True, "preview does not require approval")
            require(body.get("allowed") is False, "preview allowed an action whose executor is not configured")
            require(body.get("provider_state") == "not_configured", f"provider_state {body.get('provider_state')}")
            state["preview"] = body
            return require_event("remediation_action", preview_rid, "action_previewed")

        rec.run("remediation preview is approval-bound, not executable, and emits a durable event", preview)
        if "preview" not in state:
            return

        def request_approval() -> str:
            code, body = call(
                "tenant-a-admin",
                "POST",
                f"/api/v1/incident-automation/approvals{q}",
                f"cert-rem-request-{marker}",
                {"preview_id": state["preview"]["preview_id"], "reason": "certification", "impact": "none"},
            )
            require(code == 201, f"approval request returned {code}")
            require(body.get("state") == "requested", f"approval state {body.get('state')}")
            state["approval_id"] = body["approval_id"]
            # The product records the preview request id on the requested event; the request's own id is not stored.
            return require_event("approval_event", preview_rid, "approval_requested")

        rec.run("remediation approval request emits a durable event with tenant and request id", request_approval)
        if "approval_id" not in state:
            return
        approve_path = f"/api/v1/incident-automation/approvals/{state['approval_id']}"

        def self_approval() -> str:
            code, _ = call("tenant-a-admin", "POST", f"{approve_path}/approve{q}", f"cert-rem-self-{marker}", {})
            require(code == 403, f"self-approval returned {code}, expected 403")
            code, body = call("tenant-a-admin", "GET", f"{approve_path}{q}", f"cert-rem-get-{marker}")
            require(code == 200 and body.get("state") == "requested", f"approval state after self-approval {body}")
            return "403; approval still requested"

        rec.run("the requester cannot approve their own remediation", self_approval)

        def approve() -> str:
            user, password = REMEDIATION_APPROVER, env.get("workflow_approver_password")
            require(bool(password), "realm has no second tenant-a principal to approve; flow not exercised")
            rec.add_secret(password)
            tokens[user] = OidcClient(env["issuer"], context).login(user, password)
            rec.add_secret(tokens[user])
            code, body = call(user, "POST", f"{approve_path}/approve{q}", decide_rid, {"comment": "certification"})
            require(code == 200 and body.get("state") == "approved", f"approval decision returned {code}")
            return require_event("approval_event", decide_rid, "approval_approved")

        approved = rec.run("a second principal approval emits a durable event with tenant and request id", approve)

        def execution_refused() -> str:
            code, _ = call(
                "tenant-a-admin",
                "POST",
                f"/api/v1/incident-automation/executions{q}",
                exec_rid,
                {"preview_id": state["preview"]["preview_id"], "approval_id": state["approval_id"]},
            )
            require(code == 503, f"execution returned {code}; executor is not configured in v1.0.0, expected 503")
            for stream in REMEDIATION_STREAMS.values():
                require(
                    find(stream, exec_rid, "execution_queued", attempts=2) is None,
                    "an execution event exists for a refusal",
                )
            return "503 executor not configured; no execution event; no external side effect"

        if approved:
            rec.run("an approved remediation is still refused because no executor is configured", execution_refused)
    finally:
        try:
            es(
                "POST",
                "dataobs-incidents-v1-write/_delete_by_query?refresh=true",
                {"query": {"ids": {"values": [incident_id]}}},
            )
        except Exception:  # noqa: BLE001 - best-effort removal of a tagged fixture
            pass


def phase_audit_coverage(env: dict[str, Any], api_url: str, rec: Recorder) -> None:
    """Every audited action category the API has (iam, tenant, release) emits a durable event with tenant, environment,
    outcome and the exact request id. Remediation is exercised through the approval-bound incident-automation API
    (events in the remediation_action / approval_event streams). Credential and recovery have no API surface."""
    tokens: dict[str, str] = {}
    if not rec.run("tokens obtained for audit coverage", lambda: tokens.update(get_tokens(env, rec)) or "4 tokens"):
        return
    context = run_context(env["ca_file"])
    auth = {"Authorization": "Basic " + base64.b64encode(f"elastic:{env['es_password']}".encode()).decode()}
    rec.add_secret(auth["Authorization"].split()[1])
    marker = secrets.token_hex(4)
    seen_actions: set[str] = set()
    state: dict[str, Any] = {}

    def find_event(request_id: str) -> dict[str, Any]:
        query = {"size": 5, "query": {"bool": {"filter": [{"term": {"request_id": request_id}}]}}}
        for _ in range(12):
            status, _, text = http_request(
                "POST",
                f"https://{env['es_ip']}:9200/{SECURITY_STREAM}/_search",
                headers={**auth, "Content-Type": "application/json"},
                body=json.dumps(query).encode(),
                context=context,
            )
            hits = json.loads(text)["hits"]["hits"] if status == 200 else []
            if hits:
                return dict(hits[0]["_source"])
            time.sleep(2)
        raise AssertionError(f"no durable audit event for request {request_id} in {SECURITY_STREAM}")

    def audited(
        label: str,
        who: str,
        method: str,
        path: Any,
        *,
        status: int,
        category: str,
        action: str,
        tenant: Any,
        body: Any = None,
        if_match: Any = None,
        tenant_header: str | None = None,
        keep: str | None = None,
    ) -> bool:
        request_id = f"cert-cov-{action}-{marker}"[:100]

        def go() -> str:
            extra = {"X-Request-ID": request_id, "Idempotency-Key": f"{request_id}-key"}
            if if_match is not None:
                extra["If-Match"] = if_match(state) if callable(if_match) else if_match
            code, text = api(
                api_url,
                path(state) if callable(path) else path,
                tokens[who],
                method=method,
                tenant=tenant_header,
                extra=extra,
                body=body(state) if callable(body) else body,
            )
            require(code == status, f"{method} {label} returned {code}, expected {status}")
            if keep and text:
                state[keep] = json.loads(text)
            event = find_event(request_id)
            require(event.get("event_category") == category, f"category {event.get('event_category')}")
            require(event.get("event_action") == action, f"action {event.get('event_action')}")
            require(event.get("event_outcome") == "success", f"outcome {event.get('event_outcome')}")
            require(event.get("tenant_id") == (tenant(state) if callable(tenant) else tenant), "tenant_id differs")
            require(bool(event.get("environment")), "event has no environment")
            require(event.get("request_id") == request_id, "request id differs")
            seen_actions.add(action)
            return f"{category}/{action}: event with tenant, environment, outcome and request id"

        return rec.run(f"{label} emits a durable audit event with tenant and request id", go)

    binding = lambda s_: {  # noqa: E731
        "issuer": env["issuer"],
        "principal_type": "user",
        "principal_id": f"cert-cov-{marker}",
        "tenant_id": "tenant-a",
        "environments": ["production"],
        "roles": ["viewer"],
    }
    iam = dict(who="tenant-a-admin", tenant="tenant-a", tenant_header="tenant-a", category="iam")
    created = audited(
        "IAM role-binding create",
        method="POST",
        path="/api/v1/iam/role-bindings",
        status=201,
        action="role_binding_created",
        body=binding,
        keep="binding",
        **iam,
    )
    if created:
        bpath = lambda s_: f"/api/v1/iam/role-bindings/{s_['binding']['binding_id']}"  # noqa: E731
        updated = audited(
            "IAM role-binding update",
            method="PATCH",
            path=bpath,
            status=200,
            action="role_binding_updated",
            body={"description": "cert coverage"},
            if_match=lambda s_: s_["binding"]["etag"],
            keep="binding",
            **iam,
        )
        if updated:
            audited(
                "IAM role-binding disable",
                method="DELETE",
                path=bpath,
                status=204,
                action="role_binding_disabled",
                if_match=lambda s_: s_["binding"]["etag"],
                **iam,
            )
    env_id, tenant_id, cluster_id = f"cert-env-{marker}", f"cert-ten-{marker}", f"cert-cl-{marker}"
    plat = dict(who="platform-admin", tenant=PLATFORM_TENANT)
    sha = hashlib.sha1(marker.encode()).hexdigest()  # noqa: S324 - an arbitrary 40-hex release SHA, not a security use
    env_ok = audited(
        "platform environment create",
        method="POST",
        path="/api/v1/platform/environments",
        status=201,
        category="tenant",
        action="platform_environment_created",
        keep="env",
        body={"environment_id": env_id, "name": env_id, "region": "cert-region", "desired_state": {}},
        **plat,
    )
    if env_ok:
        audited(
            "platform environment transition",
            method="POST",
            path=f"/api/v1/platform/environments/{env_id}/transition",
            status=200,
            category="tenant",
            action="platform_environment_transitioned",
            if_match="1",
            body={"target_state": "provisioning", "reason_code": "certification"},
            **plat,
        )
        audited(
            "platform tenant request",
            method="POST",
            path="/api/v1/platform/tenants",
            status=201,
            category="tenant",
            action="platform_tenant_requested",
            keep="tenant",
            **{**plat, "tenant": tenant_id},
            body={"tenant_id": tenant_id, "requested_environment": env_id, "initial_administrators": ["oidc:cert:1"]},
        )
        audited(
            "platform tenant transition",
            method="POST",
            path=f"/api/v1/platform/tenants/{tenant_id}/approve",
            status=200,
            category="tenant",
            action="platform_tenant_transitioned",
            if_match="1",
            body={},
            **{**plat, "tenant": tenant_id},
        )
        audited(
            "platform cluster registration",
            method="POST",
            path="/api/v1/platform/clusters/register",
            status=201,
            category="tenant",
            action="platform_cluster_registered",
            body={"cluster_id": cluster_id, "kubernetes_version": "1.30.1", "region": "cert-region"},
            **plat,
        )
        audited(
            "platform installation registration",
            method="POST",
            path="/api/v1/platform/installations",
            status=201,
            category="tenant",
            action="platform_installation_registered",
            body={
                "installation_id": f"cert-in-{marker}",
                "cluster_id": cluster_id,
                "environment_id": env_id,
                "namespace": f"cert-{marker}",
                "helm_release_name": f"cert-{marker}",
                "release_sha": sha,
            },
            **plat,
        )
        plan_ok = audited(
            "release deployment plan create",
            method="POST",
            path="/api/v1/platform/deployment-plans",
            status=201,
            category="release",
            action="platform_deployment_plan_created",
            keep="plan",
            body={"environment_id": env_id, "current": {"release": "a"}, "desired": {"release": "b"}},
            **plat,
        )
        if plan_ok:
            audited(
                "release deployment plan transition",
                method="POST",
                path=lambda s_: f"/api/v1/platform/deployment-plans/{s_['plan']['plan_id']}/transition",
                status=200,
                category="release",
                action="platform_deployment_plan_transitioned",
                body={"target_state": "validated"},
                **plat,
            )
    audited(
        "release promotion validation",
        method="POST",
        path="/api/v1/platform/promotions",
        status=201,
        category="release",
        action="platform_promotion_validated",
        body={**{k: True for k in PROMOTION_EVIDENCE}, "release_sha": sha, "destination_class": "staging"},
        **plat,
    )

    remediation_flow(env, api_url, rec, tokens, auth, context, marker)

    def inventory() -> str:
        declared = declared_audit_actions()
        unaccounted = sorted(declared - seen_actions - set(AUDIT_NOT_EXERCISED))
        require(not unaccounted, f"audited actions declared by the product but not exercised live: {unaccounted}")
        return f"{len(seen_actions)} audited actions exercised; documented exemptions: {sorted(AUDIT_NOT_EXERCISED)}"

    rec.run("every audited mutation action the product declares was exercised or is a documented exemption", inventory)

    def absent_categories() -> str:
        status, text = api(
            api_url, "/openapi.json", tokens["platform-admin"], tenant=PLATFORM_TENANT
        )  # authenticated in poc/production
        require(status == 200, f"openapi returned {status}")
        paths = json.loads(text)["paths"]
        mutating = [
            f"{m.upper()} {p}"
            for p, ops in paths.items()
            for m in ops
            if m in ("post", "put", "patch", "delete") and re.search(r"credential|restore|recover", p, re.I)
        ]
        require(
            not mutating,
            f"a credential or recovery mutation route now exists and has no audit coverage here: {mutating}",
        )
        return "no credential or recovery mutation routes at the API (categories absent, not claimed)"

    rec.run("credential and recovery audit categories have no API mutation surface to audit", absent_categories)


# --- phase: support-bundle (SEC-OPERATIONS-001) ----------------------------------------------------------------------
BUNDLE_SECTION_FILES = {
    "health": "platform-health.json",
    "components": "components.json",
    "workers": "worker-heartbeats.json",
    "migrations": "migrations.json",
    "backups": "backup-summary.json",
    "release": "release-summary.json",
    "slos": "slo-evaluations.json",
    "error-budgets": "error-budgets.json",
    "support": "support-status.json",
    "diagnostics": "diagnostics.json",
    "configuration": "configuration-fingerprint.json",
    "maintenance": "maintenance-state.json",
    "known-issues": "known-issues.json",
}
MIN_BUNDLE_SECTIONS = 8


def bundle_members(path: Path) -> dict[str, str]:
    import tarfile

    with tarfile.open(path, "r:gz") as tar:
        return {m.name: (tar.extractfile(m).read().decode() if tar.extractfile(m) else "") for m in tar.getmembers()}  # type: ignore[union-attr]


def phase_support_bundle(env: dict[str, Any], api_url: str, rec: Recorder, *, repo_root: Path) -> None:
    """Build a support bundle from the running API's own platform sections with the product collector, then validate the
    bundle, its redaction and scan it. A planted-value control proves the redaction and the scan can fail."""
    import os
    import shutil

    from scripts.operations import collect_support_bundle as collector

    token_holder: dict[str, str] = {}
    if not rec.run(
        "platform administrator token obtained",
        lambda: token_holder.update(token=get_tokens(env, rec)["platform-admin"]) or "ok",
    ):
        return
    work = Path(env["work_dir"]) / "support-bundle"
    shutil.rmtree(work, ignore_errors=True)
    source = work / "source"
    source.mkdir(parents=True)
    fetched: list[str] = []

    def fetch_sections() -> str:
        for section, filename in BUNDLE_SECTION_FILES.items():
            status, text = api(api_url, f"/api/v1/platform/{section}", token_holder["token"])
            if status == 200:
                (source / filename).write_text(json.dumps(json.loads(text)))
                fetched.append(filename)
        require(len(fetched) >= MIN_BUNDLE_SECTIONS, f"only {len(fetched)} platform sections were returned")
        (source / "version.json").write_text(
            json.dumps({"version": "live-platform", "release_sha": os.environ.get("TARGET_SHA", "unknown")})
        )
        return f"{len(fetched)} of {len(BUNDLE_SECTION_FILES)} platform sections fetched from the running API"

    if not rec.run("platform sections are fetched from the running API into the bundle source", fetch_sections):
        return
    bundle = work / "support-bundle.tar.gz"

    def collect_and_validate() -> str:
        collector.collect(source, bundle, 0)
        members = bundle_members(bundle)
        allowed = collector.ALLOWLIST | {"manifest.json", "support-bundle-manifest.json", "redaction-report.json"}
        require(set(members) <= allowed, f"unexpected bundle members {sorted(set(members) - allowed)}")
        require({"manifest.json", "redaction-report.json"} <= set(members), "bundle lacks manifest or redaction report")
        manifest, report = json.loads(members["manifest.json"]), json.loads(members["redaction-report.json"])
        require(manifest["redaction_result"] == "pass" and report["verified"] is True, "redaction not verified")
        sections = [n for n in members if n in collector.ALLOWLIST]
        require(len(sections) >= MIN_BUNDLE_SECTIONS, f"bundle holds only {len(sections)} sections")
        for name, digest in manifest["checksums"].items():
            require(hashlib.sha256(members[name].encode()).hexdigest() == digest, f"checksum mismatch for {name}")
        require(sum(len(t) for t in members.values()) <= collector.MAX_TOTAL, "bundle exceeds the size bound")
        held["members"] = members
        return f"{len(sections)} allowlisted sections, manifest and redaction report valid, checksums match"

    held: dict[str, Any] = {}
    if not rec.run(
        "collector output is allowlisted, bounded, checksummed and redaction-verified", collect_and_validate
    ):
        return

    def no_leaks() -> str:
        for name, text in held["members"].items():
            leaks = scan_leaks(text, rec.secrets)
            require(not leaks, f"{name} contains: {', '.join(leaks)}")
        return f"{len(held['members'])} bundle members free of run secrets, tokens, bearer values, cookies and private keys"

    rec.run("the bundle contains no run secrets, tokens, cookies or private keys", no_leaks)

    def negative_control() -> str:
        canary = "CANARY-" + secrets.token_hex(8)
        planted = {
            "authorization": f"Bearer {canary}{'x' * 24}",
            "token": canary,
            "password": canary,
            "api_key": canary,
        }
        victim = source / "diagnostics.json"
        original = victim.read_text() if victim.exists() else "{}"
        victim.write_text(json.dumps({**json.loads(original), **planted}))
        try:
            control = work / "planted.tar.gz"
            collector.collect(source, control, 0)
            members = bundle_members(control)
        finally:
            victim.write_text(original)
        require(not any(canary in text for text in members.values()), "a planted value survived redaction")
        reported = {f["path"].rsplit(".", 1)[-1] for f in json.loads(members["redaction-report.json"])["findings"]}
        require(set(planted) <= reported, f"the redaction report missed {sorted(set(planted) - reported)}")
        require(scan_leaks(json.dumps(planted), []), "the leak scan is blind to planted values")
        return "planted sensitive keys are redacted and reported; the scan detects unredacted ones"

    rec.run("negative control: planted sensitive values are redacted, reported and detectable", negative_control)

    def publish() -> str:
        require(rec.failed == 0, "a check failed: the bundle is not published as evidence")
        target = Path(env["work_dir"]) / "diagnostics" / "support-bundle"
        target.mkdir(parents=True, exist_ok=True)
        shutil.copy(bundle, target / bundle.name)
        (target / "redaction-report.json").write_text(held["members"]["redaction-report.json"])
        return "bundle and redaction report copied to diagnostics"

    rec.run("a clean bundle is kept as evidence", publish)


# --- phase: telemetry-leak (SEC-SECRETS-002) --------------------------------------------------------------------------
TELEMETRY_INDEX_PATTERNS = ("traces-*otel*", "metrics-*otel*", "logs-*otel*")
TELEMETRY_ROUTES = ("/api/v1/auth/me", "/api/v1/auth/config", "/healthz", "/readyz")


def collect_telemetry(
    es: Callable[[str, str, Any], dict[str, Any]], marker: str, *, size: int = 2000
) -> tuple[str, int]:
    """Serialized telemetry documents the collector exported to Elasticsearch, and how many carry ``marker``."""
    corpus: list[str] = []
    for pattern in TELEMETRY_INDEX_PATTERNS:
        result = es(
            "POST",
            f"/{pattern}/_search?ignore_unavailable=true&allow_no_indices=true",
            {"size": size, "query": {"match_all": {}}},
        )
        corpus.extend(
            json.dumps(hit.get("_source", {}), sort_keys=True) for hit in result.get("hits", {}).get("hits", [])
        )
    text = "\n".join(corpus)
    return text, text.count(marker)


def clean_telemetry_findings(text: str, run_secrets: list[str], canary: str) -> list[str]:
    """Leak classes in exported telemetry. The planted canary is registered as a secret only so the recorder scrubs it
    from output; it is expected in the export (the negative control asserts it). Every other run secret must be absent.
    """
    return scan_leaks(text, [s for s in run_secrets if s != canary])


def phase_telemetry_leak(
    env: dict[str, Any], api_url: str, rec: Recorder, *, kube_context: str, namespace: str
) -> None:
    """The API exports through the chart's OpenTelemetry collector into Elasticsearch; the exported documents are scanned
    for the run's tokens, passwords and credential shapes. A canary planted in a request id (which the API records as a span
    attribute) must be detected by the same scanner, otherwise a clean result proves nothing."""

    def collector_ready() -> str:
        found = kubectl_json(
            kube_context, "-n", namespace, "get", "deployments", "-l", "app.kubernetes.io/component=otel-collector"
        )
        require(found.get("items"), "the OpenTelemetry collector Deployment is not installed")
        status = found["items"][0].get("status", {})
        require(status.get("availableReplicas", 0) >= 1, "no collector replica is available")
        return "collector deployment available"

    if not rec.run("OpenTelemetry collector is installed and available", collector_ready):
        return
    tokens: dict[str, str] = {}
    if not rec.run("tokens obtained for telemetry probes", lambda: tokens.update(get_tokens(env, rec)) or "4 tokens"):
        return
    context = run_context(env["ca_file"])
    auth = {"Authorization": "Basic " + base64.b64encode(f"elastic:{env['es_password']}".encode()).decode()}
    rec.add_secret(auth["Authorization"].split()[1])
    base = f"https://{env['es_ip']}:9200"

    def es(method: str, path: str, body: Any = None) -> dict[str, Any]:
        status, _, text = http_request(
            method,
            base + path,
            headers={**auth, "Content-Type": "application/json"},
            body=None if body is None else json.dumps(body).encode(),
            context=context,
        )
        require(status < 300, f"Elasticsearch {method} {path.split('?')[0]} returned {status}")
        return json.loads(text or "{}")

    marker = secrets.token_hex(6)
    canary = f"CANARYTELEM{secrets.token_hex(8)}"
    rec.add_secret(canary)

    def drive() -> str:
        sent = 0
        for user, token in tokens.items():
            for route in TELEMETRY_ROUTES:
                api(api_url, route, token, tenant="tenant-a", extra={"X-Request-ID": f"cert-tel-{marker}-{sent}"})
                sent += 1
        api(api_url, "/api/v1/auth/me", tokens["tenant-a-admin"], tenant="tenant-a", extra={"X-Request-ID": canary})
        return f"{sent + 1} requests sent through the API"

    rec.run("traffic driven through the API with every user token", drive)
    held: dict[str, Any] = {}

    def exported() -> str:
        deadline = time.monotonic() + 120
        text, hits = "", 0
        while time.monotonic() < deadline:
            es(
                "POST",
                "/traces-*otel*,metrics-*otel*,logs-*otel*/_refresh?ignore_unavailable=true&allow_no_indices=true",
            )
            text, hits = collect_telemetry(es, canary)
            if hits and text.count(f"cert-tel-{marker}") >= 1:
                break
            time.sleep(5)
        require(hits, "the canary request never reached Elasticsearch through the collector")
        require(text.count(f"cert-tel-{marker}") >= 1, "no marked API span reached Elasticsearch through the collector")
        held["text"] = text
        return f"{len(text)} bytes of exported telemetry, API spans present"

    if not rec.run("API telemetry reached Elasticsearch through the collector", exported):
        return

    def clean_scan() -> str:
        found = clean_telemetry_findings(held["text"], rec.secrets, canary)
        require(not found, f"exported telemetry contains: {', '.join(sorted(set(found)))}")
        return "no tokens, passwords, JWT, bearer, cookie or private-key material in exported telemetry"

    rec.run("exported telemetry holds no run tokens or secrets", clean_scan)

    def negative_control() -> str:
        found = scan_leaks(held["text"], rec.secrets, [canary])
        require("planted canary" in found, "the telemetry scan did not detect the planted canary")
        require(not scan_leaks(held["text"].replace(canary, ""), rec.secrets), "removing the canary left findings")
        return "planted canary exported by the API is detected by the scan"

    rec.run("negative control: a planted canary in exported telemetry is detected", negative_control)


# --- phase: iam-governance (SEC-AUTHZ-002) ---------------------------------------------------------------------------
ROLE_BINDING_ALIAS = "dataobs-role-bindings-v1"
ADMIN_COUNT_QUERY = {
    "query": {
        "bool": {
            "filter": [
                {"term": {"active": True}},
                {"term": {"roles": "platform_admin"}},
                {"exists": {"field": "environments"}},
            ]
        }
    }
}


def phase_iam_governance(env: dict[str, Any], api_url: str, rec: Recorder) -> None:
    """Canonical roles only, and the last platform administrator can neither be deleted, disabled, demoted nor rescoped.
    Administrator bindings are fixtures written straight to Elasticsearch (the API cannot create one without an approved
    privileged grant); every call under test goes through the API."""
    tokens: dict[str, str] = {}
    if not rec.run("tokens obtained for IAM governance", lambda: tokens.update(get_tokens(env, rec)) or "4 tokens"):
        return
    context = run_context(env["ca_file"])
    auth = {"Authorization": "Basic " + base64.b64encode(f"elastic:{env['es_password']}".encode()).decode()}
    rec.add_secret(auth["Authorization"].split()[1])
    marker = secrets.token_hex(5)
    base = f"https://{env['es_ip']}:9200"
    fixtures: list[str] = []

    def es(method: str, path: str, body: Any = None) -> dict[str, Any]:
        status, _, text = http_request(
            method,
            f"{base}{path}",
            headers={**auth, "Content-Type": "application/json"},
            body=json.dumps(body).encode() if body is not None else None,
            context=context,
        )
        require(status in (200, 201), f"Elasticsearch {method} {path.split('?')[0]} returned {status}")
        return dict(json.loads(text))

    def seed_admin(name: str) -> dict[str, Any]:
        from services.security.role_binding_repository import RoleBinding

        binding = RoleBinding.new(
            issuer=env["issuer"],
            principal_type="user",
            principal_id=f"cert-admin-{name}-{marker}",
            tenant_id=PLATFORM_TENANT,
            environments=["production"],
            roles=["platform_admin"],
            actor="certification-fixture",
        )
        es("PUT", f"/{ROLE_BINDING_ALIAS}/_doc/{binding.binding_id}?refresh=wait_for", binding.document())
        fixtures.append(binding.binding_id)
        return binding.document()

    def current(binding_id: str) -> dict[str, Any]:
        return dict(es("GET", f"/{ROLE_BINDING_ALIAS}/_doc/{binding_id}")["_source"])

    def admin_count() -> int:
        return int(es("POST", f"/{ROLE_BINDING_ALIAS}/_count", ADMIN_COUNT_QUERY)["count"])

    def call(method: str, binding: dict[str, Any], body: Any = None) -> tuple[int, str]:
        return api(
            api_url,
            f"/api/v1/iam/role-bindings/{binding['binding_id']}",
            tokens["platform-admin"],
            method=method,
            extra={"If-Match": current(binding["binding_id"])["etag"]},
            body=body,
        )

    try:
        held: dict[str, Any] = {}

        def precondition() -> str:
            before = admin_count()
            require(before == 0, f"{before} active platform administrator bindings already exist; precondition not met")
            held["first"] = seed_admin("one")
            require(admin_count() == 1, "fixture did not establish exactly one administrator")
            return "exactly one active platform administrator binding"

        if not rec.run("fixture: exactly one platform administrator binding exists", precondition):
            return
        first = held["first"]

        def refused(label: str, method: str, body: Any = None) -> str:
            status, text = call(method, first, body)
            require(status == 409 and error_code(text) == "last_administrator", f"{label} returned {status}")
            after = current(first["binding_id"])
            require(after["active"] and after["roles"] == ["platform_admin"], f"{label} changed the binding")
            require(admin_count() == 1, f"{label} left {admin_count()} administrators")
            return "409 last_administrator; binding unchanged"

        rec.run("DELETE of the last administrator is refused", lambda: refused("DELETE", "DELETE"))
        rec.run(
            "PATCH active=false on the last administrator is refused",
            lambda: refused("PATCH", "PATCH", {"active": False}),
        )
        rec.run(
            "PATCH removing platform_admin from the last administrator is refused",
            lambda: refused("PATCH", "PATCH", {"roles": ["viewer"]}),
        )
        rec.run(
            "PATCH rescoping the last administrator to no environment is refused",
            lambda: refused("PATCH", "PATCH", {"environments": []}),
        )

        def second_admin_allows_one_removal() -> str:
            second = seed_admin("two")
            require(admin_count() == 2, "second administrator fixture missing")
            status, text = call("PATCH", second, {"roles": ["viewer"]})
            require(status == 200, f"demoting one of two administrators returned {status} ({error_code(text)})")
            require(admin_count() == 1, "the demotion did not take effect")
            status, text = call("DELETE", first)
            require(
                status == 409 and error_code(text) == "last_administrator", "the remaining administrator was removable"
            )
            return "one of two administrators can be demoted; the remaining one is protected"

        rec.run("control: protection blocks only the last administrator", second_admin_allows_one_removal)

        def binding_body(roles: list[str]) -> dict[str, Any]:
            return {
                "issuer": env["issuer"],
                "principal_type": "user",
                "principal_id": f"cert-roles-{marker}",
                "tenant_id": "tenant-a",
                "environments": ["production"],
                "roles": roles,
            }

        def unknown_role_create() -> str:
            status, text = api(
                api_url,
                "/api/v1/iam/role-bindings",
                tokens["tenant-a-admin"],
                method="POST",
                tenant="tenant-a",
                extra={"Idempotency-Key": f"cert-unknown-{marker}"},
                body=binding_body(["viewer", "not-a-canonical-role"]),
            )
            require(status == 422 and error_code(text) == "unknown_role", f"unknown role returned {status}")
            return "422 unknown_role"

        rec.run("a binding with an unknown role is rejected on create", unknown_role_create)

        def unknown_role_patch() -> str:
            status, text = api(
                api_url,
                "/api/v1/iam/role-bindings",
                tokens["tenant-a-admin"],
                method="POST",
                tenant="tenant-a",
                extra={"Idempotency-Key": f"cert-canon-{marker}"},
                body=binding_body(["viewer"]),
            )
            require(status == 201, f"control: a canonical-role binding returned {status}")
            created = json.loads(text)
            fixtures.append(created["binding_id"])
            status, text = api(
                api_url,
                f"/api/v1/iam/role-bindings/{created['binding_id']}",
                tokens["tenant-a-admin"],
                method="PATCH",
                tenant="tenant-a",
                extra={"If-Match": created["etag"]},
                body={"roles": ["root"]},
            )
            require(status == 422 and error_code(text) == "unknown_role", f"unknown role patch returned {status}")
            return "canonical role accepted (201); unknown role on PATCH refused (422 unknown_role)"

        rec.run("a canonical role binding is accepted and an unknown role is rejected on PATCH", unknown_role_patch)
    finally:
        for binding_id in fixtures:
            try:
                es("DELETE", f"/{ROLE_BINDING_ALIAS}/_doc/{binding_id}?refresh=wait_for")
            except Exception as exc:  # noqa: BLE001 - cleanup failure is its own recorded failure
                rec.lines.append(("fail", "fixture cleanup", rec.scrub(f"{type(exc).__name__}: {exc}")))


# --- phase: privileged-access ------------------------------------------------------------------------------------
PA_PATH = "/api/v1/iam/privileged-access/requests"
BG_PATH = "/api/v1/iam/break-glass/requests"
# Platform-only permission (tenants:provision) a tenant administrator lacks. An empty body never creates anything:
# a request that passes authorization fails validation (400/422), one that does not is denied (403).
ELEVATION_PROBE = "/api/v1/platform/tenants"
STEP_UP_CACHE_SECONDS = 240  # well inside the 600 s strong-authentication age bound


# --- phase: route-authz (SEC-AUTHZ-001) ---------------------------------------------------------------------------------
NO_ROLE_USER = "no-role-user"  # realm user in no group: authenticates, holds no role and therefore no permission
PROBE_SEGMENT = "cert-probe"  # placeholder for every path parameter; never an identifier that exists
ROUTE_METHODS = ("get", "post", "put", "patch", "delete")
POLICY_MISSING = "permission_policy_missing"
# A permitted token must reach the route handler. Handler-level 403s (for example inspection_disabled) are fine; only the
# two authorisation-layer refusals mean the policy did not admit a token that holds the permission.
PERMITTED_REFUSAL_CODES = frozenset({POLICY_MISSING, "permission_denied"})


def openapi_operations(document: dict[str, Any]) -> list[tuple[str, str]]:
    """Every (METHOD, template) operation in an OpenAPI document, sorted; path parameters stay as ``{name}``."""
    paths: Any = document.get("paths")
    if not isinstance(paths, dict) or not paths:
        raise AssertionError("OpenAPI document has no paths")
    return sorted((m.upper(), p) for p, item in paths.items() for m in item if m in ROUTE_METHODS)


def runtime_template(method: str, openapi_template: str) -> str:
    """The route template the API authorises against. OpenAPI drops Starlette path converters (``{name:path}`` is
    published as ``{name}``) but the runtime policy keys keep them, so map back to the registered explicit key."""
    from src.security.route_policy import EXPLICIT_ROUTES

    for explicit_method, explicit_template in EXPLICIT_ROUTES:
        if explicit_method == method and re.sub(r"\{([^}:]+):[^}]+\}", r"{\1}", explicit_template) == openapi_template:
            return explicit_template
    return openapi_template


def concrete_path(template: str) -> str:
    return re.sub(r"\{[^}]+\}", PROBE_SEGMENT, template)


def probe_route(
    api_url: str, method: str, template: str, token: str | None, *, send_invalid_body: bool = False
) -> tuple[int, str | None]:
    """One request. With ``send_invalid_body`` a body-bearing route gets malformed JSON, which FastAPI refuses with 422
    after the authentication dependency has run, so a permitted probe can never create or change anything."""
    raw = b"{" if send_invalid_body and method not in {"GET", "DELETE"} else None
    status, text = api(api_url, concrete_path(template), token, method=method, raw=raw)
    return status, error_code(text)


def phase_route_authz(env: dict[str, Any], api_url: str, rec: Recorder) -> None:
    """Live sweep over every OpenAPI operation of the running API.

    No token -> 401. A token without the permission -> 403 permission_denied. A token that holds the route's permission
    is not refused as permission_policy_missing (or permission_denied). Public routes are the reviewed allow-list."""
    from src.security.route_policy import PUBLIC_ROUTES, permission_for_route

    context = run_context(env["ca_file"])
    held: dict[str, Any] = {}

    def login(user: str, password: str | None) -> str:
        require(password, f"{user} is not part of this install (start_keycloak.sh)")
        token = OidcClient(env["issuer"], context).login(user, str(password))
        rec.add_secret(token)
        return token

    def tokens() -> str:
        held["admin"] = login("platform-admin", env["users"]["platform-admin"])
        held["bare"] = login(NO_ROLE_USER, env.get("no_role_password"))
        return "platform-admin and role-less tokens obtained"

    if not rec.run("tokens obtained for the route sweep", tokens):
        return

    def role_less_holds_nothing() -> str:
        status, text = api(api_url, "/api/v1/auth/me", held["admin"])
        require(status == 200, f"control: platform-admin /auth/me returned {status}")
        held["admin_permissions"] = set(json.loads(text).get("permissions", []))
        status, text = api(api_url, "/api/v1/auth/me", held["bare"])
        require(status == 403 and error_code(text) == "permission_denied", f"role-less token: {status}")
        return f"role-less user is refused (403 permission_denied); platform-admin holds {len(held['admin_permissions'])} permissions"

    if not rec.run("control: the role-less token authenticates but holds no permission", role_less_holds_nothing):
        return

    def operations() -> str:
        status, text = api(api_url, "/openapi.json", held["admin"])
        require(status == 200, f"OpenAPI document returned {status}")
        held["ops"] = openapi_operations(json.loads(text))
        return f"{len(held['ops'])} operations"

    if not rec.run("OpenAPI document lists the operations to sweep", operations):
        return
    ops: list[tuple[str, str]] = held["ops"]
    public = [op for op in ops if op in PUBLIC_ROUTES]
    protected = [op for op in ops if op not in PUBLIC_ROUTES]

    def policy_known() -> str:
        problems = []
        for method, template in protected:
            try:
                permission = permission_for_route(method, runtime_template(method, template))
            except LookupError:
                problems.append(f"{method} {template}")
                continue
            if permission is None or permission.value not in held["admin_permissions"]:
                problems.append(f"{method} {template}")
        require(not problems, f"{len(problems)} operations have no policy or an unheld permission: {problems[:5]}")
        return f"{len(protected)} protected operations, each with one policy permission the permitted token holds"

    rec.run("every protected operation has a policy permission that the permitted token holds", policy_known)

    def sweep(label: str, token: str | None, expected: tuple[int, str | None], *, invalid_body: bool = False) -> str:
        bad: list[str] = []
        for method, template in protected:
            status, code = probe_route(api_url, method, template, token, send_invalid_body=invalid_body)
            if (status, code if expected[1] else None) != expected:
                bad.append(f"{method} {template} -> {status} {code}")
        require(not bad, f"{label}: {len(bad)} of {len(protected)} operations differ: {bad[:5]}")
        return f"{len(protected)} operations"

    rec.run("no token: every protected operation answers 401", lambda: sweep("no token", None, (401, None)))
    rec.run(
        "role-less token: every protected operation answers 403 permission_denied",
        lambda: sweep("role-less", held["bare"], (403, "permission_denied")),
    )

    def permitted() -> str:
        refused: list[str] = []
        seen: dict[int, int] = {}
        for method, template in protected:
            status, code = probe_route(api_url, method, template, held["admin"], send_invalid_body=True)
            seen[status] = seen.get(status, 0) + 1
            if status == 401 or (status == 403 and code in PERMITTED_REFUSAL_CODES):
                refused.append(f"{method} {template} -> {status} {code}")
        require(not refused, f"{len(refused)} of {len(protected)} operations refuse a permitted token: {refused[:5]}")
        require(sum(seen.values()) == len(protected) and len(protected) > 0, "no operation was probed")
        return "statuses " + ", ".join(f"{k}:{v}" for k, v in sorted(seen.items()))

    rec.run("permitted token: no operation is refused as permission_policy_missing or permission_denied", permitted)

    def public_routes_open() -> str:
        for method, template in public:
            status, _ = probe_route(api_url, method, template, None)
            require(status == 200, f"{method} {template} returned {status} without a token")
        return f"{len(public)} public operations answer without a token"

    if public:
        rec.run("allow-listed public operations answer without a token", public_routes_open)


def _find_key(payload: Any, key: str) -> Any:
    if isinstance(payload, dict):
        if key in payload:
            return payload[key]
        for value in payload.values():
            found = _find_key(value, key)
            if found is not None:
                return found
    return None


class _Resp:
    def __init__(self, status: int, headers: dict[str, str], text: str) -> None:
        self.status, self.headers, self.text = status, headers, text
        try:
            self.json: Any = json.loads(text)
        except ValueError:
            self.json = {}

    @property
    def code(self) -> str | None:
        return find_code(self.json)

    @property
    def reason(self) -> str | None:
        found = _find_key(self.json, "reason")
        return found if isinstance(found, str) else None

    @property
    def etag(self) -> str:
        return self.headers.get("etag", "")


class _PrivilegedClient:
    """Token cache and API calls for the privileged-access phase. Token values are only ever held in memory."""

    def __init__(self, env: dict[str, Any], api_url: str, rec: Recorder) -> None:
        self.env, self.api_url, self.rec = env, api_url, rec
        self.oidc = OidcClient(env["issuer"], run_context(env["ca_file"]))
        self.cache: dict[tuple[str, bool], tuple[float, str]] = {}

    def token(self, user: str, *, step_up: bool) -> str:
        key = (user, step_up)
        cached = self.cache.get(key)
        if cached and time.time() - cached[0] < STEP_UP_CACHE_SECONDS:
            return cached[1]
        password = self.env["privileged_users"].get(user) or self.env["users"][user]
        token = self.oidc.login(user, password, otp_secret=self.env["otp_secrets"][user] if step_up else None)
        self.rec.add_secret(token)
        self.cache[key] = (time.time(), token)
        return token

    def call(
        self,
        token: str | None,
        method: str,
        path: str,
        *,
        body: Any = None,
        tenant: str | None = "tenant-a",
        environment: str | None = "production",
        headers: dict[str, str] | None = None,
    ) -> _Resp:
        sent = {"X-Request-ID": f"cert-priv-{secrets.token_hex(6)}", **(headers or {})}
        if token:
            sent["Authorization"] = f"Bearer {token}"
        if tenant is not None:
            sent["X-DataObs-Tenant"] = tenant
        if environment is not None:
            sent["X-DataObs-Environment"] = environment
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            sent["Content-Type"] = "application/json"
        status, response_headers, text = http_request(method, f"{self.api_url}{path}", headers=sent, body=data)
        resp = _Resp(status, response_headers, text)
        resp.request_id = sent["X-Request-ID"]  # type: ignore[attr-defined]
        return resp


def _expect(resp: _Resp, status: int, code: str | None = None, reason: str | None = None) -> _Resp:
    require(resp.status == status, f"expected {status}, got {resp.status} ({resp.code})")
    if code is not None:
        require(resp.code == code, f"expected code {code}, got {resp.code}")
    if reason is not None:
        require(resp.reason == reason, f"expected reason {reason}, got {resp.reason}")
    return resp


def _ordered_subsequence(actual: list[str], expected: list[str]) -> bool:
    iterator = iter(actual)
    return all(any(item == candidate for candidate in iterator) for item in expected)


def phase_privileged_access(env: dict[str, Any], api_url: str, rec: Recorder) -> None:
    """Full privileged-access lifecycle (SEC-PRIV-001/002) through the API with real Keycloak OTP step-up users."""
    if not rec.run(
        "step-up users and TOTP secrets are present in the realm environment",
        lambda: require(
            len(env.get("privileged_users", {})) == len(PRIVILEGED_USERS)
            and len(env.get("otp_secrets", {})) == len(PRIVILEGED_USERS),
            "realm was rendered without the privileged-access users",
        )
        or "4 users",
    ):
        return
    ca_context = run_context(env["ca_file"])
    es_auth = {"Authorization": "Basic " + base64.b64encode(f"elastic:{env['es_password']}".encode()).decode()}
    rec.add_secret(es_auth["Authorization"].split()[1])
    marker = secrets.token_hex(5)
    justification = f"cert-justification-{marker} planned privileged change"
    change_ref = f"CHG-CERT-{marker}"
    holder: dict[str, Any] = {}

    def init() -> str:
        holder["c"] = _PrivilegedClient(env, api_url, rec)
        return "OIDC discovery reached"

    if not rec.run("OIDC client initialised for the privileged-access phase", init):
        return
    c: _PrivilegedClient = holder["c"]
    requester, approver1, approver2 = "tenant-a-requester", "tenant-a-approver-1", "tenant-a-approver-2"
    st: dict[str, Any] = {}

    def es_search(query: dict[str, Any]) -> list[dict[str, Any]]:
        status, _, text = http_request(
            "POST",
            f"https://{env['es_ip']}:9200/{SECURITY_STREAM}/_search",
            headers={**es_auth, "Content-Type": "application/json"},
            body=json.dumps(query).encode(),
            context=ca_context,
        )
        require(status == 200, f"audit stream search returned {status}")
        return [hit["_source"] for hit in json.loads(text)["hits"]["hits"]]

    def es_events_for_grant(grant_id: str, wanted: list[str]) -> list[dict[str, Any]]:
        query = {
            "size": 100,
            "sort": [{"@timestamp": "asc"}],
            "query": {"bool": {"filter": [{"term": {"grant_id": grant_id}}]}},
        }
        events: list[dict[str, Any]] = []
        for _ in range(12):
            events = es_search(query)
            if _ordered_subsequence([e.get("event_action", "") for e in events], wanted):
                return events
            time.sleep(2)
        return events

    def create(path: str, token: str, body: dict[str, Any], key: str | None = None) -> _Resp:
        return c.call(
            token, "POST", path, body=body, headers={"Idempotency-Key": key or f"cert-{secrets.token_hex(8)}"}
        )

    def verb(path: str, grant: dict[str, Any], name: str, token: str, etag: str | None, **kwargs: Any) -> _Resp:
        headers = {"If-Match": etag} if etag else {}
        return c.call(token, "POST", f"{path}/{grant['grant_id']}/{name}", headers=headers, **kwargs)

    def approver_etag(path: str, grant: dict[str, Any]) -> str:
        """The approver reads the request itself (read-only access) to obtain the current ETag."""
        read = _expect(c.call(c.token(approver1, step_up=False), "GET", f"{path}/{grant['grant_id']}"), 200)
        require(read.etag, "approver read returned no ETag")
        return read.etag

    def role_request(roles: list[str], minutes: int = 60, **extra: Any) -> dict[str, Any]:
        return {
            "roles": roles,
            "justification": justification,
            "change_reference": change_ref,
            "duration_minutes": minutes,
            **extra,
        }

    def probe(token: str, **kwargs: Any) -> _Resp:
        return c.call(token, "POST", ELEVATION_PROBE, body={}, **kwargs)

    # ---- baseline and request validation
    def baseline_denied() -> str:
        _expect(probe(c.token(requester, step_up=False)), 403)
        return "403 without a grant"

    rec.run("a tenant administrator cannot use a platform-only permission without a grant", baseline_denied)

    def missing_idempotency() -> str:
        _expect(
            c.call(c.token(requester, step_up=False), "POST", PA_PATH, body=role_request(["platform_admin"])),
            400,
            "idempotency_key_required",
        )
        return "400 idempotency_key_required"

    rec.run("request creation without an Idempotency-Key is refused", missing_idempotency)

    def ineligible_inputs() -> str:
        token = c.token(requester, step_up=False)
        _expect(create(PA_PATH, token, role_request(["viewer"])), 422, "role_not_eligible")
        _expect(create(PA_PATH, token, role_request(["platform_admin"], minutes=9999)), 422, "duration_out_of_bounds")
        bg = {
            "permissions": ["tenants:provision"],
            "justification": justification,
            "change_reference": change_ref,
            "duration_minutes": 30,
        }
        _expect(create(BG_PATH, token, bg), 422, "permission_not_eligible")
        bg = {**bg, "permissions": ["iam:write"], "duration_minutes": 121}
        _expect(create(BG_PATH, token, bg), 422, "duration_out_of_bounds")
        _expect(
            create(PA_PATH, token, role_request(["platform_admin"], justification="n/a")), 422, "justification_invalid"
        )
        return "ineligible role, permission, duration and justification are rejected with 422"

    rec.run("ineligible roles, permissions, durations and justifications are rejected", ineligible_inputs)

    def start_window() -> str:
        token = c.token(requester, step_up=False)
        _expect(
            create(PA_PATH, token, role_request(["platform_admin"], starts_at="2999-01-01T00:00:00Z")),
            422,
            "start_out_of_bounds",
        )
        _expect(
            create(PA_PATH, token, role_request(["platform_admin"], starts_at="2999-01-01T00:00:00")),
            422,
            "start_out_of_bounds",
        )
        return "a start beyond the window or without a UTC offset is refused"

    rec.run("a start time beyond the window or without a UTC offset is refused", start_window)

    # ---- request creation
    def request_created() -> str:
        key = f"cert-key-{marker}"
        # The grant id is derived from the start time, so a replay must repeat it exactly.
        starts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        first = _expect(
            create(PA_PATH, c.token(requester, step_up=False), role_request(["platform_admin"], starts_at=starts), key),
            201,
        )
        st["a"], st["a_etag_requester"], st["a_request_id"] = (
            first.json,
            first.etag,
            first.request_id,  # type: ignore[attr-defined]
        )
        require(first.json["state"] == "requested" and first.etag, "unexpected created grant")
        replay = _expect(
            create(PA_PATH, c.token(requester, step_up=False), role_request(["platform_admin"], starts_at=starts), key),
            200,
        )
        require(replay.json["grant_id"] == first.json["grant_id"], "idempotent replay returned another grant")
        conflict = create(
            PA_PATH,
            c.token(requester, step_up=False),
            role_request(["platform_admin"], minutes=61, starts_at=starts),
            key,
        )
        _expect(conflict, 409, "idempotency_conflict")
        return "201, idempotent replay 200, key reuse with another body 409"

    rec.run(
        "the requester creates a platform_admin elevation request (201) and replays it idempotently", request_created
    )

    def readers() -> str:
        grant = st["a"]
        own = _expect(c.call(c.token(requester, step_up=False), "GET", f"{PA_PATH}/{grant['grant_id']}"), 200)
        require(own.json["grant_id"] == grant["grant_id"], "requester cannot read own grant")
        _expect(
            c.call(
                c.token("tenant-b-approver", step_up=False), "GET", f"{PA_PATH}/{grant['grant_id']}", tenant="tenant-a"
            ),
            403,
        )
        return "requester reads own grant; a tenant-b principal is denied"

    rec.run("the requester can read their own request", readers)

    def approver_reads() -> str:
        grant = st["a"]
        token = c.token(approver1, step_up=False)
        detail = _expect(c.call(token, "GET", f"{PA_PATH}/{grant['grant_id']}"), 200)
        require(detail.json["grant_id"] == grant["grant_id"], "approver read another grant")
        require(detail.etag, "approver read returned no ETag")
        listing = _expect(c.call(token, "GET", f"{PA_PATH}?state=requested"), 200)
        require(
            any(item.get("grant_id") == grant["grant_id"] for item in listing.json["items"]),
            "approver list does not include the tenant request",
        )
        bg_listing = _expect(c.call(token, "GET", BG_PATH), 200)
        require(isinstance(bg_listing.json.get("items"), list), "approver cannot list break-glass requests")
        text = detail.text + listing.text
        require(
            "Bearer" not in text and "acr" not in detail.json and "amr" not in detail.json, "read exposes auth data"
        )
        require(not find_secrets_in_text(text, rec.secrets), "approver read exposed secrets or tokens")
        # Read-only: the approver role alone can neither create nor activate.
        _expect(create(PA_PATH, token, role_request(["security_auditor"])), 403)
        _expect(verb(PA_PATH, grant, "activate", c.token(approver1, step_up=True), detail.etag), 403)
        st["a_etag"] = detail.etag  # the approver obtains the ETag from its own read, not from the requester
        require(st["a_etag"] == st["a_etag_requester"], "approver ETag differs from the requested grant")
        return "approver lists and reads in tenant-a (200, ETag); create and activate stay 403"

    rec.run("an approver can read requests in their own tenant and obtains the ETag themselves", approver_reads)

    def approver_cross_tenant_read() -> str:
        grant = st["a"]
        token_b = c.token("tenant-b-approver", step_up=False)
        _expect(
            c.call(token_b, "GET", f"{PA_PATH}/{grant['grant_id']}", tenant="tenant-a"), 403, "tenant_access_denied"
        )
        _expect(c.call(token_b, "GET", PA_PATH, tenant="tenant-a"), 403, "tenant_access_denied")
        own = _expect(c.call(token_b, "GET", PA_PATH, tenant="tenant-b"), 200)
        require(
            all(item.get("grant_id") != grant["grant_id"] for item in own.json["items"]),
            "tenant-b approver list leaked a tenant-a request",
        )
        return "tenant-b approver: tenant-a read 403 tenant_access_denied; own-tenant list excludes tenant-a requests"

    rec.run("an approver cannot read another tenant's requests", approver_cross_tenant_read)

    def events_requested() -> str:
        events = es_events_for_grant(st["a"]["grant_id"], ["privileged_access_requested"])
        match = [e for e in events if e.get("event_action") == "privileged_access_requested"]
        require(match, "no privileged_access_requested event")
        event = match[0]
        require(
            event.get("tenant_id") == "tenant-a" and event.get("request_id") == st["a_request_id"],
            "event lacks tenant or request id",
        )
        return "event present with tenant and request id"

    rec.run("request creation emits a durable audit event with tenant and request id", events_requested)

    # ---- approval denials
    def approver_role_required() -> str:
        _expect(
            verb(PA_PATH, st["a"], "approve", c.token("tenant-a-admin", step_up=False), st["a_etag"]),
            403,
            "approver_role_required",
        )
        return "403 approver_role_required (tenant_admin permission alone does not approve)"

    rec.run("an administrator without the approver role cannot approve", approver_role_required)

    def self_approval() -> str:
        _expect(
            verb(PA_PATH, st["a"], "approve", c.token(requester, step_up=True), st["a_etag"]),
            409,
            "grant_transition_denied",
            "self_approval",
        )
        return "409 self_approval"

    rec.run("the requester cannot approve their own request (even holding the approver role)", self_approval)

    def approval_needs_if_match() -> str:
        _expect(verb(PA_PATH, st["a"], "approve", c.token(approver1, step_up=True), None), 428, "if_match_required")
        _expect(verb(PA_PATH, st["a"], "approve", c.token(approver1, step_up=True), '"stale"'), 409, "etag_mismatch")
        return "428 without If-Match, 409 with a stale ETag"

    rec.run("approval requires a current If-Match ETag", approval_needs_if_match)

    def approval_needs_step_up() -> str:
        _expect(
            verb(PA_PATH, st["a"], "approve", c.token(approver1, step_up=False), st["a_etag"]),
            403,
            "strong_auth_required",
            "acr_not_accepted",
        )
        return "403 strong_auth_required acr_not_accepted"

    rec.run("approval with a password-only token (acr below LoA 2) is refused", approval_needs_step_up)

    def cross_tenant() -> str:
        token_b = c.token("tenant-b-approver", step_up=True)
        _expect(
            verb(PA_PATH, st["a"], "approve", token_b, st["a_etag"], tenant="tenant-a"), 403, "tenant_access_denied"
        )
        denied = verb(PA_PATH, st["a"], "approve", token_b, st["a_etag"], tenant="tenant-b")
        _expect(denied, 404, "grant_not_found")
        st["cross_request_id"] = denied.request_id  # type: ignore[attr-defined]
        return "tenant-a header 403 tenant_access_denied, own tenant 404 grant_not_found"

    rec.run("a tenant-b approver cannot approve a tenant-a request", cross_tenant)

    def cross_tenant_audited() -> str:
        query = {"size": 5, "query": {"bool": {"filter": [{"term": {"request_id": st["cross_request_id"]}}]}}}
        for _ in range(10):
            events = es_search(query)
            if events:
                event = events[0]
                require(
                    event.get("tenant_id") == "tenant-b" and event.get("reason_code") == "cross_tenant",
                    "unexpected denial event",
                )
                return "denial recorded in the caller's tenant with reason cross_tenant"
            time.sleep(2)
        raise AssertionError("no audit event for the cross-tenant attempt")

    rec.run("a cross-tenant attempt is audited in the caller's tenant", cross_tenant_audited)

    # ---- approvals (platform_admin needs two distinct approvers)
    def first_approval() -> str:
        resp = _expect(verb(PA_PATH, st["a"], "approve", c.token(approver1, step_up=True), st["a_etag"]), 200)
        require(resp.json["state"] == "requested", f"state after first approval is {resp.json['state']}")
        st["a_etag"] = resp.etag
        return "first approval recorded, still requested (two approvers required)"

    rec.run("first independent approver approves; platform_admin still needs a second approver", first_approval)

    def duplicate_approver() -> str:
        _expect(
            verb(PA_PATH, st["a"], "approve", c.token(approver1, step_up=True), st["a_etag"]),
            409,
            "grant_transition_denied",
            "duplicate_approver",
        )
        return "409 duplicate_approver"

    rec.run("the same approver cannot approve twice", duplicate_approver)

    def second_approval() -> str:
        resp = _expect(verb(PA_PATH, st["a"], "approve", c.token(approver2, step_up=True), st["a_etag"]), 200)
        require(resp.json["state"] == "approved", f"state is {resp.json['state']}")
        st["a_etag"] = resp.etag
        return "approved"

    rec.run("the second independent approver completes the approval", second_approval)

    # ---- activation denials and success
    def activation_denials() -> str:
        grant, etag = st["a"], st["a_etag"]
        _expect(
            verb(PA_PATH, grant, "activate", c.token(requester, step_up=False), etag),
            403,
            "strong_auth_required",
            "acr_not_accepted",
        )
        _expect(verb(PA_PATH, grant, "activate", c.token(approver1, step_up=True), etag), 403)
        forged = tamper_payload(c.token(requester, step_up=False), acr=LOA2)
        rec.add_secret(forged)
        _expect(verb(PA_PATH, grant, "activate", forged, etag), 401)
        return "password-only 403 acr_not_accepted, non-requester 403, forged acr claim 401"

    rec.run(
        "activation is refused for a password-only token, a non-requester and a forged acr claim", activation_denials
    )

    def strong_auth_audited() -> str:
        events = es_events_for_grant(st["a"]["grant_id"], ["privileged_access_strong_auth_failed"])
        require(
            any(
                e.get("event_action") == "privileged_access_strong_auth_failed"
                and e.get("reason_code") == "acr_not_accepted"
                for e in events
            ),
            "no strong-auth failure event",
        )
        return "strong-auth failure audited by reason code"

    rec.run("a strong-auth failure is audited by reason code only", strong_auth_audited)

    def activate() -> str:
        resp = _expect(verb(PA_PATH, st["a"], "activate", c.token(requester, step_up=True), st["a_etag"]), 200)
        require(resp.json["state"] == "active", f"state is {resp.json['state']}")
        st["a_etag"] = resp.etag
        return "active after step-up"

    rec.run("the requester activates with an OTP step-up token", activate)

    # ---- elevated use and scope
    def elevated_use() -> str:
        resp = probe(c.token(requester, step_up=False))
        require(
            resp.status in (400, 422),
            f"elevated request returned {resp.status} (expected validation error after authorization)",
        )
        return f"authorization passed ({resp.status} validation response)"

    rec.run("an elevated request succeeds authorization while the grant is active", elevated_use)

    def scope_limits() -> str:
        token = c.token(requester, step_up=False)
        _expect(probe(token, environment="staging"), 403)
        _expect(probe(token, tenant="tenant-b"), 403)
        _expect(probe(c.token("tenant-a-admin", step_up=False)), 403)
        return "other environment 403, other tenant 403, another principal in the same scope 403"

    rec.run("the grant does not authorise another environment, tenant or principal", scope_limits)

    def cannot_approve_elevated() -> str:
        # The requester's elevation never confers approval authority: a second grant cannot be approved by an elevated principal alone.
        second = create(PA_PATH, c.token(requester, step_up=False), role_request(["security_auditor"]))
        _expect(second, 201)
        st["x"] = second.json
        _expect(
            verb(PA_PATH, second.json, "approve", c.token(requester, step_up=True), second.etag),
            409,
            "grant_transition_denied",
            "self_approval",
        )
        _expect(verb(PA_PATH, second.json, "reject", c.token(approver1, step_up=True), second.etag), 200)
        return "approval authority is not delegable; extra request rejected"

    rec.run(
        "elevation never confers approval authority and an unneeded request can be rejected", cannot_approve_elevated
    )

    # ---- revoke
    def revoke() -> str:
        resp = _expect(verb(PA_PATH, st["a"], "revoke", c.token(approver1, step_up=False), st["a_etag"]), 200)
        require(resp.json["state"] == "revoked", f"state is {resp.json['state']}")
        _expect(probe(c.token(requester, step_up=False)), 403)
        return "revoked; the very next elevated request is denied"

    rec.run("revocation takes effect on the next request", revoke)

    def terminal_after_reject() -> str:
        grant = st["x"]
        current = _expect(c.call(c.token(requester, step_up=False), "GET", f"{PA_PATH}/{grant['grant_id']}"), 200)
        require(current.json["state"] == "rejected", f"state is {current.json['state']}")
        _expect(
            verb(PA_PATH, grant, "activate", c.token(requester, step_up=True), current.etag),
            409,
            "grant_transition_denied",
        )
        return "rejected request cannot be activated"

    rec.run("a rejected request is terminal", terminal_after_reject)

    def audit_trail() -> str:
        wanted = [
            "privileged_access_requested",
            "privileged_access_approved",
            "privileged_access_approved",
            "privileged_access_activated",
            "privileged_access_used",
            "privileged_access_revoked",
        ]
        events = es_events_for_grant(st["a"]["grant_id"], wanted)
        actions = [e.get("event_action", "") for e in events]
        require(_ordered_subsequence(actions, wanted), f"actions out of order or missing: {actions}")
        for event in events:
            require(
                event.get("tenant_id") == "tenant-a" and event.get("environment") == "production", "event lacks scope"
            )
            require(event.get("request_id"), "event lacks request id")
        used = [e for e in events if e.get("event_action") == "privileged_access_used"]
        require(used and used[0].get("permission_used") == "tenants:provision", "usage event lacks permission_used")
        text = json.dumps(events)
        require(not find_secrets_in_text(text, rec.secrets), "audit events contain secrets or tokens")
        require(marker not in text, "justification text reached the audit events")
        return f"{len(events)} ordered events with tenant, environment and request id; no secrets or justification text"

    rec.run("the audit trail shows every ordered transition and the grant use, without secrets", audit_trail)

    # ---- break-glass with mandatory review
    def break_glass_lifecycle() -> str:
        body = {
            "permissions": ["iam:write"],
            "justification": justification,
            "change_reference": change_ref,
            "duration_minutes": 30,
        }
        created = _expect(create(BG_PATH, c.token(requester, step_up=False), body), 201)
        grant = created.json
        etag = approver_etag(BG_PATH, grant)
        etag = _expect(verb(BG_PATH, grant, "approve", c.token(approver1, step_up=True), etag), 200).etag
        activated = _expect(verb(BG_PATH, grant, "activate", c.token(requester, step_up=True), etag), 200)
        require(activated.json["state"] == "active", "break-glass not active")
        revoked = _expect(verb(BG_PATH, grant, "revoke", c.token(approver2, step_up=True), activated.etag), 200)
        require(
            revoked.json["state"] == "review_required", f"state after break-glass revoke is {revoked.json['state']}"
        )
        etag = revoked.etag
        _expect(
            verb(BG_PATH, grant, "review", c.token(requester, step_up=True), etag),
            409,
            "grant_transition_denied",
            "self_approval",
        )
        reviewed = _expect(verb(BG_PATH, grant, "review", c.token(approver2, step_up=True), etag), 200)
        _expect(
            verb(BG_PATH, grant, "close", c.token(requester, step_up=True), reviewed.etag),
            409,
            "grant_transition_denied",
            "self_approval",
        )
        closed = _expect(verb(BG_PATH, grant, "close", c.token(approver1, step_up=True), reviewed.etag), 200)
        require(closed.json["state"] == "closed", f"state is {closed.json['state']}")
        _expect(
            verb(BG_PATH, grant, "revoke", c.token(approver2, step_up=True), closed.etag),
            409,
            "grant_transition_denied",
        )
        st["bg"] = grant
        return (
            "request, approve, activate, revoke -> review_required, independent review and close, closed is immutable"
        )

    rec.run(
        "break-glass runs request, approval, activation, revocation, review and close with separation of duties",
        break_glass_lifecycle,
    )

    def break_glass_events() -> str:
        wanted = [
            "privileged_access_requested",
            "privileged_access_approved",
            "privileged_access_activated",
            "privileged_access_revoked",
            "privileged_access_reviewed",
            "privileged_access_closed",
        ]
        events = es_events_for_grant(st["bg"]["grant_id"], wanted)
        require(
            _ordered_subsequence([e.get("event_action", "") for e in events], wanted),
            "break-glass audit trail incomplete or out of order",
        )
        require(
            all(e.get("tenant_id") == "tenant-a" and e.get("request_id") for e in events),
            "event lacks tenant or request id",
        )
        return "ordered break-glass transitions audited"

    rec.run("break-glass transitions are audited in order with tenant and request ids", break_glass_events)

    # ---- fail closed when the audit write is unavailable
    def audit_fail_closed() -> str:
        created = _expect(create(PA_PATH, c.token(requester, step_up=False), role_request(["security_auditor"])), 201)
        grant = created.json
        etag = approver_etag(PA_PATH, grant)
        approved = _expect(verb(PA_PATH, grant, "approve", c.token(approver1, step_up=True), etag), 200)
        require(approved.json["state"] == "approved", "single-approver grant not approved")
        token = c.token(requester, step_up=True)
        block = f"https://{env['es_ip']}:9200/{SECURITY_STREAM}/_settings"
        headers = {**es_auth, "Content-Type": "application/json"}
        status, _, text = http_request(
            "PUT", block, headers=headers, body=b'{"index.blocks.write": true}', context=ca_context
        )
        require(status == 200, f"could not block audit writes ({status})")
        try:
            failed = verb(PA_PATH, grant, "activate", token, approved.etag)
            _expect(failed, 503, "audit_unavailable")
        finally:
            status, _, text = http_request(
                "PUT", block, headers=headers, body=b'{"index.blocks.write": null}', context=ca_context
            )
            require(status == 200, f"audit write block was not removed ({status})")
        require(_find_key(failed.json, "compensated") is True, "activation was not compensated")
        after = _expect(c.call(c.token(requester, step_up=False), "GET", f"{PA_PATH}/{grant['grant_id']}"), 200)
        require(after.json["state"] == "revoked", f"grant state after failed audit is {after.json['state']}")
        _expect(probe(c.token(requester, step_up=False)), 403)
        return "503 audit_unavailable, activation compensated to revoked, no usable authority remained"

    rec.run(
        "activation fails closed (503) and leaves no active grant when the audit write is unavailable",
        audit_fail_closed,
    )

    # ---- wall-clock expiry (one-minute grant, the policy minimum)
    def expiry() -> str:
        tokens = {
            requester: c.token(requester, step_up=True),
            approver1: c.token(approver1, step_up=True),
            approver2: c.token(approver2, step_up=True),
        }
        created = _expect(create(PA_PATH, tokens[requester], role_request(["platform_admin"], minutes=1)), 201)
        grant = created.json
        etag = approver_etag(PA_PATH, grant)
        etag = _expect(verb(PA_PATH, grant, "approve", tokens[approver1], etag), 200).etag
        etag = _expect(verb(PA_PATH, grant, "approve", tokens[approver2], etag), 200).etag
        active = _expect(verb(PA_PATH, grant, "activate", tokens[requester], etag), 200)
        require(active.json["state"] == "active", "short grant not active")
        used = probe(tokens[requester])
        require(used.status in (400, 422), f"elevation inside the window returned {used.status}")
        expires = datetime.fromisoformat(active.json["expires_at"].replace("Z", "+00:00"))
        wait = (expires - datetime.now(timezone.utc)).total_seconds() + 2
        time.sleep(max(wait, 0))
        _expect(probe(tokens[requester]), 403)
        read = _expect(c.call(tokens[requester], "GET", f"{PA_PATH}/{grant['grant_id']}"), 200)
        require(
            read.json["state"] in ("expired", "review_required") and read.json.get("ended_reason") == "expired",
            f"state is {read.json['state']}",
        )
        return "denied immediately after the wall-clock expiry; state settles to expired"

    rec.run("an expired grant is denied at the wall-clock boundary", expiry)

    def no_secrets_in_responses() -> str:
        text = json.dumps(st.get("a", {})) + json.dumps(st.get("bg", {}))
        require(not find_secrets_in_text(text, rec.secrets), "grant documents contain secrets or tokens")
        return "grant documents contain no secret values or token-shaped strings"

    rec.run("grant documents contain no secrets or bearer credentials", no_secrets_in_responses)


# --- CLI ---------------------------------------------------------------------------------------------------------
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "phase",
        choices=[
            "oidc",
            "token-claims",
            "hosted-tls",
            "tenant",
            "network-policy",
            "audit-redaction",
            "audit-coverage",
            "support-bundle",
            "telemetry-leak",
            "iam-governance",
            "route-authz",
            "privileged-access",
        ],
    )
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
    elif args.phase == "token-claims":
        phase_token_claims(env, args.api_url, rec)
    elif args.phase == "iam-governance":
        phase_iam_governance(env, args.api_url, rec)
    elif args.phase == "route-authz":
        phase_route_authz(env, args.api_url, rec)
    elif args.phase == "audit-coverage":
        phase_audit_coverage(env, args.api_url, rec)
    elif args.phase == "support-bundle":
        phase_support_bundle(env, args.api_url, rec, repo_root=args.repo_root)
    elif args.phase == "telemetry-leak":
        phase_telemetry_leak(env, args.api_url, rec, kube_context=args.kube_context, namespace=args.namespace)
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
    elif args.phase == "privileged-access":
        phase_privileged_access(env, args.api_url, rec)
    else:
        phase_audit(env, args.api_url, rec, kube_context=args.kube_context, namespace=args.namespace)
    rec.write(args.checks)
    for state, name, detail in rec.lines:
        print(f"{state}: {name}" + (f" ({detail})" if state == "fail" else ""), file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

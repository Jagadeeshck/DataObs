"""Control-level pins: F1 documentation, production policy startup, OIDC acr/amr claims, audit field set."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

from services.security.audit_repository import SECURITY_ACTIONS, AuditEvent
from src.config.settings import ConfigurationError, load_settings
from src.security.authentication import principal_from_claims
from src.security.errors import SecurityError

ROOT = Path(__file__).parents[2]
INERT = "role bindings are inert"
FORBIDDEN_IN_REQUEST_PATH = ("AuthorizationResolver", "authorization_resolver", "find_effective_bindings")


def _flat(text: str) -> str:
    return re.sub(r"\s+", " ", text).lower()


def _request_path_source() -> str:
    app = (ROOT / "src/api/app.py").read_text()
    start = app.index("    async def require_auth(")
    end = app.index("    app.include_router(monitor_router", start)
    elevation = app[app.index("def _elevate_from_grant(") : app.index("def _paginate(")]
    authz = "".join((ROOT / f"src/security/{name}.py").read_text() for name in ("authentication", "authorization"))
    return app[start:end] + elevation + authz


def test_f1_authorization_resolver_is_not_reachable_from_require_auth_and_docs_say_so():
    source = _request_path_source()
    reachable = [name for name in FORBIDDEN_IN_REQUEST_PATH if name in source]
    controls = {
        c["id"]: _flat(c["description"])
        for c in yaml.safe_load((ROOT / "docs/security/security-controls.yaml").read_text())["controls"]
    }
    documents = [
        _flat((ROOT / "docs/release/known-limitations.md").read_text()),
        _flat((ROOT / "docs/security/break-glass-access.md").read_text()),
        controls["SEC-PRIV-001"],
        controls["SEC-PRIV-002"],
    ]
    if reachable:
        pytest.fail(
            f"{reachable} is reachable from require_auth: update known-limitations.md, break-glass-access.md and the "
            "SEC-PRIV-001/002 control text (remove the 'role bindings are inert' statement), then update this pin."
        )
    for document in documents:
        assert INERT in document, "F1 statement missing: authorization uses IdP claims only and role bindings are inert"


def _production_env(monkeypatch, tmp_path):
    for key, value in {
        "DATAOBS_ENV": "production",
        "DATAOBS_CONFIG": str(tmp_path / "none.yaml"),
        "DATAOBS_AUTH_PROVIDER": "oidc",
        "DATAOBS_OIDC_ISSUER": "https://idp.example.test/realms/dataobs",
        "DATAOBS_OIDC_AUDIENCE": "dataobs-api",
        "DATAOBS_OIDC_GROUP_ROLE_MAPPINGS": '{"g": ["viewer"]}',
        "DATAOBS_AUTHORIZATION_SOURCE": "bindings",
        "DATAOBS_STORE_BACKEND": "elasticsearch",
        "ELASTICSEARCH_URL": "https://es.example.test:9200",
        "ELASTICSEARCH_API_KEY": "unit-test-placeholder",
    }.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv("DATAOBS_PRIVILEGED_ACCEPTED_ACR", raising=False)
    monkeypatch.delenv("DATAOBS_PRIVILEGED_MAX_AUTH_AGE_SECONDS", raising=False)


def test_production_startup_fails_when_accepted_acr_is_empty(monkeypatch, tmp_path):
    _production_env(monkeypatch, tmp_path)
    assert load_settings().privileged_access.accepted_acr == frozenset({"urn:dataobs:loa:2", "aal2"})
    monkeypatch.setenv("DATAOBS_PRIVILEGED_ACCEPTED_ACR", "[]")
    with pytest.raises(ConfigurationError, match="ACCEPTED_ACR"):
        load_settings()


@pytest.mark.parametrize("age", ["0", "601", "86400"])
def test_production_startup_bounds_strong_auth_age_to_ten_minutes(monkeypatch, tmp_path, age):
    _production_env(monkeypatch, tmp_path)
    monkeypatch.setenv("DATAOBS_PRIVILEGED_MAX_AUTH_AGE_SECONDS", age)
    with pytest.raises(ConfigurationError, match="authentication age"):
        load_settings()
    monkeypatch.setenv("DATAOBS_PRIVILEGED_MAX_AUTH_AGE_SECONDS", "300")
    assert load_settings().privileged_access.max_auth_age_seconds == 300


CLAIMS = {
    "sub": "u1",
    "iss": "https://idp.example.test",
    "acr": "urn:dataobs:loa:2",
    "amr": ["pwd", "otp"],
    "auth_time": 1_900_000_000,
}


def _settings():
    return load_settings().auth


def test_principal_carries_acr_amr_and_auth_time_from_validated_claims():
    principal = principal_from_claims(CLAIMS, _settings())
    assert principal.acr == "urn:dataobs:loa:2"
    assert principal.amr == frozenset({"pwd", "otp"})
    assert principal.authentication_time is not None and principal.authentication_time.year == 2030


def test_absent_acr_amr_are_no_evidence_not_default_allow():
    principal = principal_from_claims({"sub": "u1", "iss": "x"}, _settings())
    assert (principal.acr, principal.amr, principal.authentication_time) == (None, frozenset(), None)


@pytest.mark.parametrize("claims", [{"acr": 2}, {"acr": ["aal2"]}, {"amr": "otp"}, {"amr": [1]}, {"amr": [""]}])
def test_malformed_acr_amr_are_rejected_when_present(claims):
    with pytest.raises(SecurityError) as caught:
        principal_from_claims({"sub": "u1", "iss": "x", **claims}, _settings())
    assert caught.value.reason_code == "mandatory_claim_malformed"
    assert "otp" not in str(caught.value) and "aal2" not in str(caught.value)


def test_audit_event_carries_grant_fields_bounded_and_actions_are_allowlisted():
    for action in (
        "requested",
        "approved",
        "rejected",
        "activated",
        "revoked",
        "expired",
        "reviewed",
        "closed",
        "used",
        "denied",
        "strong_auth_failed",
    ):
        assert f"privileged_access_{action}" in SECURITY_ACTIONS
    event = AuditEvent(
        event_action="privileged_access_used",
        event_outcome="success",
        reason_code="grant_elevation",
        request_id="r",
        tenant_id="t",
        environment="e",
        grant_id="g" * 1000,
        grant_kind="break_glass",
        from_state="active",
        to_state="active",
        approver_subject="a",
        acr="urn:dataobs:loa:2",
        auth_age_seconds=5,
        permission_used="iam:write",
    ).document()
    assert len(event["grant_id"]) == 256 and event["auth_age_seconds"] == 5
    assert {"grant_kind", "from_state", "to_state", "approver_subject", "acr", "permission_used"} <= set(event)

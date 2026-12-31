import pytest

from src.config.settings import AuthSettings, OIDCSettings
from src.security.authentication import Authenticator, principal_from_claims
from src.security.errors import SecurityError
from src.security.permissions import Permission
from src.security.roles import ROLE_PERMISSIONS, permissions_for_roles
from src.security.tenant_context import resolve_tenant_context

SETTINGS = AuthSettings(
    provider="oidc",
    oidc=OIDCSettings(
        issuer="https://identity.example.test/realms/dataobs",
        audience="dataobs-api",
        group_role_mappings={"dataobs-viewers": ("viewer",), "collectors": ("collector",)},
        platform_admin_groups=frozenset({"dataobs-platform-admins"}),
    ),
)


def claims(groups=None, access=None):
    return {
        "sub": "subject-1",
        "iss": SETTINGS.oidc.issuer,
        "groups": groups or ["dataobs-viewers"],
        "dataobs_access": access or [{"tenant_id": "tenant-a", "environments": ["production"]}],
    }


def test_role_registry_is_fail_closed_and_collector_is_ingestion_only():
    assert set(ROLE_PERMISSIONS) == {
        "platform_admin",
        "tenant_admin",
        "operator",
        "investigator",
        "monitor_editor",
        "workflow_approver",
        "viewer",
        "collector",
        "security_auditor",
        "privileged_access_approver",
        "credential_approver",
    }
    assert permissions_for_roles(frozenset({"unknown"})) == frozenset()
    collector = permissions_for_roles(frozenset({"collector"}))
    assert Permission.COLLECTION_INGEST in collector
    assert Permission.ASSETS_READ not in collector and Permission.IAM_WRITE not in collector
    assert Permission.WORKFLOWS_APPROVE not in ROLE_PERMISSIONS["operator"]
    assert Permission.IAM_WRITE not in ROLE_PERMISSIONS["monitor_editor"]


def test_claim_roles_are_not_trusted_and_group_mapping_is_explicit():
    principal = principal_from_claims({**claims(), "dataobs_roles": ["platform_admin"]}, SETTINGS)
    assert principal.roles == frozenset({"viewer"})
    assert Permission.PLATFORM_ADMIN not in principal.permissions


def test_tenant_and_environment_selectors_only_narrow_authorised_access():
    principal = principal_from_claims(claims(), SETTINGS)
    active, context = resolve_tenant_context(principal, None, None, "request-1", None)
    assert (context.tenant_id, context.environment) == ("tenant-a", "production")
    assert active.active_tenant == "tenant-a"
    with pytest.raises(SecurityError, match="Tenant access is denied") as denied:
        resolve_tenant_context(principal, "tenant-b", "production", "request-2", None)
    assert denied.value.status_code == 403
    with pytest.raises(SecurityError, match="Environment access is denied"):
        resolve_tenant_context(principal, "tenant-a", "staging", "request-3", None)


def test_local_demo_principal_is_bounded_to_configured_context():
    settings = AuthSettings(
        provider="local",
        allow_unauthenticated_dev=True,
        development_tenant_id="acme-retail",
        development_environment="production",
    )
    principal = Authenticator(settings).authenticate(None)
    active, context = resolve_tenant_context(principal, None, None, "demo-request", None)
    assert (context.tenant_id, context.environment) == ("acme-retail", "production")
    assert active.active_tenant == "acme-retail"
    with pytest.raises(SecurityError, match="Tenant access is denied"):
        resolve_tenant_context(principal, "northstar", "staging", "demo-request", None)


def test_multi_tenant_and_multi_environment_require_explicit_selection():
    principal = principal_from_claims(
        claims(
            access=[
                {"tenant_id": "tenant-a", "environments": ["production", "staging"]},
                {"tenant_id": "tenant-b", "environments": ["production"]},
            ]
        ),
        SETTINGS,
    )
    with pytest.raises(SecurityError) as missing_tenant:
        resolve_tenant_context(principal, None, None, "request-1", None)
    assert missing_tenant.value.reason_code == "tenant_selection_required"
    with pytest.raises(SecurityError) as missing_environment:
        resolve_tenant_context(principal, "tenant-a", None, "request-1", None)
    assert missing_environment.value.reason_code == "environment_selection_required"


@pytest.mark.parametrize("value", ["bad tenant", "../tenant", "", "a" * 129])
def test_malformed_tenant_claim_or_selector_fails_closed(value):
    principal = principal_from_claims(claims(), SETTINGS)
    if value:
        with pytest.raises(SecurityError):
            resolve_tenant_context(principal, value, None, "request", None)


def test_authentication_failure_logs_reason_code_but_never_the_token(caplog):
    import logging
    from dataclasses import replace

    from fastapi.testclient import TestClient

    from src.api.app import create_app
    from src.config.settings import AuthSettings, OIDCSettings, load_settings

    oidc = OIDCSettings(issuer="https://issuer.invalid", audience="dataobs-api", jwks_url="https://issuer.invalid/jwks")
    settings = replace(load_settings(), auth=AuthSettings(provider="oidc", oidc=oidc), store_backend="memory")
    secret_token = "not-a-jwt-SECRET-MARKER-123"
    with TestClient(create_app(settings=settings)) as client, caplog.at_level(logging.WARNING, logger="src.api.app"):
        response = client.get("/rules", headers={"Authorization": f"Bearer {secret_token}"})
    assert response.status_code == 401
    assert "token_malformed" in caplog.text
    assert "SECRET-MARKER" not in caplog.text


def test_missing_claim_denial_logs_the_claim_name_but_no_token_or_claim_value(caplog, monkeypatch):
    import json
    import logging
    import time
    from dataclasses import replace

    import jwt
    from cryptography.hazmat.primitives.asymmetric import rsa
    from fastapi.testclient import TestClient

    from src.api.app import create_app
    from src.config.settings import load_settings
    from src.security.jwks import JWKSClient

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = {"kid": "k1", **json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()))}
    monkeypatch.setattr(JWKSClient, "get", lambda self, kid: jwk)
    issuer = "https://issuer.invalid"
    oidc = OIDCSettings(issuer=issuer, audience="dataobs-api", jwks_url=issuer + "/jwks")
    settings = replace(load_settings(), auth=AuthSettings(provider="oidc", oidc=oidc), store_backend="memory")
    now = int(time.time())
    # No `sub`; other claims carry marker values that must never reach the log.
    payload = {"iss": issuer, "aud": "dataobs-api", "iat": now, "exp": now + 300, "scope": "VALUE-MARKER-SCOPE"}
    payload["groups"] = ["VALUE-MARKER-GROUP"]
    token = jwt.encode(payload, key, algorithm="RS256", headers={"kid": "k1"})
    with TestClient(create_app(settings=settings)) as client, caplog.at_level(logging.WARNING, logger="src.api.app"):
        response = client.get("/rules", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 401
    assert "mandatory_claim_missing" in response.text
    assert "code=mandatory_claim_missing" in caplog.text and "claim=sub" in caplog.text
    for forbidden in (token, token.split(".")[1], "VALUE-MARKER", "Bearer"):
        assert forbidden not in caplog.text


BAD_IDS = ["te?nt", "a:b", "a/b", "a b", " a", "a*", "*a", "a,b", "", "../x", "a\n"]


@pytest.mark.parametrize("bad", BAD_IDS)
def test_claim_derived_tenant_id_is_rejected_on_the_implicit_path(bad):
    for access in ([bad], [{"tenant_id": bad, "environments": ["production"]}]):
        with pytest.raises(SecurityError) as error:
            principal_from_claims(claims(access=access), SETTINGS)
        assert error.value.reason_code == "mandatory_claim_malformed"


@pytest.mark.parametrize("bad", [b for b in BAD_IDS if b])
def test_claim_derived_environment_id_is_rejected_on_the_implicit_path(bad):
    with pytest.raises(SecurityError) as error:
        principal_from_claims(claims(access=[{"tenant_id": "tenant-a", "environments": [bad]}]), SETTINGS)
    assert error.value.reason_code == "mandatory_claim_malformed"


@pytest.mark.parametrize("bad", BAD_IDS)
def test_resolver_rejects_unvalidated_single_claim_ids(bad):
    from src.security.models import Principal, TenantAccess

    base = principal_from_claims(claims(), SETTINGS)
    for access in (
        frozenset({TenantAccess(bad, frozenset({"production"}))}),
        frozenset({TenantAccess("tenant-a", frozenset({bad}))}),
    ):
        principal = Principal(**{**base.__dict__, "tenant_access": access})
        with pytest.raises(SecurityError):
            resolve_tenant_context(principal, None, None, "r", None)


def test_valid_ids_and_platform_wildcard_tenant_still_work():
    principal = principal_from_claims(
        claims(access=[{"tenant_id": "Tenant_1.a-b", "environments": ["prod-1"]}]),
        SETTINGS,
    )
    _, context = resolve_tenant_context(principal, None, None, "r", None)
    assert (context.tenant_id, context.environment) == ("Tenant_1.a-b", "prod-1")
    principal_from_claims(claims(access=["*"]), SETTINGS)

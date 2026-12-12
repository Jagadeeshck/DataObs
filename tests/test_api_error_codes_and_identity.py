import json
from pathlib import Path
from unittest.mock import Mock

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

import src.platform_operations.supportability as sup
from src.api.app import create_app
from src.security.errors import SecurityError
from src.security.models import Principal, TenantAccess
from src.security.permissions import Permission

REPO = Path(__file__).resolve().parents[1]


def _principal() -> Principal:
    return Principal(
        subject="t",
        issuer="https://identity.example.test",
        principal_type="service",
        permissions=frozenset({Permission.ASSETS_READ}),
        tenant_access=frozenset({TenantAccess("t1", frozenset({"test"}))}),
    )


def _client() -> TestClient:
    app = create_app()
    app.state.authenticator = Mock()
    app.state.authenticator.authenticate.return_value = _principal()
    return TestClient(app)


def test_cross_tenant_returns_specific_code_without_repr():
    r = _client().get("/api/v1/assets", headers={"X-DataObs-Tenant": "other"})
    assert r.status_code == 403
    body = r.json()["error"]
    assert body["code"] == "tenant_access_denied"
    assert "{'" not in body["message"] and '{"' not in body["message"]


@pytest.mark.parametrize("reason", ["token_missing", "token_expired"])
def test_auth_failure_returns_specific_401_code(reason):
    app = create_app()
    app.state.authenticator = Mock()
    app.state.authenticator.authenticate.side_effect = SecurityError(reason, "Authentication failed")
    r = TestClient(app).get("/api/v1/assets", headers={"X-DataObs-Tenant": "t1"})
    assert r.status_code == 401
    assert r.json()["error"]["code"] == reason
    assert r.headers["www-authenticate"].startswith("Bearer")


def test_string_detail_still_uses_code_map_and_unknown_dict_has_no_repr():
    app = create_app()

    @app.get("/_t/str")
    async def _s():
        raise HTTPException(status_code=409, detail="conflict here")

    @app.get("/_t/obj")
    async def _o():
        raise HTTPException(status_code=400, detail={"secret": "abc", "n": 1})

    c = TestClient(app)
    s = c.get("/_t/str")
    assert s.status_code == 409
    assert s.json()["error"] == {"code": "version_conflict", "message": "conflict here", "details": {}}
    o = c.get("/_t/obj")
    assert o.status_code == 400
    assert o.json()["error"]["message"] == "Request failed"
    assert "abc" not in o.text


def test_identities_unknown_when_sources_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(sup, "ROOT", tmp_path)
    monkeypatch.setattr(sup, "IDENTITY_FILE", tmp_path / "config" / "release-identity.json")
    ident = sup.identities()
    assert ident["dataobs_version"] == "unknown"
    assert ident["release_sha"] == "unknown"
    assert ident["identity_state"] == "unknown"
    assert ident["identity_reason"] == "release_identity_source_unavailable"
    assert sup.configuration_view({})["identity_state"] == "unknown"


def test_identities_from_baked_metadata_without_repo_files(tmp_path, monkeypatch):
    """Simulates the packaged image layout: metadata file present, helm/docs absent."""
    (tmp_path / "config").mkdir()
    sha = "a" * 40
    (tmp_path / "config" / "release-identity.json").write_text(
        json.dumps({"dataobs_version": "9.9.9", "release_sha": sha})
    )
    monkeypatch.setattr(sup, "ROOT", tmp_path)
    monkeypatch.setattr(sup, "IDENTITY_FILE", tmp_path / "config" / "release-identity.json")
    ident = sup.identities()
    assert (ident["dataobs_version"], ident["release_sha"], ident["identity_state"]) == ("9.9.9", sha, "known")


def test_dockerfile_bakes_identity_and_does_not_need_repo_paths():
    text = (REPO / "Dockerfile.api").read_text()
    assert "release-identity.json" in text and "DATAOBS_RELEASE_SHA" in text
    # Every workflow that builds the api image must bake the release SHA. The released images are built and
    # signed by the supported-platform workflow; release.yml promotes those exact digests and never rebuilds.
    for wf in ("ci.yml", "team-0-first-supported-platform-release-v1.yml"):
        assert "DATAOBS_RELEASE_SHA" in (REPO / ".github/workflows" / wf).read_text()
    release = (REPO / ".github/workflows/release.yml").read_text()
    assert "docker/build-push-action" not in release and "docker build" not in release


def _platform_client() -> TestClient:
    app = create_app()
    app.state.authenticator = Mock()
    app.state.authenticator.authenticate.return_value = Principal(
        subject="t",
        issuer="https://identity.example.test",
        principal_type="service",
        permissions=frozenset({Permission.PLATFORM_OPERATIONS_READ, Permission.PLATFORM_ADMIN}),
        tenant_access=frozenset({TenantAccess("t1", frozenset({"test"}))}),
    )
    return TestClient(app)


def _get_configuration(client: TestClient):
    return client.get(
        "/api/v1/platform/configuration",
        headers={
            "X-DataObs-Tenant": "t1",
            "X-DataObs-Environment": "test",
            "Authorization": "Bearer " + "mock-" + "value",
        },
    )


def test_configuration_endpoint_200_with_only_baked_metadata(tmp_path, monkeypatch):
    """Image layout: only config/release-identity.json exists; helm/ and docs/ are absent."""
    (tmp_path / "config").mkdir()
    sha = "b" * 40
    (tmp_path / "config" / "release-identity.json").write_text(
        json.dumps({"dataobs_version": "9.9.9", "release_sha": sha})
    )
    monkeypatch.setattr(sup, "ROOT", tmp_path)
    monkeypatch.setattr(sup, "IDENTITY_FILE", tmp_path / "config" / "release-identity.json")
    r = _get_configuration(_platform_client())
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["dataobs_version"] == "9.9.9"
    assert body["release_sha"] == sha
    assert body["identity_state"] == "known"


def test_configuration_endpoint_200_unknown_when_no_identity_source(tmp_path, monkeypatch):
    monkeypatch.setattr(sup, "ROOT", tmp_path)
    monkeypatch.setattr(sup, "IDENTITY_FILE", tmp_path / "config" / "release-identity.json")
    r = _get_configuration(_platform_client())
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["identity_state"] == "unknown"
    assert body["identity_reason"] == "release_identity_source_unavailable"
    assert body["release_sha"] == "unknown"

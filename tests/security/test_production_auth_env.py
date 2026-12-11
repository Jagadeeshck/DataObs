"""Defect 14 regression: a production install must never serve anonymous requests as platform_admin."""

from __future__ import annotations

import dataclasses
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from src.api.app import create_app
from src.config.settings import ConfigurationError, load_settings
from src.security.authentication import Authenticator
from src.security.errors import SecurityError

ROOT = Path(__file__).resolve().parents[2]
CHART = ROOT / "helm" / "dataobs"
ENV_KEYS = (
    "DATAOBS_ENV",
    "DATAOBS_ENVIRONMENT",
    "DATAOBS_AUTH_PROVIDER",
    "DATAOBS_ALLOW_UNAUTHENTICATED_DEV",
    "API_TOKEN",
)


def _render_production_chart(tmp_path: Path, *extra: str) -> list[dict]:
    if shutil.which("helm") is None:
        pytest.fail("helm is required to render the production chart; a missing renderer is not a pass")
    digests = tmp_path / "digests.yaml"
    subprocess.run(
        [sys.executable, str(ROOT / "scripts/deployment/write_structural_digest_values.py"), "--output", str(digests)],
        check=True,
        cwd=ROOT,
    )
    rendered = subprocess.run(
        [
            "helm",
            "template",
            "dataobs",
            str(CHART),
            "--kube-version",
            "1.30.0",
            "-f",
            str(CHART / "values-production.yaml"),
            "-f",
            str(digests),
            *extra,
        ],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    return [doc for doc in yaml.safe_load_all(rendered) if doc]


def _pod_env(docs: list[dict], component: str) -> dict[str, dict]:
    for doc in docs:
        if doc.get("kind") not in {"Deployment", "Job"}:
            continue
        labels = doc["spec"]["template"]["metadata"].get("labels", {})
        if labels.get("app.kubernetes.io/component") == component:
            return {item["name"]: item for item in doc["spec"]["template"]["spec"]["containers"][0]["env"]}
    raise AssertionError(f"component {component} not rendered")


@pytest.fixture
def clean_env(monkeypatch):
    for key in ENV_KEYS:
        monkeypatch.delenv(key, raising=False)
    return monkeypatch


def _apply_chart_env(monkeypatch, env: dict[str, dict]) -> None:
    for name, item in env.items():
        if "value" in item:
            monkeypatch.setenv(name, str(item["value"]))
    # Values the chart injects from Kubernetes Secrets or operator-supplied mappings.
    monkeypatch.setenv("ELASTICSEARCH_USER", "dataobs")
    monkeypatch.setenv("ELASTICSEARCH_PASSWORD", "not-a-default-password")
    monkeypatch.setenv("DATAOBS_OIDC_PLATFORM_ADMIN_GROUPS", "platform-admins")
    monkeypatch.setenv("DATAOBS_OIDC_ISSUER", env["DATAOBS_OIDC_ISSUER"]["value"])
    monkeypatch.setenv("DATAOBS_TENANT_ID", "acme")


def test_rendered_production_chart_sets_runtime_env_and_oidc_provider(tmp_path):
    docs = _render_production_chart(tmp_path)
    api = _pod_env(docs, "api")
    assert api["DATAOBS_ENV"]["value"] == "production"
    assert api["DATAOBS_AUTH_PROVIDER"]["value"] == "oidc"
    assert api["DATAOBS_ALLOW_UNAUTHENTICATED_DEV"]["value"] == "false"
    for component in ("quality-worker", "pathway-worker", "kafka-observer"):
        assert _pod_env(docs, component)["DATAOBS_ENV"]["value"] == "production"
    migration = _pod_env(docs, "migration")
    assert migration["DATAOBS_ENV"]["value"] == "production"
    assert migration["DATAOBS_ENVIRONMENT"]["value"] == "production"


def test_opt_in_workers_get_production_env_when_enabled(tmp_path):
    # scanner-worker and monitor-runtime are opt-in (disabled by default, outside the v1.0.0 supported set); when an
    # operator enables them they must still run in production mode.
    docs = _render_production_chart(
        tmp_path, "--set", "scannerWorker.enabled=true", "--set", "monitorRuntime.enabled=true"
    )
    for component in ("scanner-worker", "monitor-runtime"):
        assert _pod_env(docs, component)["DATAOBS_ENV"]["value"] == "production"


def test_settings_from_rendered_chart_env_are_production_oidc(tmp_path, clean_env):
    env = _pod_env(_render_production_chart(tmp_path), "api")
    _apply_chart_env(clean_env, env)
    settings = load_settings()
    assert settings.runtime.env == "production"
    assert settings.auth.provider == "oidc"
    assert settings.auth.allow_unauthenticated_dev is False


def test_anonymous_auth_me_is_401_in_production_config(tmp_path, clean_env):
    env = _pod_env(_render_production_chart(tmp_path), "api")
    _apply_chart_env(clean_env, env)
    settings = load_settings()
    clean_env.setenv("DATAOBS_STORE_BACKEND", "memory")  # avoid a live Elasticsearch; auth config stays production
    app = create_app(settings=dataclasses.replace(settings, store_backend="memory"))
    response = TestClient(app).get("/api/v1/auth/me")
    assert response.status_code == 401
    assert "platform_admin" not in response.text


def _production_env(monkeypatch, **overrides: str) -> None:
    base = {
        "DATAOBS_ENV": "production",
        "DATAOBS_AUTH_PROVIDER": "oidc",
        "DATAOBS_ALLOW_UNAUTHENTICATED_DEV": "false",
        "DATAOBS_STORE_BACKEND": "elasticsearch",
        "ELASTICSEARCH_URL": "https://elastic.example:9200",
        "ELASTICSEARCH_PASSWORD": "not-a-default-password",
        "DATAOBS_OIDC_ISSUER": "https://identity.example",
        "DATAOBS_OIDC_AUDIENCE": "dataobs-api",
        "DATAOBS_OIDC_PLATFORM_ADMIN_GROUPS": "platform-admins",
        "DATAOBS_AUTHORIZATION_SOURCE": "bindings",
    }
    base.update(overrides)
    for key, value in base.items():
        monkeypatch.setenv(key, value)


def test_valid_production_env_loads(clean_env):
    _production_env(clean_env)
    assert load_settings().runtime.env == "production"


def test_production_fails_with_local_provider(clean_env):
    _production_env(clean_env, DATAOBS_AUTH_PROVIDER="local")
    with pytest.raises(ConfigurationError, match="oidc|API_TOKEN"):
        load_settings()


def test_production_fails_with_local_provider_and_token(clean_env):
    _production_env(clean_env, DATAOBS_AUTH_PROVIDER="local", API_TOKEN="x")
    with pytest.raises(ConfigurationError, match="oidc"):
        load_settings()


def test_production_fails_with_unauthenticated_dev(clean_env):
    _production_env(clean_env, DATAOBS_ALLOW_UNAUTHENTICATED_DEV="true")
    with pytest.raises(ConfigurationError, match="unauthenticated"):
        load_settings()


def test_production_fails_with_mismatched_env_vars(clean_env):
    _production_env(clean_env, DATAOBS_ENVIRONMENT="development")
    with pytest.raises(ConfigurationError, match="disagree"):
        load_settings()


def test_environment_alias_alone_selects_production_validation(clean_env):
    _production_env(clean_env, DATAOBS_AUTH_PROVIDER="local")
    clean_env.delenv("DATAOBS_ENV")
    clean_env.setenv("DATAOBS_ENVIRONMENT", "production")
    with pytest.raises(ConfigurationError):
        load_settings()


def test_tenant_environment_names_in_alias_are_not_runtime_modes(clean_env):
    clean_env.setenv("DATAOBS_ENV", "development")
    clean_env.setenv("DATAOBS_ENVIRONMENT", "staging")
    assert load_settings().runtime.env == "development"


@pytest.mark.parametrize("alias", ["prod", "staging", "Production-1"])
def test_unrecognised_environment_alias_without_primary_fails_closed(clean_env, alias):
    clean_env.setenv("DATAOBS_ENVIRONMENT", alias)
    with pytest.raises(ConfigurationError, match="DATAOBS_ENVIRONMENT must be one of"):
        load_settings()


def test_invalid_primary_env_fails_closed(clean_env):
    clean_env.setenv("DATAOBS_ENV", "prod")
    with pytest.raises(ConfigurationError, match="DATAOBS_ENV must be one of"):
        load_settings()


def test_repo_config_default_denies_unauthenticated_dev(clean_env):
    clean_env.setenv("DATAOBS_ENV", "development")
    settings = load_settings()
    assert settings.auth.allow_unauthenticated_dev is False


def test_development_principal_unreachable_in_production_regardless_of_config(clean_env):
    clean_env.setenv("DATAOBS_ENV", "development")
    auth = dataclasses.replace(
        load_settings().auth, provider="local", allow_unauthenticated_dev=True, api_token="t", runtime_env="production"
    )
    authenticator = Authenticator(auth)
    for token in (None, "t"):
        with pytest.raises(SecurityError):
            authenticator.authenticate(token)
    dev = dataclasses.replace(auth, runtime_env="development")
    assert Authenticator(dev).authenticate(None).subject == "local-development"


def test_migration_job_metadata_carries_component_label_for_selectors(tmp_path):
    docs = _render_production_chart(tmp_path)
    jobs = [doc for doc in docs if doc.get("kind") == "Job" and "migration" in doc["metadata"]["name"]]
    assert len(jobs) == 1
    assert jobs[0]["metadata"]["labels"]["app.kubernetes.io/component"] == "migration"
    # Pod template label (selector target) is unchanged.
    assert jobs[0]["spec"]["template"]["metadata"]["labels"] == {"app.kubernetes.io/component": "migration"}

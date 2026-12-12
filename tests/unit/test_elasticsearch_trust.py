"""Every Elasticsearch client uses exactly one TLS trust mode and rejects ambiguous configuration."""

from __future__ import annotations

import dataclasses

import pytest

from src.api import app as api_app
from src.config.elasticsearch_trust import (
    ElasticsearchTrustConfigurationError,
    elasticsearch_trust_kwargs,
    elasticsearch_trust_kwargs_from_env,
)
from src.config.settings import AppSettings, load_settings

FINGERPRINT = "ab" * 32


def _settings(**overrides: object) -> AppSettings:
    base = load_settings()
    es = dataclasses.replace(base.elasticsearch, url="https://es.example.invalid:9200", **overrides)
    return dataclasses.replace(base, elasticsearch=es)


def test_ca_only_uses_the_ca_bundle() -> None:
    assert elasticsearch_trust_kwargs("/etc/dataobs/tls/ca.crt", None) == {"ca_certs": "/etc/dataobs/tls/ca.crt"}


def test_fingerprint_only_uses_pinning() -> None:
    assert elasticsearch_trust_kwargs(None, FINGERPRINT) == {"ssl_assert_fingerprint": FINGERPRINT}


def test_no_trust_material_defers_to_system_trust() -> None:
    assert elasticsearch_trust_kwargs(None, None) == {}
    assert elasticsearch_trust_kwargs("", "  ") == {}


def test_both_modes_fail_with_a_clear_configuration_error() -> None:
    with pytest.raises(ElasticsearchTrustConfigurationError, match="exactly one") as caught:
        elasticsearch_trust_kwargs("/etc/dataobs/tls/ca.crt", FINGERPRINT)
    assert isinstance(caught.value, ValueError)
    assert "ELASTICSEARCH_CA_CERTS" in str(caught.value) and "ELASTICSEARCH_SSL_ASSERT_FINGERPRINT" in str(caught.value)


def test_env_resolution_rejects_both(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ELASTICSEARCH_CA_CERTS", "/ca.crt")
    monkeypatch.setenv("ELASTICSEARCH_SSL_ASSERT_FINGERPRINT", FINGERPRINT)
    with pytest.raises(ElasticsearchTrustConfigurationError):
        elasticsearch_trust_kwargs_from_env()
    monkeypatch.delenv("ELASTICSEARCH_SSL_ASSERT_FINGERPRINT")
    assert elasticsearch_trust_kwargs_from_env() == {"ca_certs": "/ca.crt"}


@pytest.fixture
def captured(monkeypatch: pytest.MonkeyPatch) -> dict:
    seen: dict = {}

    def fake(hosts: list[str], **kwargs: object) -> object:
        seen.update(kwargs)
        return object()

    monkeypatch.setattr(api_app, "Elasticsearch", fake)
    return seen


def test_api_client_passes_ca_only_and_keeps_verification_on(captured: dict) -> None:
    api_app.make_es_client(_settings(ca_certs="/etc/dataobs/tls/ca.crt"))
    assert captured["ca_certs"] == "/etc/dataobs/tls/ca.crt"
    assert "ssl_assert_fingerprint" not in captured and captured["verify_certs"] is True


def test_api_client_passes_fingerprint_only_and_keeps_verification_on(captured: dict) -> None:
    api_app.make_es_client(_settings(ssl_assert_fingerprint=FINGERPRINT))
    assert captured["ssl_assert_fingerprint"] == FINGERPRINT
    assert "ca_certs" not in captured and captured["verify_certs"] is True


def test_api_client_with_both_fails_before_constructing_a_client(captured: dict) -> None:
    with pytest.raises(ElasticsearchTrustConfigurationError):
        api_app.make_es_client(_settings(ca_certs="/etc/dataobs/tls/ca.crt", ssl_assert_fingerprint=FINGERPRINT))
    assert captured == {}

"""The chart's OpenTelemetry collector must render a loadable config, and the telemetry-leak phase must see a planted canary."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

from scripts.platform_certification import live_checks, render

ROOT = Path(__file__).resolve().parents[2]
DIGEST = "sha256:" + "a" * 63 + "b"


def _overlay(tmp_path: Path) -> Path:
    chain = {"components": [{"component": c, "image": f"registry.test/x/{c}@{DIGEST}"} for c in render.CHART_KEYS]}
    doc = render.render_overlay(chain, elasticsearch_ip="172.18.0.5", keycloak_ip="172.18.0.6")
    path = tmp_path / "overlay.yaml"
    path.write_text(yaml.safe_dump(doc))
    return path


def _render(overlay: Path) -> list[dict]:
    if shutil.which("helm") is None:
        pytest.skip("helm is not installed")
    out = subprocess.run(
        [
            "helm",
            "template",
            "t",
            str(ROOT / "helm/dataobs"),
            "--kube-version",
            "1.30.0",
            "-f",
            str(ROOT / "helm/dataobs/values-production.yaml"),
            "-f",
            str(overlay),
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return [d for d in yaml.safe_load_all(out) if d]


def test_certification_overlay_enables_a_pinned_collector(tmp_path: Path) -> None:
    docs = _render(_overlay(tmp_path))
    config = next(d for d in docs if d["kind"] == "ConfigMap" and d["metadata"]["name"].endswith("otel-config"))
    parsed = yaml.safe_load(config["data"]["collector.yaml"])
    assert parsed["exporters"]["elasticsearch"]["tls"]["ca_file"] == "/etc/dataobs/tls/ca.crt"
    text = config["data"]["collector.yaml"]
    assert "${env:ELASTICSEARCH_USER}" in text and "ELASTIC_USER" not in text
    deployment = next(d for d in docs if d["kind"] == "Deployment" and d["metadata"]["name"].endswith("otel-collector"))
    image = deployment["spec"]["template"]["spec"]["containers"][0]["image"]
    assert image == f"docker.io/otel/opentelemetry-collector-contrib@{render.OTEL_DIGEST}"
    assert "latest" not in image
    policy = next(d for d in docs if d["kind"] == "NetworkPolicy")
    assert any(
        {"port": 4317, "protocol": "TCP"} in rule.get("ports", []) for rule in policy["spec"]["egress"]
    ), "API pods must be allowed to reach the collector"
    api = next(d for d in docs if d["kind"] == "Deployment" and d["metadata"]["name"].endswith("-api"))
    env = {e["name"]: e.get("value") for e in api["spec"]["template"]["spec"]["containers"][0]["env"]}
    assert env["OTEL_SDK_DISABLED"] == "false" and env["OTEL_EXPORTER_OTLP_ENDPOINT"].endswith("otel-collector:4317")


def test_collector_is_not_enabled_by_the_production_values_alone() -> None:
    values = yaml.safe_load((ROOT / "helm/dataobs/values-production.yaml").read_text())
    assert values["telemetry"]["enabled"] is False
    assert values["otelCollector"]["image"]["tag"] != "latest"


def test_telemetry_scan_detects_a_planted_canary_and_clean_text_passes() -> None:
    canary = "CANARYTELEM0123456789abcdef"
    docs = [{"_source": {"dataobs.request.id": canary}}, {"_source": {"http.route": "/api/v1/auth/me"}}]

    def es(method: str, path: str, body: object = None) -> dict:
        return {"hits": {"hits": docs}}

    text, hits = live_checks.collect_telemetry(es, canary)
    assert hits >= 1
    assert "planted canary" in live_checks.scan_leaks(text, ["unrelated-secret-value"], [canary])
    assert not live_checks.scan_leaks(text.replace(canary, ""), ["unrelated-secret-value"])
    token = live_checks.make_fake_jwt()
    assert live_checks.scan_leaks(json.dumps({"attr": token}), [])


def test_clean_scan_ignores_only_the_planted_canary() -> None:
    """Live telemetry-leak regression: the canary is a registered (scrubbed) secret, so a plain scan flagged it."""
    canary, secret = "CANARYTELEM0123456789abcdef", "run-password-value-0123"
    exported = json.dumps({"dataobs.request.id": canary, "http.route": "/api/v1/auth/me"})
    assert live_checks.clean_telemetry_findings(exported, [secret, canary], canary) == []
    leaked = json.dumps({"dataobs.request.id": canary, "attr": secret})
    assert live_checks.clean_telemetry_findings(leaked, [secret, canary], canary) == ["known secret value"]

#!/usr/bin/env python3
"""Render the platform values overlay and the Keycloak realm from committed templates."""

from __future__ import annotations

import argparse
import ipaddress
import json
import re
import sys
from pathlib import Path
from typing import Any

import yaml  # type: ignore[import-untyped]

DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
SECRET_PLACEHOLDER_RE = re.compile(r"@@([A-Z0-9_]+)@@")
# supply-chain component name -> chart values key
CHART_KEYS = {
    "api": "api",
    "console": "console",
    "quality-worker": "qualityWorker",
    "scanner-worker": "scannerWorker",
    "monitor-runtime": "monitorRuntime",
    "pathway-worker": "pathwayWorker",
    "kafka-observer": "kafkaObserver",
}
GROUP_ROLE_MAPPINGS = {
    "dataobs-tenant-admins": ["tenant_admin"],
    "dataobs-operators": ["operator"],
    "dataobs-viewers": ["viewer"],
}
PLATFORM_ADMIN_GROUPS = ["dataobs-platform-admins"]
# otel/opentelemetry-collector-contrib:0.139.0 (upstream index digest). The collector is disabled in this profile; the chart
# guardrail still requires a real digest for every image block.
OTEL_DIGEST = "sha256:faf125d656fa47cea568b2f3b4494efd2525083bc75c1e96038bc23f05cd68fd"
SMALL_RESOURCES = {"requests": {"cpu": "50m", "memory": "128Mi"}, "limits": {"cpu": "500m", "memory": "512Mi"}}


def _split_reference(image: str) -> tuple[str, str, str]:
    """Return (registry, repository, digest) from ``registry/repo@sha256:...``."""
    name, _, digest = image.partition("@")
    if not DIGEST_RE.match(digest):
        raise ValueError(f"image reference is not digest-pinned: {image!r}")
    registry, _, repository = name.partition("/")
    if not registry or not repository or ":" in repository:
        raise ValueError(f"unexpected image reference: {image!r}")
    return registry, repository, digest


def render_overlay(
    supply_chain: dict[str, Any],
    *,
    elasticsearch_ip: str,
    keycloak_ip: str,
    pull_secret: str = "dataobs-registry",
    tag: str = "1.0.0",
) -> dict[str, Any]:
    """Build a small single-node values overlay. Every image is referenced by digest; nothing disables TLS."""
    for address in (elasticsearch_ip, keycloak_ip):
        ipaddress.ip_address(address)
    by_name = {c["component"]: c for c in supply_chain.get("components", [])}
    missing = sorted(set(CHART_KEYS) - set(by_name))
    if missing:
        raise ValueError(f"supply chain is missing components: {', '.join(missing)}")
    registries = {_split_reference(by_name[name]["image"])[0] for name in CHART_KEYS}
    if len(registries) != 1:
        raise ValueError("components must share one registry")
    values: dict[str, Any] = {
        "global": {
            "imageRegistry": registries.pop(),
            "imagePullSecrets": [{"name": pull_secret}],
            "environment": "production",
        },
        "external": {
            "elasticsearch": {"url": f"https://{elasticsearch_ip}:9200", "verifyCertificates": True},
            "trust": {"enabled": True},
            "oidc": {"issuer": f"https://{keycloak_ip}:8443/realms/dataobs"},
        },
        "networkPolicy": {"additionalEgressCIDRs": [f"{elasticsearch_ip}/32", f"{keycloak_ip}/32"]},
        "migrationJob": {"image": _image_values(by_name["api"], tag), "resources": SMALL_RESOURCES},
        # The collector image lives in a different registry than the staged images and telemetry is disabled.
        "otelCollector": {"enabled": False, "image": {"digest": OTEL_DIGEST}},
    }
    for name, key in CHART_KEYS.items():
        section: dict[str, Any] = {
            "replicaCount": 1,
            "image": _image_values(by_name[name], tag),
            "resources": SMALL_RESOURCES,
        }
        if name in ("api", "console"):
            section["pdb"] = {"enabled": False}
            section["ingress"] = {"enabled": False}
            section["topologySpreadConstraints"] = []
        values[key] = section
    values["api"]["env"] = [
        {"name": "DATAOBS_OIDC_ISSUER", "value": values["external"]["oidc"]["issuer"]},
        {"name": "DATAOBS_OIDC_AUDIENCE", "value": "dataobs-api"},
        {"name": "DATAOBS_OIDC_CLIENT_ID", "value": "dataobs-console"},
        {"name": "DATAOBS_OIDC_GROUP_ROLE_MAPPINGS", "value": json.dumps(GROUP_ROLE_MAPPINGS, sort_keys=True)},
        {"name": "DATAOBS_OIDC_PLATFORM_ADMIN_GROUPS", "value": json.dumps(PLATFORM_ADMIN_GROUPS)},
    ]
    return values


def _image_values(record: dict[str, Any], tag: str) -> dict[str, Any]:
    _, repository, digest = _split_reference(record["image"])
    if record.get("digest") not in (None, digest):
        raise ValueError(f"digest mismatch for {record.get('component')}")
    return {"repository": repository, "digest": digest, "tag": tag}


def render_template(template: str, values: dict[str, str]) -> str:
    """Replace ``@@NAME@@`` tokens. Unknown or unused tokens are errors so no placeholder ships."""
    used: set[str] = set()

    def sub(match: re.Match[str]) -> str:
        key = match.group(1)
        if key not in values:
            raise ValueError(f"unresolved placeholder @@{key}@@")
        used.add(key)
        return values[key]

    rendered = SECRET_PLACEHOLDER_RE.sub(sub, template)
    unused = set(values) - used
    if unused:
        raise ValueError(f"unused values: {', '.join(sorted(unused))}")
    return rendered


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    overlay = sub.add_parser("overlay")
    overlay.add_argument("--supply-chain", required=True, type=Path)
    overlay.add_argument("--elasticsearch-ip", required=True)
    overlay.add_argument("--keycloak-ip", required=True)
    overlay.add_argument("--output", required=True, type=Path)
    realm = sub.add_parser("realm")
    realm.add_argument("--template", required=True, type=Path)
    realm.add_argument("--set", action="append", default=[], metavar="NAME=VALUE")
    realm.add_argument("--output", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == "overlay":
            doc = render_overlay(
                json.loads(args.supply_chain.read_text()),
                elasticsearch_ip=args.elasticsearch_ip,
                keycloak_ip=args.keycloak_ip,
            )
            args.output.write_text(yaml.safe_dump(doc, sort_keys=True))
        else:
            pairs = dict(item.split("=", 1) for item in args.set)
            rendered = render_template(args.template.read_text(), pairs)
            json.loads(rendered)
            args.output.write_text(rendered)
            args.output.chmod(0o600)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

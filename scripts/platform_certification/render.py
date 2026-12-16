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
    "pathway-worker": "pathwayWorker",
    "kafka-observer": "kafkaObserver",
}
GROUP_ROLE_MAPPINGS = {
    "dataobs-tenant-admins": ["tenant_admin"],
    "dataobs-operators": ["operator"],
    "dataobs-viewers": ["viewer"],
    "dataobs-privileged-approvers": ["privileged_access_approver"],
    # Second tenant-a principal for the approval-bound remediation flow (workflows:approve), separate from step-up users.
    "dataobs-workflow-approvers": ["workflow_approver"],
}
PLATFORM_ADMIN_GROUPS = ["dataobs-platform-admins"]
# otel/opentelemetry-collector-contrib:0.139.0 (upstream index digest). The collector is enabled in this certification
# profile only (the chart default and production values keep their own settings); the chart guardrail requires a digest.
OTEL_TAG = "0.139.0"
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
    tag: str = "1.0.1",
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
        # The collector image lives in a different registry than the staged images, so it carries its own registry.
        "otelCollector": {
            "enabled": True,
            "replicaCount": 1,
            "resources": SMALL_RESOURCES,
            "image": {"registry": "docker.io", "tag": OTEL_TAG, "digest": OTEL_DIGEST},
        },
        # Every request is traced so the telemetry leak scan sees real API spans.
        "telemetry": {"enabled": True, "mode": "bundled", "traceSampleRatio": 1.0},
    }
    for name, key in CHART_KEYS.items():
        section: dict[str, Any] = {
            "replicaCount": 1,
            "image": _image_values(by_name[name], tag),
            "resources": SMALL_RESOURCES,
        }
        if name == "console":
            section["oidcConnect"] = {"enabled": True}
        if name in ("api", "console"):
            section["pdb"] = {"enabled": False}
            section["ingress"] = {"enabled": False}
            section["topologySpreadConstraints"] = []
        values[key] = section
    # The chart maps these to the DATAOBS_OIDC_* names settings.py reads; no api.env workaround.
    values["api"]["oidc"] = {
        "exportSettings": True,
        "groupRoleMappings": GROUP_ROLE_MAPPINGS,
        "platformAdminGroups": PLATFORM_ADMIN_GROUPS,
    }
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


ALT_REALM = "dataobs-alt"
ALT_USER = "alt-realm-user"


def derive_alt_realm(realm: dict[str, Any], password: str) -> dict[str, Any]:
    """Second realm for the wrong-issuer check: same client scopes, flows and shared signing key as the main realm, one
    user and only the console client, so a token from it differs from a main-realm token only by its issuer."""
    alt = json.loads(json.dumps(realm))
    alt["realm"] = ALT_REALM
    alt["clients"] = [c for c in alt["clients"] if c["clientId"] == "dataobs-console"]
    source = next(u for u in alt["users"] if u["username"] == "tenant-a-admin")
    alt["users"] = [
        {
            **{k: source[k] for k in ("enabled", "emailVerified", "groups", "attributes")},
            "username": ALT_USER,
            "email": "alt-realm-user@dataobs.invalid",
            "firstName": "Alt",
            "lastName": "Realm",
            "credentials": [{"type": "password", "value": password, "temporary": False}],
        }
    ]
    return alt


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    overlay = sub.add_parser("overlay")
    overlay.add_argument("--supply-chain", required=True, type=Path)
    overlay.add_argument("--elasticsearch-ip", required=True)
    overlay.add_argument("--keycloak-ip", required=True)
    overlay.add_argument("--output", required=True, type=Path)
    overlay.add_argument("--tag", default="1.0.1")
    realm = sub.add_parser("realm")
    realm.add_argument("--template", required=True, type=Path)
    realm.add_argument("--set", action="append", default=[], metavar="NAME=VALUE")
    realm.add_argument("--output", required=True, type=Path)
    alt = sub.add_parser("alt-realm")
    alt.add_argument("--template", required=True, type=Path)
    alt.add_argument("--set", action="append", default=[], metavar="NAME=VALUE")
    alt.add_argument("--alt-password", required=True)
    alt.add_argument("--output", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == "alt-realm":
            pairs = dict(item.split("=", 1) for item in args.set)
            realm_doc = json.loads(render_template(args.template.read_text(), pairs))
            args.output.write_text(json.dumps(derive_alt_realm(realm_doc, args.alt_password)))
            args.output.chmod(0o600)
        elif args.command == "overlay":
            doc = render_overlay(
                json.loads(args.supply_chain.read_text()),
                elasticsearch_ip=args.elasticsearch_ip,
                keycloak_ip=args.keycloak_ip,
                tag=args.tag,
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

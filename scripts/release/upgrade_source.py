#!/usr/bin/env python3
"""Pinned, released upgrade source (the supported predecessor candidate) and its strict loader.

The pinned file is copied from the GitHub release asset ``dataobs-release-manifest.json``. The file records the asset's
sha256 so a mutated release asset is detected by ``check-release-asset``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # run as a file from any cwd

ROOT = Path(__file__).resolve().parents[2]
DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
COMMIT_RE = re.compile(r"^[0-9a-f]{40}$")
VERSION_RE = re.compile(r"^\d+\.\d+\.\d+$")
REPO_PREFIX = "ghcr.io/jagadeeshck/"
COMPONENTS = ("api", "console", "kafka-observer", "pathway-worker", "quality-worker")
CHART_REPOSITORY = "ghcr.io/jagadeeshck/charts/dataobs"
TOP_KEYS = {
    "schema_version",
    "version",
    "release_tag",
    "source_commit",
    "release_manifest_asset_sha256",
    "images",
    "chart",
}


class SourceError(ValueError):
    pass


def load(path: Path) -> dict[str, Any]:
    try:
        source = json.loads(Path(path).read_text())
    except (OSError, json.JSONDecodeError) as exc:
        raise SourceError(f"cannot read upgrade source: {exc}") from exc
    return validate(source)


def validate(source: Any) -> dict[str, Any]:
    if not isinstance(source, dict) or set(source) != TOP_KEYS:
        raise SourceError("upgrade source must have exactly the documented keys")
    if source["schema_version"] != "1.0":
        raise SourceError("unsupported schema_version")
    version = source["version"]
    if not isinstance(version, str) or not VERSION_RE.match(version):
        raise SourceError("version must be X.Y.Z")
    if source["release_tag"] != f"v{version}":
        raise SourceError("release_tag does not match version")
    if not isinstance(source["source_commit"], str) or not COMMIT_RE.match(source["source_commit"]):
        raise SourceError("source_commit must be a 40-hex SHA")
    if not isinstance(source["release_manifest_asset_sha256"], str) or not SHA256_RE.match(
        source["release_manifest_asset_sha256"]
    ):
        raise SourceError("release_manifest_asset_sha256 must be 64-hex")
    images = source["images"]
    if not isinstance(images, list) or sorted(str(i.get("component")) for i in images if isinstance(i, dict)) != sorted(
        COMPONENTS
    ):
        raise SourceError("images must contain exactly the five supported components")
    for item in images:
        if set(item) != {"component", "image", "digest", "tag"}:
            raise SourceError(f"image {item.get('component')}: unexpected keys")
        if item["image"] != f"{REPO_PREFIX}dataobs-{item['component']}":
            raise SourceError(f"image {item['component']}: repository must be {REPO_PREFIX}dataobs-{item['component']}")
        if not isinstance(item["digest"], str) or not DIGEST_RE.match(item["digest"]):
            raise SourceError(f"image {item['component']}: digest must be sha256:<64-hex>")
        if item["tag"] != version:
            raise SourceError(f"image {item['component']}: tag must equal the version")
    chart = source["chart"]
    if not isinstance(chart, dict) or set(chart) != {
        "repository",
        "digest",
        "version",
        "package_version",
        "package_app_version",
    }:
        raise SourceError("chart must have repository, digest, version, package_version and package_app_version")
    # The released chart is the staged package promoted by digest, so its Chart.yaml carries the metadata it was
    # packaged with. v1.0.0 and v1.0.1 carry candidate metadata (v1.0.0: 1.0.0-rc.1-run<platform run>); v1.0.2 and
    # later carry the final X.Y.Z. Pin it exactly; it is bound by the digest.
    if not str(chart["package_version"]).startswith(f"{version}-") and chart["package_version"] != version:
        raise SourceError("chart package_version must be the version or a candidate of it")
    if not str(chart["package_app_version"]).startswith(version):
        raise SourceError("chart package_app_version must be the version or a candidate of it")
    if chart["repository"] != CHART_REPOSITORY:
        raise SourceError("chart repository is not the DataObs chart")
    if not isinstance(chart["digest"], str) or not DIGEST_RE.match(chart["digest"]):
        raise SourceError("chart digest must be sha256:<64-hex>")
    if chart["version"] != version:
        raise SourceError("chart version must equal the version")
    return source


def to_supply_chain(source: dict[str, Any]) -> dict[str, Any]:
    """Shape consumed by ``scripts/platform_certification/render.py overlay``."""
    validate(source)
    return {
        "components": [
            {"component": i["component"], "image": f"{i['image']}@{i['digest']}", "digest": i["digest"]}
            for i in source["images"]
        ]
    }


def check_release_asset(source: dict[str, Any], manifest_path: Path) -> list[str]:
    """Return mismatches between the pinned file and the downloaded release asset (empty means identical)."""
    raw = Path(manifest_path).read_bytes()
    errors: list[str] = []
    if hashlib.sha256(raw).hexdigest() != source["release_manifest_asset_sha256"]:
        errors.append("release asset sha256 differs from the pinned value")
    try:
        manifest = json.loads(raw)
    except json.JSONDecodeError:
        return errors + ["release asset is not JSON"]
    if manifest.get("product_version") != source["version"]:
        errors.append("release asset product_version differs")
    if manifest.get("git_commit_sha") != source["source_commit"]:
        errors.append("release asset git_commit_sha differs")
    published = {c.get("component"): c for c in manifest.get("component_images", [])}
    for item in source["images"]:
        record = published.get(item["component"])
        if not record or record.get("digest") != item["digest"] or record.get("image") != item["image"]:
            errors.append(f"release asset {item['component']} image or digest differs")
    chart = manifest.get("helm_chart", {})
    if chart.get("digest") != source["chart"]["digest"] or chart.get("image") != source["chart"]["repository"]:
        errors.append("release asset chart digest differs")
    return errors


Runner = Callable[[Sequence[str]], str]


def _shell(cmd: Sequence[str]) -> str:
    return subprocess.run(list(cmd), check=True, capture_output=True, text=True).stdout  # noqa: S603


def verify_registry(
    source: dict[str, Any],
    repository: str,
    *,
    signatures: bool,
    run: Runner = _shell,
    sleep: Callable[[float], None] = time.sleep,
    only: str | None = None,
) -> list[str]:
    """Check against the live registry that every released tag still resolves to its pinned digest and, when asked,
    that the signature verifies with the same signer identity ``promote_images.py`` enforces. Returns mismatches."""
    from scripts.release import promote_images as promo

    targets = [(i["component"], i["image"], i["digest"], source["version"]) for i in source["images"]]
    chart = source["chart"]
    targets.append(("chart", chart["repository"], chart["digest"], chart["version"]))
    if only is not None:
        targets = [t for t in targets if t[0] == only]
        if not targets:
            return [f"unknown component {only}"]
    errors: list[str] = []
    for name, image, digest, tag in targets:
        try:
            resolved = promo._resolve(run, f"{image}:{tag}", sleep)
        except promo.PromotionError as exc:
            errors.append(f"{name}: {exc}")
            continue
        if resolved != digest:
            errors.append(f"{name}: tag {tag} resolves to {resolved}, pinned {digest}")
            continue
        if signatures:
            try:
                promo._verify_signed(run, f"{image}@{digest}", digest, repository)
            except promo.PromotionError as exc:
                errors.append(f"{name}: {exc}")
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("load", "check-release-asset"):
        p = sub.add_parser(name)
        p.add_argument("--source", type=Path, default=ROOT / "docs/release/upgrade-sources/v1.0.0.json")
        if name == "check-release-asset":
            p.add_argument("--manifest", type=Path, required=True)
    reg = sub.add_parser("verify-registry")
    reg.add_argument("--source", type=Path, default=ROOT / "docs/release/upgrade-sources/v1.0.0.json")
    reg.add_argument("--repository", required=True, help="owner/name of the signing repository")
    reg.add_argument("--signatures", action="store_true")
    reg.add_argument("--only", help="one component name or 'chart'")
    args = parser.parse_args(argv)
    try:
        source = load(args.source)
        if args.command == "verify-registry":
            errors = verify_registry(source, args.repository, signatures=args.signatures, only=args.only)
            if errors:
                print("\n".join(f"ERROR: {e}" for e in errors), file=sys.stderr)
                return 1
        if args.command == "check-release-asset":
            errors = check_release_asset(source, args.manifest)
            if errors:
                print("\n".join(f"ERROR: {e}" for e in errors), file=sys.stderr)
                return 1
    except (SourceError, OSError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    print(json.dumps({"version": source["version"], "source_commit": source["source_commit"]}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

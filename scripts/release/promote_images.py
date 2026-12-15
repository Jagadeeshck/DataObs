#!/usr/bin/env python3
"""Promote the staged, tested and signed image digests named by the release authorization.

No image is built here. Every component is verified first (cosign signature by the platform workflow identity and
GitHub OIDC issuer, signed digest equals the authorized digest, the digest is present in staging). Only when all
components pass does the first registry write happen. After copying, every destination tag is re-resolved and must
equal the authorized digest.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Callable, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from scripts.release.verify_release_authorization import COMPONENTS, DIGEST, staged_chart_binding, staged_images_binding

OIDC_ISSUER = "https://token.actions.githubusercontent.com"
PLATFORM_WORKFLOW = ".github/workflows/team-0-first-supported-platform-release-v1.yml"
SEMVER = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z.-]+))?$")

Runner = Callable[[Sequence[str]], str]


class PromotionError(ValueError):
    """Raised before any registry write when a digest is not eligible for promotion."""


def signer_identity_regexp(repository: str) -> str:
    """Exact signer: the platform workflow (workflow_dispatch-only) at refs/heads/main."""
    return rf"^https://github\.com/{re.escape(repository)}/{re.escape(PLATFORM_WORKFLOW)}@refs/heads/main$"


def release_tags(ref_name: str, sha: str) -> list[str]:
    match = SEMVER.fullmatch(ref_name)
    if not match:
        raise PromotionError("tag is not a semantic version")
    major, minor, patch, prerelease = match.groups()
    tags = [f"{major}.{minor}.{patch}" + (f"-{prerelease}" if prerelease else "")]
    if not prerelease:
        tags.append(f"{major}.{minor}")
        if major != "0":
            tags.append(major)
    tags.append(f"sha-{sha}")
    return tags


def _verify_signed(run: Runner, ref: str, digest: str, repository: str) -> None:
    try:
        out = run(
            [
                "cosign",
                "verify",
                ref,
                "--certificate-identity-regexp",
                signer_identity_regexp(repository),
                "--certificate-oidc-issuer",
                OIDC_ISSUER,
                "--output",
                "json",
            ]
        )
        payloads = json.loads(out)
    except (subprocess.CalledProcessError, OSError, ValueError) as error:
        raise PromotionError(f"{ref}: signature verification failed") from error
    signed = {
        entry.get("critical", {}).get("image", {}).get("docker-manifest-digest")
        for entry in payloads
        if isinstance(entry, dict)
    }
    if signed != {digest}:
        raise PromotionError(f"{ref}: signed digest does not equal the authorized digest")


def promote(
    authorization: dict,
    *,
    repository: str,
    sha: str,
    ref_name: str,
    run: Runner,
    requested: dict[str, str] | None = None,
    registry: str = "ghcr.io",
    chart_result: dict | None = None,
) -> list[dict]:
    """Verify every authorized digest (images and the Helm chart), then copy; returns image results.
    Nothing is written if any check fails. When ``chart_result`` is a dict it receives the promoted chart record.
    """
    chart_digest = staged_chart_binding(authorization.get("staged_chart"))["digest"]
    authorized = {
        item["component"]: item["digest"] for item in staged_images_binding(authorization.get("staged_images"))
    }
    if requested is not None:
        if set(requested) != set(authorized):
            raise PromotionError("requested components differ from the authorization")
        for component, digest in requested.items():
            if not DIGEST.fullmatch(digest) or authorized[component] != digest:
                raise PromotionError(f"{component}: digest is not the authorized staged digest")
    owner = repository.split("/", 1)[0].lower()
    tags = release_tags(ref_name, sha)

    # Phase 1: read-only verification of every component.
    for component in COMPONENTS:
        staged = f"{registry}/{owner}/dataobs-staging/{component}@{authorized[component]}"
        _verify_signed(run, staged, authorized[component], repository)

    staged_chart = f"{registry}/{owner}/dataobs-staging/charts/dataobs@{chart_digest}"
    _verify_signed(run, staged_chart, chart_digest, repository)
    # Phase 2: copy (signatures and attestations travel with `cosign copy`), then additional tags by digest.
    # `--prefer-index=false` makes buildx carbon-copy a single-platform manifest; without it buildx wraps the
    # source in a new manifest list whose digest differs from the signed, authorized digest.
    results = []
    for component in COMPONENTS:
        digest = authorized[component]
        staged = f"{registry}/{owner}/dataobs-staging/{component}@{digest}"
        image = f"{registry}/{owner}/dataobs-{component}"
        run(["cosign", "copy", staged, f"{image}:{tags[0]}"])
        for tag in tags[1:]:
            run(["docker", "buildx", "imagetools", "create", "--tag", f"{image}:{tag}", "--prefer-index=false", staged])
        # Phase 3: re-verify the digest behind every tag and the copied signature.
        for tag in tags:
            got = run(
                ["docker", "buildx", "imagetools", "inspect", f"{image}:{tag}", "--format", "{{json .Manifest.Digest}}"]
            )
            if got.strip().strip('"') != digest:
                raise PromotionError(f"{image}:{tag}: digest after copy differs from the authorized digest")
        _verify_signed(run, f"{image}@{digest}", digest, repository)
        results.append({"component": component, "image": image, "digest": digest, "tags": tags})
    # The chart is copied by digest exactly like the images (no rebuild) and re-verified after the copy.
    chart = f"{registry}/{owner}/charts/dataobs"
    run(["cosign", "copy", staged_chart, f"{chart}:{tags[0]}"])
    for tag in tags[1:]:
        run(
            [
                "docker",
                "buildx",
                "imagetools",
                "create",
                "--tag",
                f"{chart}:{tag}",
                "--prefer-index=false",
                staged_chart,
            ]
        )
    for tag in tags:
        got = run(
            ["docker", "buildx", "imagetools", "inspect", f"{chart}:{tag}", "--format", "{{json .Manifest.Digest}}"]
        )
        if got.strip().strip('"') != chart_digest:
            raise PromotionError(f"{chart}:{tag}: digest after copy differs from the authorized digest")
    _verify_signed(run, f"{chart}@{chart_digest}", chart_digest, repository)
    if chart_result is not None:
        chart_result.update({"component": "chart", "image": chart, "digest": chart_digest, "tags": tags})
    return results


def _shell(cmd: Sequence[str]) -> str:
    return subprocess.run(list(cmd), check=True, capture_output=True, text=True).stdout  # noqa: S603


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("authorization", type=Path)
    parser.add_argument("--repository", required=True)
    parser.add_argument("--sha", required=True)
    parser.add_argument("--tag", required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    chart: dict = {}
    results = promote(
        json.loads(args.authorization.read_text()),
        repository=args.repository,
        sha=args.sha,
        ref_name=args.tag,
        run=_shell,
        chart_result=chart,
    )
    args.output_dir.mkdir(parents=True, exist_ok=True)
    (args.output_dir / "chart.json").write_text(json.dumps(chart, indent=2) + "\n")
    for item in results:
        target = args.output_dir / item["component"]
        target.mkdir(parents=True, exist_ok=False)
        (target / "image.json").write_text(json.dumps(item, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

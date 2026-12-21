#!/usr/bin/env python3
"""Promote the staged, tested and signed image digests named by the release authorization.

No image is built here. Every component is verified first (cosign signature by the platform workflow identity and
GitHub OIDC issuer, signed digest equals the authorized digest, the digest is present in staging). Only when all
components pass does the first registry write happen. After copying, every destination tag is re-resolved and must
equal the authorized digest.

Promotion is safe to re-run and safe on a first-ever publish:
- Before any write, every destination tag is resolved. A tag that already holds the authorized digest is kept, a tag
  that holds any other digest stops promotion (a published tag is never overwritten), a missing tag is created.
- The first write into a destination repository is a single carbon-copy manifest push (`imagetools create
  --prefer-index=false`), so the registry creates the package from one request. Signatures and attestations are copied
  afterwards with `cosign copy --only=sig,att`, which skips items that already exist.
- Registry writes are retried on transient failure and the tool's stderr is surfaced.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Callable, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from scripts.platform_certification.supply_chain import chart_package_errors
from scripts.release.verify_release_authorization import COMPONENTS, DIGEST, staged_chart_binding, staged_images_binding

OIDC_ISSUER = "https://token.actions.githubusercontent.com"
PLATFORM_WORKFLOW = ".github/workflows/team-0-first-supported-platform-release-v1.yml"
SEMVER = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z.-]+))?$")

Runner = Callable[[Sequence[str]], str]
Sleeper = Callable[[float], None]
WRITE_ATTEMPTS = 3
RETRY_DELAYS = (10.0, 30.0)
_ABSENT = ("not found", "manifest unknown", "name unknown", "404")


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


def floating_tags(ref_name: str) -> set[str]:
    """Tags that follow the newest release of their series (``X.Y`` and ``X``); every other release tag is immutable."""
    match = SEMVER.fullmatch(ref_name)
    if not match or match.group(4):
        return set()
    major, minor, _, _ = match.groups()
    return {f"{major}.{minor}"} | ({major} if major != "0" else set())


def released_versions(run: Runner) -> list[tuple[int, int, int]]:
    """Final (non-prerelease) release versions from the repository's git tags (``git ls-remote --tags origin``)."""
    versions = set()
    for line in run(["git", "ls-remote", "--tags", "origin"]).splitlines():
        ref = line.split("\t")[-1].strip().removeprefix("refs/tags/").removesuffix("^{}")
        match = SEMVER.fullmatch(ref)
        if match and ref.startswith("v") and not match.group(4):
            major, minor, patch = (int(x) for x in match.groups()[:3])
            versions.add((major, minor, patch))
    return sorted(versions)


def movable_floating_tags(ref_name: str, versions: list[tuple[int, int, int]]) -> set[str]:
    """Floating tags this release may set: only those whose series has no released version newer than this one."""
    match = SEMVER.fullmatch(ref_name)
    if not match or match.group(4):
        return set()
    this = tuple(int(x) for x in match.groups()[:3])
    if this not in versions:
        raise PromotionError(f"{ref_name} is not among the repository's release tags")
    movable = set()
    for tag in floating_tags(ref_name):
        parts = tuple(int(x) for x in tag.split("."))
        newest = max(v for v in versions if v[: len(parts)] == parts)
        if newest == this:
            movable.add(tag)
    return movable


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


def _verify_chart_metadata(run: Runner, staged_chart: str, ref_name: str) -> None:
    """Read-only: the signed staged package must already carry the final ``X.Y.Z`` version and appVersion.

    The version is the tag's ``X.Y.Z`` core (a ``-rc.N`` release tag still ships chart ``X.Y.Z``). The authorization
    already binds the tag to its candidate. Nothing is rebuilt or re-signed; a mismatch stops before any write.
    """
    match = SEMVER.fullmatch(ref_name)
    if not match:
        raise PromotionError("tag is not a semantic version")
    expected = ".".join(match.groups()[:3])
    with tempfile.TemporaryDirectory() as tmp:
        try:
            run(["helm", "pull", f"oci://{staged_chart}", "--destination", tmp])
        except (subprocess.CalledProcessError, OSError) as error:
            raise PromotionError(f"{staged_chart}: cannot pull the staged chart to check its metadata") from error
        packages = sorted(Path(tmp).glob("*.tgz"))
        if len(packages) != 1:
            raise PromotionError(f"{staged_chart}: expected exactly one chart package")
        errors = chart_package_errors(packages[0], expected)
    if errors:
        raise PromotionError(f"{staged_chart}: staged chart is not final-release metadata: {'; '.join(errors)}")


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
    sleep: Sleeper = time.sleep,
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
    _verify_chart_metadata(run, staged_chart, ref_name)
    # Phase 2: resolve every destination tag before any write; a tag holding another digest stops promotion.
    chart = f"{registry}/{owner}/charts/dataobs"
    plan = [
        (
            component,
            f"{registry}/{owner}/dataobs-staging/{component}@{authorized[component]}",
            f"{registry}/{owner}/dataobs-{component}",
            authorized[component],
        )
        for component in COMPONENTS
    ]
    plan.append(("chart", staged_chart, chart, chart_digest))
    # Immutable tags (X.Y.Z, sha-*) are never overwritten. Floating tags (X.Y, X) move forward only: they are set
    # only when this release is the newest final release of their series, so re-running an older release never
    # moves them back; otherwise they are left untouched.
    floating = floating_tags(ref_name)
    movable = movable_floating_tags(ref_name, released_versions(run)) if floating else set()
    tags = [tag for tag in tags if tag not in floating or tag in movable]
    missing: dict[str, list[str]] = {}
    moving: dict[str, list[str]] = {}
    for _, _, destination, digest in plan:
        missing[destination], moving[destination] = [], []
        for tag in tags:
            current = _resolve(run, f"{destination}:{tag}", sleep)
            if current is None:
                missing[destination].append(tag)
            elif current == digest:
                continue
            elif tag in movable:
                moving[destination].append(tag)
            else:
                raise PromotionError(
                    f"{destination}:{tag}: already published with {current}, not the authorized {digest}; "
                    "refusing to overwrite a published tag"
                )

    # Phase 3: write. The first push into a repository is one carbon-copy manifest (creates the package), then the
    # signatures/attestations for that digest, then any remaining tags. `--prefer-index=false` keeps the digest:
    # without it buildx wraps a single-platform manifest in a new manifest list with a different digest.
    results = []
    chart_record: dict = {}
    for component, staged, destination, digest in plan:
        for tag in missing[destination][:1]:
            _write(run, _tag_cmd(destination, tag, staged), sleep)
        _write(run, ["cosign", "copy", "--only=sig,att", staged, destination], sleep)
        for tag in missing[destination][1:] + moving[destination]:
            _write(run, _tag_cmd(destination, tag, staged), sleep)
        # Phase 4: re-verify the digest behind every tag and the copied signature.
        for tag in tags:
            if _resolve(run, f"{destination}:{tag}", sleep) != digest:
                raise PromotionError(f"{destination}:{tag}: digest after copy differs from the authorized digest")
        _verify_signed(run, f"{destination}@{digest}", digest, repository)
        record = {"component": component, "image": destination, "digest": digest, "tags": tags}
        if component == "chart":
            chart_record = record
        else:
            results.append(record)
    if chart_result is not None:
        chart_result.update(chart_record)
    return results


def _tag_cmd(destination: str, tag: str, staged: str) -> list[str]:
    return ["docker", "buildx", "imagetools", "create", "--tag", f"{destination}:{tag}", "--prefer-index=false", staged]


def _stderr(error: subprocess.CalledProcessError) -> str:
    return (error.stderr or "").strip() if isinstance(error.stderr, str) else ""


def _write(run: Runner, cmd: list[str], sleep: Sleeper) -> None:
    """Run a registry write, retrying transient failures; the final failure carries the tool's stderr."""
    for attempt in range(1, WRITE_ATTEMPTS + 1):
        try:
            run(cmd)
            return
        except subprocess.CalledProcessError as error:
            detail = _stderr(error)
            print(
                f"registry write failed (attempt {attempt}/{WRITE_ATTEMPTS}): {' '.join(cmd)}: {detail}",
                file=sys.stderr,
            )
            if attempt == WRITE_ATTEMPTS:
                raise PromotionError(
                    f"registry write failed after {WRITE_ATTEMPTS} attempts: {' '.join(cmd)}: {detail}"
                ) from error
            sleep(RETRY_DELAYS[min(attempt - 1, len(RETRY_DELAYS) - 1)])


def _resolve(run: Runner, ref: str, sleep: Sleeper) -> str | None:
    """Digest behind ``ref``; None when the tag or repository does not exist. Other errors are retried, then raised."""
    cmd = ["docker", "buildx", "imagetools", "inspect", ref, "--format", "{{json .Manifest.Digest}}"]
    for attempt in range(1, WRITE_ATTEMPTS + 1):
        try:
            return run(cmd).strip().strip('"')
        except subprocess.CalledProcessError as error:
            detail = _stderr(error)
            if any(marker in detail.lower() for marker in _ABSENT):
                return None
            if attempt == WRITE_ATTEMPTS:
                raise PromotionError(f"cannot resolve {ref}: {detail}") from error
            sleep(RETRY_DELAYS[min(attempt - 1, len(RETRY_DELAYS) - 1)])
    return None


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

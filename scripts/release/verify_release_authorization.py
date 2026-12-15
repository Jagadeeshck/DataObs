#!/usr/bin/env python3
"""Validate the single exact-SHA authorization consumed by publication."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from scripts.platform_certification.supply_chain import REQUIRED_COMPONENTS
from scripts.release.local_evidence import reject_local_evidence
from scripts.release.release_metadata import REPOSITORY, terminal_migration

TAG = re.compile(r"^v(\d+\.\d+\.\d+)(?:-((?:beta|rc)\.\d+))?$")
CANDIDATE = re.compile(r"^(\d+\.\d+\.\d+)-(beta|rc)\.\d+$")
AUTHORIZATION_FILE = "dataobs-release-authorization.json"
# Single source of truth: the components the platform producer stages, signs and emits in images[].
COMPONENTS = tuple(REQUIRED_COMPONENTS)
DIGEST = re.compile(r"^sha256:[0-9a-f]{64}$")


def staged_images_binding(images: object) -> list[dict[str, str]]:
    """Validate staged images[] ({component, digest}) from supported-platform.json; return them sorted.

    Fails closed unless every release component appears exactly once with a well-formed sha256 digest and nothing
    else is present. The result is recorded in the authorization and is the only digest set release.yml may promote.
    """
    if not isinstance(images, list):
        raise ValueError("staged images are missing or malformed")
    bound: dict[str, str] = {}
    for item in images:
        if not isinstance(item, dict):
            raise ValueError("staged image entry is malformed")
        component, digest = item.get("component"), item.get("digest")
        if component not in COMPONENTS:
            raise ValueError(f"staged image component {component!r} is not a release component")
        if component in bound:
            raise ValueError(f"staged image component {component!r} is duplicated")
        if not isinstance(digest, str) or not DIGEST.fullmatch(digest):
            raise ValueError(f"staged image {component!r} has an invalid digest")
        bound[component] = digest
    missing = sorted(set(COMPONENTS) - set(bound))
    if missing:
        raise ValueError(f"staged images are missing components: {', '.join(missing)}")
    return [{"component": name, "digest": bound[name]} for name in sorted(bound)]


def staged_chart_binding(chart: object) -> dict[str, str]:
    """Validate the staged Helm chart digest ({digest}) from supported-platform.json ``chart_digest``.
    Accepts the bare digest string (producer evidence) or the recorded ``{"digest": ...}`` object. Fails closed on a
    missing or malformed digest. The result is the only chart digest release.yml may promote.
    """
    digest = chart.get("digest") if isinstance(chart, dict) else chart
    if not isinstance(digest, str) or not DIGEST.fullmatch(digest):
        raise ValueError("staged chart digest is missing or malformed")
    if isinstance(chart, dict) and set(chart) != {"digest"}:
        raise ValueError("staged chart entry is malformed")
    return {"digest": digest}


def candidate_matches_tag(candidate: object, tag: str) -> bool:
    """Tag-to-candidate binding: GA vX.Y.Z needs X.Y.Z-rc.N; pre-release tags need the identical candidate."""
    match = TAG.fullmatch(tag)
    if not match or not isinstance(candidate, str) or not CANDIDATE.fullmatch(candidate):
        return False
    core, prerelease = match.groups()
    if prerelease:
        return candidate == f"{core}-{prerelease}"
    return candidate.startswith(f"{core}-rc.")


def capability_gate_binding(report: object, sha: str) -> dict:
    """Bind an authorization to a passing exact-commit capability evidence report for ``sha``.

    Raises unless the report is for the same SHA, decided ``assemble``, passed overall and every mandatory
    capability result passed. A missing/failed/foreign-SHA report can never produce a binding.
    """
    if not isinstance(report, dict):
        raise ValueError("capability evidence report is missing or malformed")
    reject_local_evidence(report, "capability evidence report")
    if report.get("target_sha") != sha:
        raise ValueError("capability evidence report is for a different target SHA")
    if report.get("release_decision") != "assemble" or report.get("status") != "pass":
        raise ValueError("capability evidence gate did not pass")
    results = report.get("results")
    if not isinstance(results, list) or not results:
        raise ValueError("capability evidence report has no results")
    for item in results:
        if not isinstance(item, dict) or (item.get("mandatory") and item.get("status") != "pass"):
            raise ValueError("a mandatory capability did not pass")
    return {"release_decision": "assemble", "target_sha": sha, "capabilities": len(results)}


def validate(document: dict, *, repository: str, sha: str, tag: str, run_id: str) -> None:
    reject_local_evidence(document, "release authorization")
    if not TAG.fullmatch(tag):
        raise ValueError("tag must be a production, beta, or RC semantic version")
    if document.get("dry_run") is not False:
        raise ValueError("authorization dry_run must be false; dry runs never authorize publishing")
    if not candidate_matches_tag(document.get("candidate_version"), tag):
        raise ValueError("authorization candidate_version does not authorize this tag")
    required = {
        "repository": repository,
        "producer_sha": sha,
        "workflow_run_id": run_id,
        "terminal_migration": terminal_migration(),
        "security_gate": "PASS",
        "beta_certification": "PASS",
        "release_authorized": True,
    }
    for key, expected in required.items():
        if document.get(key) != expected:
            raise ValueError(f"authorization {key} must equal {expected!r}")
    gate = document.get("capability_gate")
    if (
        not isinstance(gate, dict)
        or gate.get("release_decision") != "assemble"
        or gate.get("target_sha") != sha
        or not isinstance(gate.get("capabilities"), int)
        or gate["capabilities"] < 1
    ):
        raise ValueError("authorization requires a passing exact-commit capability evidence gate for this SHA")
    platform = document.get("supported_platform")
    if not isinstance(platform, str) or not platform.strip():
        raise ValueError("a certified supported platform is required")
    staged_images_binding(document.get("staged_images"))
    if not isinstance(document.get("staged_chart"), dict):
        raise ValueError("staged chart is missing or malformed")
    staged_chart_binding(document.get("staged_chart"))


def select(documents: dict[str, dict], *, repository: str, sha: str, tag: str) -> str:
    """Return the id of the single run whose authorization is valid for the tag; fail closed otherwise."""
    qualifying = []
    for run_id, document in documents.items():
        try:
            validate(document, repository=repository, sha=sha, tag=tag, run_id=run_id)
        except (ValueError, TypeError, AttributeError):
            continue
        qualifying.append(run_id)
    if len(qualifying) != 1:
        raise ValueError(f"expected exactly one qualifying non-dry-run authorization; found {len(qualifying)}")
    return qualifying[0]


def select_main() -> int:
    parser = argparse.ArgumentParser(description="Select the unique authorizing run from downloaded artifacts")
    parser.add_argument("directory", type=Path, help="directory containing <run-id>/" + AUTHORIZATION_FILE)
    parser.add_argument("--repository", default=REPOSITORY)
    parser.add_argument("--sha", required=True)
    parser.add_argument("--tag", required=True)
    args = parser.parse_args()
    documents = {}
    for path in sorted(args.directory.glob(f"*/{AUTHORIZATION_FILE}")):
        try:
            documents[path.parent.name] = json.loads(path.read_text())
        except ValueError:
            continue
    print(select(documents, repository=args.repository, sha=args.sha, tag=args.tag))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("artifact", type=Path)
    parser.add_argument("--repository", default=REPOSITORY)
    parser.add_argument("--sha", required=True)
    parser.add_argument("--tag", required=True)
    parser.add_argument("--workflow-run-id", required=True)
    args = parser.parse_args()
    validate(
        json.loads(args.artifact.read_text()),
        repository=args.repository,
        sha=args.sha,
        tag=args.tag,
        run_id=args.workflow_run_id,
    )
    return 0


if __name__ == "__main__":
    import sys

    if sys.argv[1:2] == ["select"]:
        del sys.argv[1]
        raise SystemExit(select_main())
    raise SystemExit(main())

#!/usr/bin/env python3
"""Detect local-Docker, non-evidence artifacts so release validators can refuse them.

The local CI runner in ``--local-platform`` mode runs the supported-platform workflow against a local
registry with a throwaway key pair. Everything it produces carries LOCAL_MARKERS. This module is the
single detector used by evidence validators and the release capability gate. It only rejects; it never
upgrades or certifies anything, and a missing marker is not proof of hosted origin (hosted contracts
keep their own positive checks, for example ``evidence_class == "hosted"``).
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

ENVIRONMENT_CLASS = "local_docker"
LOCAL_MARKERS: dict[str, Any] = {
    "environment_class": ENVIRONMENT_CLASS,
    "hosted_product_validation": False,
    "evidence_kind": "local",
    "non_evidence": True,
}
MARKER_FILE = "LOCAL-NON-EVIDENCE.json"
_LOCAL_CLASSES = {"local", "local_docker", "local-docker", "localhost", "local_ci"}
# An image/chart reference (not a URL) on a registry host that only exists on the developer machine can
# never be a release image source. Loopback http(s) URLs (port-forwards, OIDC issuers) are not matched.
_LOCAL_REGISTRY = re.compile(
    r"(?:oci://)?(?:localhost|127\.0\.0\.1|host\.docker\.internal)(?::\d+)?/[a-z0-9][a-z0-9._/-]*(?:[:@][\w.:-]+)?",
    re.I,
)
_MAX_DEPTH = 12


def local_evidence_reasons(document: Any, *, _depth: int = 0) -> list[str]:
    """Stable reason codes for every local/non-evidence signal found anywhere in ``document``."""
    reasons: set[str] = set()
    if _depth > _MAX_DEPTH:
        return ["LOCAL_EVIDENCE:TOO_DEEP_TO_VERIFY"]
    if isinstance(document, dict):
        for key, value in document.items():
            if key in ("environment_class", "evidence_class") and str(value).lower() in _LOCAL_CLASSES:
                reasons.add(f"LOCAL_EVIDENCE:{key.upper()}")
            elif key == "hosted_product_validation" and value is False:
                reasons.add("LOCAL_EVIDENCE:HOSTED_PRODUCT_VALIDATION_FALSE")
            elif key == "evidence_kind" and str(value).lower() == "local":
                reasons.add("LOCAL_EVIDENCE:EVIDENCE_KIND_LOCAL")
            elif key == "non_evidence" and value is True:
                reasons.add("LOCAL_EVIDENCE:NON_EVIDENCE")
            elif key in ("workflow_run_id", "run_id") and str(value).startswith("local-"):
                reasons.add("LOCAL_EVIDENCE:LOCAL_RUN_ID")
            reasons.update(local_evidence_reasons(value, _depth=_depth + 1))
    elif isinstance(document, list):
        for value in document:
            reasons.update(local_evidence_reasons(value, _depth=_depth + 1))
    elif isinstance(document, str) and _LOCAL_REGISTRY.fullmatch(document.strip()):
        reasons.add("LOCAL_EVIDENCE:LOCAL_REGISTRY_REFERENCE")
    return sorted(reasons)


def reject_local_evidence(document: Any, source: str = "evidence") -> None:
    """Raise ValueError when ``document`` is, or references, local-Docker non-evidence."""
    reasons = local_evidence_reasons(document)
    if reasons:
        raise ValueError(f"{source} is local non-evidence and cannot certify a release: {', '.join(reasons)}")


def main(argv: list[str] | None = None) -> int:
    """CLI: exit 1 when any given JSON file (or any ``*.json`` under a given directory) is local evidence."""
    paths: list[Path] = []
    for arg in (argv if argv is not None else sys.argv[1:]):
        path = Path(arg)
        paths += sorted(path.rglob("*.json")) if path.is_dir() else [path]
    bad = 0
    for path in paths:
        try:
            reasons = local_evidence_reasons(json.loads(path.read_text()))
        except (OSError, ValueError):
            continue
        if path.name == MARKER_FILE and not reasons:
            reasons = ["LOCAL_EVIDENCE:MARKER_FILE"]
        if reasons:
            bad += 1
            print(f"{path}: {', '.join(reasons)}", file=sys.stderr)
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())

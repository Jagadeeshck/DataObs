#!/usr/bin/env python3
"""Derive Team 2 product evidence test-category statuses from this run's real results.

Each workflow maps every category it reports to concrete evidence: named tests in a JUnit file,
a classname prefix, a whole JUnit file, a Playwright journey title, or the recorded exit code of a
live step (``status/<name>.exit``, written by ``record_step_result.sh``).  A category is ``pass``
only when every mapped item exists, executed, and passed without skip.  Missing evidence is
``not_run`` and a failed/errored/skipped item is ``fail``; neither is ever ``pass``.
Workflows with no mapping emit no categories (the release verifier then rejects the summary).
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
CONSOLE_SPEC = ROOT / "ui/dataobs-console/e2e/release-critical-journeys.spec.ts"

JOB = "tests.job_run.test_job_run_vertical_slice"
OPENLINEAGE = "tests.job_run.test_openlineage_backend"
RELIABILITY = "tests.job_run.test_job_reliability_product_v1"
OIDC = "tests.security.test_oidc_rbac_tenant"

# Explicit tenant/RBAC/security tests (classname, test function) shared by several workflows.
TENANT_TESTS = [
    (OIDC, "test_tenant_and_environment_selectors_only_narrow_authorised_access"),
    (OIDC, "test_multi_tenant_and_multi_environment_require_explicit_selection"),
    (OIDC, "test_malformed_tenant_claim_or_selector_fails_closed"),
]
RBAC_TESTS = [
    (OIDC, "test_role_registry_is_fail_closed_and_collector_is_ingestion_only"),
    (OIDC, "test_claim_roles_are_not_trusted_and_group_mapping_is_explicit"),
]
SECURITY_TESTS = RBAC_TESTS + [(OIDC, "test_malformed_tenant_claim_or_selector_fails_closed")]


def tests(file: str, required: list[tuple[str, str]]) -> dict[str, Any]:
    return {"type": "tests", "file": file, "required": required}


def prefix(file: str, classname_prefix: str) -> dict[str, Any]:
    return {"type": "prefix", "file": file, "prefix": classname_prefix}


def whole(file: str) -> dict[str, Any]:
    return {"type": "file", "file": file}


def step(name: str) -> dict[str, Any]:
    return {"type": "step", "name": name}


def journeys(file: str, titles: list[str]) -> dict[str, Any]:
    return {"type": "titles", "file": file, "titles": titles}


def axe_journeys(file: str, titles: list[str]) -> dict[str, Any]:
    return {"type": "axe_titles", "file": file, "titles": titles}


QUALITY_JOURNEYS = [
    "Quality inventory, authoring and monitor investigation remain usable",
    "URL tenant/environment values cannot override trusted request scope",
    "expired or unauthorised auth context fails closed before capability data loads",
]
LINEAGE_JOURNEYS = [
    "Jobs, Run 360 and lineage context are reachable from the trusted scope",
    "URL tenant/environment values cannot override trusted request scope",
    "expired or unauthorised auth context fails closed before capability data loads",
]

CATEGORY_MAP: dict[str, dict[str, list[dict[str, Any]]]] = {
    "job-run-backend.yml": {
        "openlineage": [
            tests(
                "results/backend.xml",
                [
                    (JOB, "test_openlineage_unknown_facets_and_tenant_binding"),
                    (OPENLINEAGE, "test_lifecycle_duplicate_and_conflict"),
                    (OPENLINEAGE, "test_redaction_limits_and_scoped_ids"),
                    (OPENLINEAGE, "test_platform_normalisers_are_bounded_and_do_not_retain_compiled_code"),
                ],
            )
        ],
        "ordering": [tests("results/backend.xml", [(JOB, "test_event_idempotency_and_ordering")])],
        "idempotency": [tests("results/backend.xml", [(JOB, "test_event_idempotency_and_ordering")])],
        "redaction": [tests("results/backend.xml", [(OPENLINEAGE, "test_redaction_limits_and_scoped_ids")])],
        "tenant-isolation": [
            tests(
                "results/backend.xml",
                [
                    (JOB, "test_openlineage_unknown_facets_and_tenant_binding"),
                    (JOB, "test_identity_is_tenant_scoped"),
                    (RELIABILITY, "test_association_is_tenant_job_bound_and_prefers_exact_schedule"),
                ]
                + TENANT_TESTS,
            )
        ],
        "rbac": [tests("results/backend.xml", RBAC_TESTS)],
        "security": [tests("results/backend.xml", SECURITY_TESTS)],
    },
    "data-quality-monitoring.yml": {
        "integration": [step("postgresql-live-integration")],
        "postgresql": [step("postgresql-live-integration")],
        "quality": [prefix("results/quality.xml", "tests.monitoring.")],
        "tenant-isolation": [
            tests(
                "results/quality.xml",
                [("tests.monitoring.test_ml_detector_registry", "test_tenant_isolation_in_doc_id")] + TENANT_TESTS,
            )
        ],
        "rbac": [tests("results/quality.xml", RBAC_TESTS)],
        "security": [
            tests(
                "results/quality.xml",
                SECURITY_TESTS + [("tests.monitoring.test_quality_trusted_actor", "test_actor_spoofing_fails_closed")],
            )
        ],
    },
    "data-quality-console-v1.yml": {
        "quality": [prefix("results/backend.xml", "tests.monitoring.")],
        "browser": [journeys("results/browser.xml", QUALITY_JOURNEYS)],
        "accessibility": [axe_journeys("results/browser.xml", QUALITY_JOURNEYS)],
    },
    "lineage-analysis-console.yml": {
        "lineage": [prefix("results/backend.xml", "tests.test_lineage")],
        "browser": [journeys("results/browser.xml", LINEAGE_JOURNEYS)],
        "accessibility": [axe_journeys("results/browser.xml", LINEAGE_JOURNEYS)],
    },
    "stream-observer-backend.yml": {
        "kafka": [whole("results/real-kafka.xml")],
        "integration": [whole("results/real-kafka.xml")],
        "security": [prefix("results/observer.xml", "tests.security.")],
    },
}


def load_cases(path: Path) -> tuple[str, list[dict[str, Any]]]:
    """Return (status, cases); each case has classname, name and ``outcome`` of pass/fail/skip."""
    if not path.is_file():
        return "not_run", []
    try:
        root = ET.parse(path).getroot()
    except ET.ParseError:
        return "fail", []
    cases = []
    for case in root.iter("testcase"):
        if case.find("failure") is not None or case.find("error") is not None:
            outcome = "fail"
        elif case.find("skipped") is not None:
            outcome = "skip"
        else:
            outcome = "pass"
        cases.append({"classname": case.get("classname") or "", "name": case.get("name") or "", "outcome": outcome})
    return ("pass" if cases else "fail"), cases


def _passing(cases: list[dict[str, Any]]) -> str:
    if not cases:
        return "fail"
    return "pass" if all(case["outcome"] == "pass" for case in cases) else "fail"


def step_status(run_dir: Path, name: str) -> str:
    path = run_dir / "status" / f"{name}.exit"
    if not path.is_file():
        return "not_run"
    return "pass" if path.read_text(encoding="utf-8").strip() == "0" else "fail"


def axe_titles(spec: Path = CONSOLE_SPEC) -> set[str]:
    """Journey titles whose body runs the axe scan (``seriousOrCritical``) in the Console spec."""
    if not spec.is_file():
        return set()
    blocks = re.split(r'\n\s+test\(\s*"', spec.read_text(encoding="utf-8"))[1:]
    return {block.split('"', 1)[0] for block in blocks if "seriousOrCritical(" in block}


def combine(statuses: list[str]) -> str:
    if not statuses:
        return "not_run"
    if "fail" in statuses:
        return "fail"
    if "not_run" in statuses:
        return "not_run"
    return "pass"


def _title_status(cases: list[dict[str, Any]], titles: list[str]) -> str:
    if not titles:
        return "not_run"
    statuses = []
    for title in titles:
        matching = [c for c in cases if title in c["name"] or title in c["classname"]]
        statuses.append(_passing(matching) if matching else "not_run")
    return combine(statuses)


def evaluate(run_dir: Path, spec: dict[str, Any]) -> str:
    kind = spec["type"]
    if kind == "step":
        return step_status(run_dir, spec["name"])
    status, cases = load_cases(run_dir / spec["file"])
    if status != "pass":
        return status
    if kind == "file":
        return _passing(cases)
    if kind == "prefix":
        return _passing([c for c in cases if c["classname"].startswith(spec["prefix"])])
    if kind == "tests":
        statuses = []
        for classname, function in spec["required"]:
            matching = [c for c in cases if c["classname"] == classname and c["name"].split("[", 1)[0] == function]
            statuses.append(_passing(matching) if matching else "not_run")
        return combine(statuses)
    if kind == "titles":
        return _title_status(cases, spec["titles"])
    if kind == "axe_titles":
        return _title_status(cases, [t for t in spec["titles"] if t in axe_titles()])
    raise ValueError(f"unknown evidence mapping type: {kind}")


def derive(workflow: str, run_dir: Path) -> dict[str, str]:
    """Return {category: pass|fail|not_run} for a workflow file; unmapped workflows yield {}."""
    mapping = CATEGORY_MAP.get(Path(workflow).name, {})
    return {category: combine([evaluate(run_dir, spec) for spec in specs]) for category, specs in mapping.items()}

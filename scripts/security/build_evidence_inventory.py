#!/usr/bin/env python3
"""Build the per-control evidence inventory for one exact SHA from real producer runs.

An item is emitted only for a producer artifact that belongs to exactly one successful
``workflow_dispatch`` run whose ``head_sha`` equals the target SHA. The artifact is downloaded, its member is
re-hashed and run through the validator named in ``docs/security/security-evidence-sources.yaml``.
``status`` is ``valid`` only when the validator passes. A producer that did not run, is ambiguous, expired or
reports "pending" yields no item and an entry in ``missing`` (the posture then reports INCOMPLETE). A producer
whose content fails validation yields a ``failed`` item. Nothing is read from committed files.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import sys
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET  # noqa: S405
import zipfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Protocol

import yaml

from scripts.release.select_producer_evidence import (
    MAX_ARCHIVE,
    SelectionError,
    _safe_members,
    select_artifact,
    select_run,
)
from scripts.release.verify_beta_candidate import _get_json, github_request
from scripts.security.evaluate_security_posture import PROVENANCE

ROOT = Path(__file__).resolve().parents[2]
SOURCES = ROOT / "docs/security/security-evidence-sources.yaml"
REGISTRY = ROOT / "docs/security/security-evidence-registry.yaml"
SHA = re.compile(r"^[0-9a-f]{40}$")
PRODUCER = "scripts/security/build_evidence_inventory.py"
VERIFIER = "scripts/security/verify_evidence_inventory.py"
PENDING = {"pending", "not_run", "blocked_external", "unknown"}
SHA_FIELDS = ("sha", "exact_sha", "producer_sha", "target_sha")


class Invalid(ValueError):
    """The producer ran and produced an artifact, but the content does not prove the control."""


class Pending(ValueError):
    """The producer explicitly reports that the evidence was not produced."""


@dataclass(frozen=True)
class Context:
    sha: str
    repository: str
    run_id: str


class Client(Protocol):
    def workflow_runs(self, workflow: str, sha: str) -> list[Any]: ...
    def run(self, run_id: str) -> Mapping[str, Any]: ...
    def run_artifacts(self, run_id: Any) -> list[Any]: ...
    def jobs(self, run_id: Any) -> list[Any]: ...
    def download(self, artifact: Mapping[str, Any]) -> bytes: ...


class GitHubClient:
    def __init__(self, repository: str, token: str) -> None:
        self.base = f"https://api.github.com/repos/{repository}"
        self.token = token

    def workflow_runs(self, workflow: str, sha: str) -> list[Any]:
        wf = urllib.parse.quote(workflow, safe="")
        url = f"{self.base}/actions/workflows/{wf}/runs?head_sha={sha}&per_page=100"
        return list(_get_json(url, self.token).get("workflow_runs", []))

    def run(self, run_id: str) -> Mapping[str, Any]:
        return _get_json(f"{self.base}/actions/runs/{int(run_id)}", self.token)

    def run_artifacts(self, run_id: Any) -> list[Any]:
        return list(
            _get_json(f"{self.base}/actions/runs/{int(run_id)}/artifacts?per_page=100", self.token)["artifacts"]
        )

    def jobs(self, run_id: Any) -> list[Any]:
        return list(_get_json(f"{self.base}/actions/runs/{int(run_id)}/jobs?per_page=100", self.token)["jobs"])

    def download(self, artifact: Mapping[str, Any]) -> bytes:
        with urllib.request.urlopen(  # noqa: S310
            github_request(artifact["archive_download_url"], self.token), timeout=60
        ) as response:
            payload = response.read(MAX_ARCHIVE + 1)
        if len(payload) > MAX_ARCHIVE:
            raise SelectionError("archive_too_large")
        return payload


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def item_checksum(item: Mapping[str, Any]) -> str:
    payload = {key: value for key, value in item.items() if key != "checksum"}
    return sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode())


# --------------------------------------------------------------------------- validators


def _json(data: bytes) -> dict[str, Any]:
    try:
        value = json.loads(data)
    except json.JSONDecodeError as error:
        raise Invalid("MEMBER_NOT_JSON") from error
    if not isinstance(value, dict):
        raise Invalid("MEMBER_NOT_OBJECT")
    return value


def _status(doc: Mapping[str, Any]) -> str:
    return str(doc.get("status", doc.get("state", ""))).strip().lower()


def _check_status_and_sha(doc: Mapping[str, Any], ctx: Context) -> None:
    status = _status(doc)
    if status in PENDING:
        raise Pending(f"PRODUCER_REPORTS_{status.upper()}")
    if status != "pass":
        raise Invalid("STATUS_NOT_PASS")
    for field in SHA_FIELDS:
        if field in doc and doc[field] != ctx.sha:
            raise Invalid("WRONG_SHA")


def validate_junit(members: Mapping[str, bytes], member: str, args: Mapping[str, Any], ctx: Context) -> None:
    try:
        root = ET.fromstring(members[member])  # noqa: S314
    except ET.ParseError as error:
        raise Invalid("JUNIT_NOT_XML") from error
    cases = root.findall(".//testcase")
    if not cases:
        raise Invalid("NO_TESTS_EXECUTED")
    for case in cases:
        if any(case.find(tag) is not None for tag in ("failure", "error", "skipped")):
            raise Invalid("JUNIT_HAS_FAILED_OR_SKIPPED_TESTS")
    pattern = args.get("testcase_regex")
    if pattern and not any(re.search(pattern, f"{c.get('classname', '')}.{c.get('name', '')}", re.I) for c in cases):
        raise Invalid("NO_MATCHING_TESTCASE")


def validate_state_json(members: Mapping[str, bytes], member: str, args: Mapping[str, Any], ctx: Context) -> None:
    _check_status_and_sha(_json(members[member]), ctx)


def validate_json_object(members: Mapping[str, bytes], member: str, args: Mapping[str, Any], ctx: Context) -> None:
    if not _json(members[member]):
        raise Invalid("MEMBER_EMPTY")


def validate_envelope(members: Mapping[str, bytes], member: str, args: Mapping[str, Any], ctx: Context) -> None:
    doc = _json(members[member])
    status = _status(doc)
    if status in PENDING:
        raise Pending(f"PRODUCER_REPORTS_{status.upper()}")
    checks = {
        "ENVELOPE_SCHEMA": doc.get("schema_version") == "1.0",
        "STATUS_NOT_PASS": status == "pass",
        "WRONG_SHA": doc.get("producer_sha") == ctx.sha,
        "ENVELOPE_RUN_MISMATCH": str(doc.get("workflow_run_id")) == ctx.run_id,
        "ENVELOPE_EVENT": doc.get("event") == "workflow_dispatch",
        "REDACTION_NOT_PASS": doc.get("redaction_status") == "pass",
    }
    for code, ok in checks.items():
        if not ok:
            raise Invalid(code)
    summaries = {s.get("category"): s.get("status") for s in doc.get("test_summaries", []) if isinstance(s, dict)}
    for category in args.get("categories", []):
        if summaries.get(category) != "pass":
            raise Invalid(f"CATEGORY_NOT_PASS:{category}")
    for entry in doc.get("artifact_inventory", []):
        data = members.get(Path(str(entry.get("path", ""))).name)
        if data is None or sha256(data) != entry.get("sha256"):
            raise Invalid("MEMBER_CHECKSUM_MISMATCH")


def validate_phase_pass(members: Mapping[str, bytes], member: str, args: Mapping[str, Any], ctx: Context) -> None:
    doc = _json(members[member])
    _check_status_and_sha(doc, ctx)
    if str(doc.get("workflow_run_id", doc.get("run_id"))) != ctx.run_id:
        raise Invalid("PHASE_RUN_MISMATCH")
    skipped = doc.get("skipped", [])
    if skipped not in ([], 0, None):
        raise Invalid("MANDATORY_TEST_SKIPPED")
    executed = doc.get("executed_tests")
    if not (executed if isinstance(executed, list) else isinstance(executed, int) and executed > 0):
        raise Invalid("NO_TESTS_EXECUTED")
    for key in args.get("required_keys", []):
        if not doc.get(key):
            raise Invalid(f"MISSING_KEY:{key}")


SUPPLY_CHAIN_CHECKS = {
    "sbom": lambda r: bool(re.fullmatch(r"[0-9a-f]{64}", str(r.get("sbom_sha256", "")))),
    "provenance": lambda r: r.get("attestation_verification") == "verified",
    "signature_verification": lambda r: r.get("signature_verification") == "verified",
    "vulnerability_scan": lambda r: r.get("scan_result") == "pass" and r.get("critical_vulnerabilities") == 0,
}
SUPPLY_CHAIN_CHART_CHECKS = {"signature_verification"}


def validate_supply_chain(members: Mapping[str, bytes], member: str, args: Mapping[str, Any], ctx: Context) -> None:
    """Check the per-component records emitted by platform_certification/supply_chain.py."""
    doc = _json(members[member])
    _check_status_and_sha(doc, ctx)
    if str(doc.get("workflow_run_id")) != ctx.run_id:
        raise Invalid("SUPPLY_CHAIN_RUN_MISMATCH")
    components = doc.get("components")
    if not isinstance(components, list) or not components:
        raise Invalid("NO_COMPONENTS")
    check = SUPPLY_CHAIN_CHECKS[args["check"]]
    records = [(str(r.get("component")), r) for r in components if isinstance(r, dict)]
    if len(records) != len(components):
        raise Invalid("MALFORMED_COMPONENT")
    if args["check"] in SUPPLY_CHAIN_CHART_CHECKS:
        chart = doc.get("chart")
        if not isinstance(chart, dict):
            raise Invalid("CHART_RECORD_MISSING")
        records.append(("chart", chart))
    for name, record in records:
        if not check(record):
            raise Invalid(f"{args['check'].upper()}_NOT_VERIFIED:{name}")


VALIDATORS = {
    "supply_chain": validate_supply_chain,
    "junit": validate_junit,
    "state_json": validate_state_json,
    "json_object": validate_json_object,
    "envelope": validate_envelope,
    "phase_pass": validate_phase_pass,
}


def run_validator(spec: Mapping[str, Any], members: Mapping[str, bytes], ctx: Context) -> tuple[str, str | None]:
    """Return (status, reason): status is 'valid', 'failed' or 'missing'."""
    member = spec["member"]
    if member not in members:
        return "failed", "MEMBER_ABSENT"
    try:
        VALIDATORS[spec["validator"]](members, member, spec.get("validator_args", {}), ctx)
    except Pending as pending:
        return "missing", str(pending)
    except Invalid as invalid:
        return "failed", str(invalid)
    return "valid", None


# --------------------------------------------------------------------------- selection


def load_sources(path: Path = SOURCES) -> dict[str, dict[str, Any]]:
    doc = yaml.safe_load(path.read_text())
    return dict(doc["sources"])


def controls_by_type(path: Path = REGISTRY) -> dict[str, list[str]]:
    mapping: dict[str, list[str]] = {}
    for entry in yaml.safe_load(path.read_text())["evidence"]:
        mapping.setdefault(entry["evidence_type"], []).append(entry["control_id"])
    return mapping


def _latest_attempts(runs: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    latest: dict[Any, Mapping[str, Any]] = {}
    for item in runs:
        key = item.get("id")
        if int(item.get("run_attempt", 1)) >= int(latest.get(key, {}).get("run_attempt", 0)):
            latest[key] = item
    return list(latest.values())


def select_job_run(
    runs: Sequence[Mapping[str, Any]], client: Client, *, repository: str, workflow: str, sha: str, job: str
) -> Mapping[str, Any]:
    qualifying = [
        r
        for r in _latest_attempts(runs)
        if r.get("head_sha") == sha
        and r.get("status") == "completed"
        and r.get("event") == "workflow_dispatch"
        and str(r.get("path", "")).endswith(workflow)
        and r.get("repository", {}).get("full_name") == repository
    ]
    if not qualifying:
        raise SelectionError("missing_qualifying_run")
    passed = [
        r
        for r in qualifying
        if any(j.get("name") == job and j.get("conclusion") == "success" for j in client.jobs(r["id"]))
    ]
    if len(passed) > 1:
        raise SelectionError("ambiguous_successful_runs")
    if not passed:
        raise SelectionError("job_conclusion_not_success")
    return passed[0]


def select_self_run(client: Client, ctx: Context, *, repository: str) -> Mapping[str, Any]:
    run = client.run(ctx.run_id)
    ok = (
        str(run.get("id")) == ctx.run_id
        and run.get("head_sha") == ctx.sha
        and run.get("event") == "workflow_dispatch"
        and run.get("status") == "in_progress"
        and run.get("repository", {}).get("full_name") == repository
    )
    if not ok:
        raise SelectionError("self_run_not_qualifying")
    return run


def locate(spec: Mapping[str, Any], client: Client, ctx: Context) -> tuple[Mapping[str, Any], Mapping[str, Any]]:
    """Return (run, artifact) for a source, or raise SelectionError."""
    kind = spec["kind"]
    if kind == "self_artifact":
        run = select_self_run(client, ctx, repository=ctx.repository)
    elif kind == "job_result":
        run = select_job_run(
            client.workflow_runs(spec["workflow"], ctx.sha),
            client,
            repository=ctx.repository,
            workflow=spec["workflow"],
            sha=ctx.sha,
            job=spec["job"],
        )
    else:
        run = select_run(
            client.workflow_runs(spec["workflow"], ctx.sha),
            repository=ctx.repository,
            workflow_file=spec["workflow"],
            target_sha=ctx.sha,
        )
    artifact = select_artifact(client.run_artifacts(run["id"]), run["id"], spec["artifact"])
    return run, artifact


def load_members(client: Client, artifact: Mapping[str, Any]) -> tuple[dict[str, bytes], str]:
    data = client.download(artifact)
    try:
        return _safe_members(zipfile.ZipFile(io.BytesIO(data))), sha256(data)
    except zipfile.BadZipFile as error:
        raise SelectionError("invalid_archive") from error


def make_item(
    evidence_type: str,
    spec: Mapping[str, Any],
    *,
    ctx: Context,
    run: Mapping[str, Any],
    artifact: Mapping[str, Any],
    archive_sha256: str,
    member_data: bytes,
    status: str,
    reason: str | None,
    hosted_runner: bool,
) -> dict[str, Any]:
    env_class = spec["environment_class"] if hosted_runner else "local"
    item: dict[str, Any] = {
        "evidence_type": evidence_type,
        "repository": ctx.repository,
        "sha": ctx.sha,
        "workflow": str(run.get("path") or spec.get("workflow", "")),
        "workflow_run_id": str(run["id"]),
        "attempt": int(run.get("run_attempt", 1)),
        "created_at": str(artifact.get("created_at") or run.get("created_at") or ""),
        "tool": f"validator:{spec['validator']}",
        "producer": PRODUCER,
        "verifier": "",
        "environment_class": env_class,
        "run_event": str(run.get("event", "")),
        "run_head_sha": str(run.get("head_sha", "")),
        "status": status,
        "source_artifact": spec["artifact"],
        "source_artifact_id": artifact.get("id"),
        "source_artifact_sha256": archive_sha256,
        "source_member": spec["member"],
        "source_member_sha256": sha256(member_data),
        "source_kind": spec["kind"],
        "source_job": spec.get("job", ""),
    }
    if reason:
        item["failure_reason"] = reason
    item["checksum"] = item_checksum(item)
    return item


def build_inventory(
    client: Client,
    ctx: Context,
    sources: Mapping[str, Mapping[str, Any]] | None = None,
    controls: Mapping[str, Sequence[str]] | None = None,
    *,
    hosted_runner: bool = True,
) -> dict[str, Any]:
    sources = sources if sources is not None else load_sources()
    controls = controls if controls is not None else controls_by_type()
    evidence: list[dict[str, Any]] = []
    missing: list[dict[str, Any]] = []
    cache: dict[str, tuple[dict[str, bytes], str]] = {}

    def record_missing(etype: str, reason: str) -> None:
        missing.append({"evidence_type": etype, "reason": reason, "controls": sorted(controls.get(etype, []))})

    for etype in sorted(sources):
        spec = sources[etype]
        if spec["kind"] == "derived":
            continue
        try:
            run, artifact = locate(spec, client, ctx)
            key = f"{run['id']}:{artifact['id']}"
            if key not in cache:
                cache[key] = load_members(client, artifact)
            members, archive_sha = cache[key]
        except (SelectionError, KeyError, ValueError, OSError) as error:
            record_missing(etype, str(error) or type(error).__name__)
            continue
        status, reason = run_validator(spec, members, replace(ctx, run_id=str(run["id"])))
        if status == "missing":
            record_missing(etype, reason or "producer_reports_pending")
            continue
        evidence.append(
            make_item(
                etype,
                spec,
                ctx=ctx,
                run=run,
                artifact=artifact,
                archive_sha256=archive_sha,
                member_data=members.get(spec["member"], b""),
                status=status,
                reason=reason,
                hosted_runner=hosted_runner,
            )
        )
    for item in evidence:
        missing_fields = PROVENANCE - set(item)
        if missing_fields:  # defensive: a builder bug must never emit partial provenance
            raise RuntimeError("inventory item lacks provenance: " + ",".join(sorted(missing_fields)))
    return {
        "schema_version": "1.0",
        "repository": ctx.repository,
        "sha": ctx.sha,
        "built_by_run_id": ctx.run_id,
        "evidence": evidence,
        "missing": missing,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository", required=True)
    parser.add_argument("--sha", required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if not SHA.fullmatch(args.sha):
        parser.error("--sha must be an exact lowercase 40-character commit SHA")
    token = os.getenv("GH_TOKEN")
    if not token:
        parser.error("GH_TOKEN is required")
    ctx = Context(sha=args.sha, repository=args.repository, run_id=str(args.run_id))
    inventory = build_inventory(
        GitHubClient(args.repository, token), ctx, hosted_runner=os.getenv("GITHUB_ACTIONS") == "true"
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8") as handle:
        handle.write(json.dumps(inventory, indent=2, sort_keys=True) + "\n")
    counts = {s: sum(1 for i in inventory["evidence"] if i["status"] == s) for s in ("valid", "failed")}
    print(f"inventory: valid={counts['valid']} failed={counts['failed']} missing={len(inventory['missing'])}")
    for gap in inventory["missing"]:
        print(f"missing {gap['evidence_type']}: {gap['reason']} controls={','.join(gap['controls'])}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

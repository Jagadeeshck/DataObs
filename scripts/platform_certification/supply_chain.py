#!/usr/bin/env python3
"""Digest parsing, supply-chain.json records and run-owned staging cleanup selection.

Nothing here marks a component verified on its own: ``signature_verification`` is "verified" only when the
caller states that ``cosign verify`` succeeded, and the document is ``pass`` only when every required component
has a digest, a SHA-256 SBOM, a passing scan and verified signature and attestations.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any

SCHEMA_VERSION = "1.0"
REQUIRED_COMPONENTS = (
    "api",
    "console",
    "quality-worker",
    "scanner-worker",
    "monitor-runtime",
    "pathway-worker",
    "kafka-observer",
)
CHART_COMPONENT = "chart"
DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
SHA_RE = re.compile(r"^[0-9a-f]{40}$")
HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
DIGEST_IN_TEXT_RE = re.compile(r"(?m)^\s*Digest:\s*(sha256:[0-9a-f]{64})\s*$")
RECORD_KEYS = {
    "component",
    "image",
    "digest",
    "sbom_sha256",
    "scan_result",
    "critical_vulnerabilities",
    "signature_verification",
    "attestation_verification",
}


def parse_digest(text: str) -> str:
    """Return the single sha256 digest from ``helm push``/``docker`` output or a bare digest."""
    candidate = text.strip()
    if DIGEST_RE.match(candidate):
        return candidate
    found = set(DIGEST_IN_TEXT_RE.findall(text))
    if len(found) != 1:
        raise ValueError("expected exactly one sha256 digest")
    return found.pop()


def image_reference(registry: str, component: str, digest: str) -> str:
    if not DIGEST_RE.match(digest):
        raise ValueError("invalid digest")
    if not re.match(r"^[a-z0-9][a-z0-9./_-]*$", registry) or not re.match(r"^[a-z0-9][a-z0-9-]*$", component):
        raise ValueError("invalid registry or component")
    return f"{registry}/{component}@{digest}"


SLSA_PREDICATE_TYPE = "https://slsa.dev/provenance/v0.2"
REPOSITORY_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
WORKFLOW_REF_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/\.github/workflows/[A-Za-z0-9_.-]+\.ya?ml@refs/\S+$")


def provenance_predicate(
    *, workflow_ref: str, repository: str, target_sha: str, run_id: str, run_attempt: str, component: str
) -> dict[str, Any]:
    """SLSA v0.2 predicate for ``cosign attest --type slsaprovenance``; every value comes from GitHub context/inputs."""
    if not WORKFLOW_REF_RE.match(workflow_ref) or not REPOSITORY_RE.match(repository):
        raise ValueError("invalid workflow ref or repository")
    if not workflow_ref.startswith(f"{repository}/"):
        raise ValueError("workflow ref is not in the repository")
    if not SHA_RE.match(target_sha) or not run_id.isdigit() or not run_attempt.isdigit():
        raise ValueError("invalid target sha, run id or run attempt")
    if component not in REQUIRED_COMPONENTS:
        raise ValueError("unknown component")
    return {
        "builder": {"id": f"https://github.com/{workflow_ref}"},
        "buildType": f"https://github.com/{workflow_ref.split('@', 1)[0]}",
        "invocation": {
            "parameters": {
                "target_sha": target_sha,
                "run_id": run_id,
                "run_attempt": run_attempt,
                "component": component,
            }
        },
        "materials": [{"uri": f"git+https://github.com/{repository}", "digest": {"sha1": target_sha}}],
    }


def provenance_errors(
    predicate: Any, *, builder_id: str, repository: str, target_sha: str, component: str
) -> list[str]:
    """Reject a provenance predicate that does not bind this builder, repository commit and component."""
    if not isinstance(predicate, dict):
        return ["provenance predicate is not an object"]
    errors = []
    if (predicate.get("builder") or {}).get("id") != builder_id:
        errors.append("provenance builder.id is missing or not the signing workflow")
    if not isinstance(predicate.get("buildType"), str) or not predicate["buildType"]:
        errors.append("provenance buildType is missing")
    params = (predicate.get("invocation") or {}).get("parameters") or {}
    if params.get("target_sha") != target_sha or params.get("component") != component:
        errors.append("provenance invocation parameters do not match the target sha and component")
    expected = [{"uri": f"git+https://github.com/{repository}", "digest": {"sha1": target_sha}}]
    if predicate.get("materials") != expected:
        errors.append("provenance materials do not bind the repository at the target sha")
    return errors


def attested_provenance_errors(output: str, **expected: str) -> list[str]:
    """Check the SLSA statements printed by ``cosign verify-attestation --type slsaprovenance``."""
    import base64

    statements = []
    for line in output.splitlines():
        if line.strip():
            try:
                envelope = json.loads(line)
                statements.append(json.loads(base64.b64decode(envelope["payload"])))
            except (ValueError, KeyError, TypeError):
                return ["verify-attestation output is not a DSSE envelope"]
    if not statements:
        return ["no attestation was returned"]
    errors = []
    for statement in statements:
        if statement.get("predicateType") != SLSA_PREDICATE_TYPE:
            errors.append(f"attestation predicateType is not {SLSA_PREDICATE_TYPE}")
        else:
            errors.extend(provenance_errors(statement.get("predicate"), **expected))
    return errors


def critical_count(report: dict[str, Any]) -> int:
    """Count CRITICAL findings in a Trivy JSON report. Malformed reports raise rather than count as zero."""
    results = report.get("Results")
    if not isinstance(report, dict) or not isinstance(results, list):
        raise ValueError("trivy report has no Results list")
    total = 0
    for result in results:
        if not isinstance(result, dict):
            raise ValueError("trivy result is not an object")
        for vuln in result.get("Vulnerabilities") or []:
            if vuln.get("Severity") == "CRITICAL":
                total += 1
    return total


def build_record(
    component: str,
    image: str,
    digest: str,
    sbom_bytes: bytes,
    trivy_report: dict[str, Any],
    signature_verified: bool,
    attestations_verified: bool,
) -> dict[str, Any]:
    if not DIGEST_RE.match(digest):
        raise ValueError("invalid digest")
    critical = critical_count(trivy_report)
    return {
        "component": component,
        "image": image,
        "digest": digest,
        "sbom_sha256": hashlib.sha256(sbom_bytes).hexdigest(),
        "scan_result": "pass" if critical == 0 else "fail",
        "critical_vulnerabilities": critical,
        "signature_verification": "verified" if signature_verified else "failed",
        "attestation_verification": "verified" if attestations_verified else "failed",
    }


def build_document(
    records: list[dict[str, Any]],
    *,
    sha: str,
    candidate_version: str,
    run_id: str,
    run_attempt: str,
    signer_identity: str,
    issuer: str,
    chart: dict[str, Any] | None,
) -> dict[str, Any]:
    components = sorted(records, key=lambda r: r["component"])
    doc: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "exact_sha": sha,
        "candidate_version": candidate_version,
        "workflow_run_id": run_id,
        "workflow_run_attempt": run_attempt,
        "certificate_identity": signer_identity,
        "certificate_oidc_issuer": issuer,
        "components": components,
        "chart": chart,
    }
    doc["status"] = "pass" if not validate(doc, require_pass=True) else "fail"
    return doc


def _validate_record(record: Any, errors: list[str], *, label: str) -> None:
    if not isinstance(record, dict) or set(record) != RECORD_KEYS:
        errors.append(f"{label}: record keys differ from schema")
        return
    if not DIGEST_RE.match(str(record["digest"])):
        errors.append(f"{label}: digest is not sha256:<64 hex>")
    elif not str(record["image"]).endswith("@" + record["digest"]):
        errors.append(f"{label}: image reference is not pinned to its digest")
    if not HEX64_RE.match(str(record["sbom_sha256"])):
        errors.append(f"{label}: sbom_sha256 invalid")
    if record["scan_result"] not in {"pass", "fail"}:
        errors.append(f"{label}: scan_result invalid")
    if record["scan_result"] == "pass" and record["critical_vulnerabilities"] != 0:
        errors.append(f"{label}: scan pass with critical findings")
    for key in ("signature_verification", "attestation_verification"):
        if record[key] not in {"verified", "failed"}:
            errors.append(f"{label}: {key} invalid")


def validate(doc: dict[str, Any], *, require_pass: bool = False) -> list[str]:
    """Return schema errors. With ``require_pass`` also return reasons the document cannot be ``pass``."""
    errors: list[str] = []
    if doc.get("schema_version") != SCHEMA_VERSION:
        errors.append("schema_version must be 1.0")
    if not SHA_RE.match(str(doc.get("exact_sha", ""))):
        errors.append("exact_sha must be a 40-character SHA")
    for key in ("candidate_version", "workflow_run_id", "workflow_run_attempt", "certificate_identity"):
        if not doc.get(key):
            errors.append(f"{key} missing")
    if doc.get("certificate_oidc_issuer") != "https://token.actions.githubusercontent.com":
        errors.append("certificate_oidc_issuer must be the GitHub Actions issuer")
    components = doc.get("components")
    if not isinstance(components, list):
        return errors + ["components must be a list"]
    names = [c.get("component") if isinstance(c, dict) else None for c in components]
    if len(names) != len(set(names)):
        errors.append("duplicate component records")
    for record in components:
        _validate_record(record, errors, label=str(record.get("component")) if isinstance(record, dict) else "?")
    chart = doc.get("chart")
    if chart is not None:
        if not isinstance(chart, dict) or not DIGEST_RE.match(str(chart.get("digest", ""))):
            errors.append("chart digest invalid")
        elif chart.get("signature_verification") not in {"verified", "failed"}:
            errors.append("chart signature_verification invalid")
    status = doc.get("status")
    if status not in {None, "pass", "fail"}:
        errors.append("status must be pass or fail")
    if require_pass or status == "pass":
        missing = sorted(set(REQUIRED_COMPONENTS) - set(names))
        if missing:
            errors.append(f"missing components: {', '.join(missing)}")
        for record in components:
            if isinstance(record, dict) and (
                record.get("scan_result") != "pass"
                or record.get("signature_verification") != "verified"
                or record.get("attestation_verification") != "verified"
            ):
                errors.append(f"{record.get('component')}: not scanned clean and verified")
        if not isinstance(chart, dict) or chart.get("signature_verification") != "verified":
            errors.append("chart signature not verified")
    return errors


def select_run_owned_versions(versions: list[dict[str, Any]], run_tag: str, digests: set[str]) -> list[int]:
    """Pick package version ids that this run created: the run tag, or the cosign tags of this run's digests."""
    sig_tags = {d.replace("sha256:", "sha256-") + suffix for d in digests for suffix in (".sig", ".att", ".sbom")}
    selected: list[int] = []
    for version in versions:
        tags = set(((version.get("metadata") or {}).get("container") or {}).get("tags") or [])
        if run_tag in tags or tags & sig_tags or (version.get("name") in digests):
            selected.append(int(version["id"]))
    return selected


def _cmd_record(args: argparse.Namespace) -> int:
    record = build_record(
        args.component,
        args.image,
        parse_digest(args.digest),
        Path(args.sbom).read_bytes(),
        json.loads(Path(args.trivy_report).read_text()),
        args.signature_verified == "true",
        args.attestations_verified == "true",
    )
    Path(args.output).write_text(json.dumps(record, indent=2, sort_keys=True) + "\n")
    return 0


def _cmd_assemble(args: argparse.Namespace) -> int:
    records = [json.loads(p.read_text()) for p in sorted(Path(args.records_dir).glob("*.json")) if p.stem != "chart"]
    chart_path = Path(args.records_dir) / "chart.json"
    chart = json.loads(chart_path.read_text()) if chart_path.exists() else None
    doc = build_document(
        records,
        sha=args.sha,
        candidate_version=args.candidate_version,
        run_id=args.run_id,
        run_attempt=args.run_attempt,
        signer_identity=args.certificate_identity,
        issuer=args.issuer,
        chart=chart,
    )
    Path(args.output).write_text(json.dumps(doc, indent=2, sort_keys=True) + "\n")
    errors = validate(doc)
    for error in errors:
        print(error, file=sys.stderr)
    return 0 if doc["status"] == "pass" and not errors else 1


def _cmd_provenance(args: argparse.Namespace) -> int:
    predicate = provenance_predicate(
        workflow_ref=args.workflow_ref,
        repository=args.repository,
        target_sha=args.target_sha,
        run_id=args.run_id,
        run_attempt=args.run_attempt,
        component=args.component,
    )
    Path(args.output).write_text(json.dumps(predicate, indent=2, sort_keys=True) + "\n")
    return 0


def _cmd_check_provenance(args: argparse.Namespace) -> int:
    errors = attested_provenance_errors(
        sys.stdin.read(),
        builder_id=f"https://github.com/{args.workflow_ref}",
        repository=args.repository,
        target_sha=args.target_sha,
        component=args.component,
    )
    for error in errors:
        print(error, file=sys.stderr)
    return 1 if errors else 0


def _cmd_cleanup_select(args: argparse.Namespace) -> int:
    versions = json.loads(Path(args.versions).read_text())
    digests = set(args.digest or [])
    print("\n".join(str(i) for i in select_run_owned_versions(versions, args.run_tag, digests)))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    rec = sub.add_parser("record")
    for name in ("component", "image", "digest", "sbom", "trivy-report", "output"):
        rec.add_argument(f"--{name}", required=True)
    rec.add_argument("--signature-verified", choices=["true", "false"], required=True)
    rec.add_argument("--attestations-verified", choices=["true", "false"], required=True)
    rec.set_defaults(func=_cmd_record)
    asm = sub.add_parser("assemble")
    for name in ("records-dir", "sha", "candidate-version", "run-id", "run-attempt", "certificate-identity", "output"):
        asm.add_argument(f"--{name}", required=True)
    asm.add_argument("--issuer", default="https://token.actions.githubusercontent.com")
    asm.set_defaults(func=_cmd_assemble)
    sel = sub.add_parser("cleanup-select")
    sel.add_argument("--versions", required=True)
    sel.add_argument("--run-tag", required=True)
    sel.add_argument("--digest", action="append")
    sel.set_defaults(func=_cmd_cleanup_select)
    for name, func in (("provenance", _cmd_provenance), ("check-provenance", _cmd_check_provenance)):
        prov = sub.add_parser(name)
        keys = ("workflow-ref", "repository", "target-sha", "component")
        for key in keys + (("run-id", "run-attempt", "output") if name == "provenance" else ()):
            prov.add_argument(f"--{key}", required=True)
        prov.set_defaults(func=func)
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())

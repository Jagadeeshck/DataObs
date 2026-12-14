"""Evidence inventory builder and verifier. A fake GitHub client is used; no test touches the network."""

from __future__ import annotations

import hashlib
import io
import json
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import pytest
import yaml

from scripts.release.select_producer_evidence import _reevaluate
from scripts.security.build_evidence_inventory import (
    VALIDATORS,
    Context,
    build_inventory,
    controls_by_type,
    item_checksum,
    load_sources,
)
from scripts.security.evaluate_security_posture import evaluate, load, verify_artifact
from scripts.security.verify_evidence_inventory import verify_inventory

SHA = "a" * 40
OTHER = "b" * 40
REPO = "owner/repo"
SELF_RUN = "900"
ROOT = Path(__file__).parents[2]
WORKFLOW = "producer.yml"
ARTIFACT = "producer-evidence"


def zipped(files: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return buffer.getvalue()


def envelope(sha=SHA, run_id="7", status="pass", files=None, categories=("backup",)):
    files = files or {}
    return {
        "schema_version": "1.0",
        "producer_sha": sha,
        "workflow_run_id": run_id,
        "event": "workflow_dispatch",
        "status": status,
        "redaction_status": "pass",
        "test_summaries": [{"category": c, "status": "pass"} for c in categories],
        "artifact_inventory": [{"path": n, "sha256": hashlib.sha256(d).hexdigest()} for n, d in files.items()],
    }


def run_record(run_id=7, sha=SHA, **changes):
    value = {
        "id": run_id,
        "head_sha": sha,
        "status": "completed",
        "conclusion": "success",
        "event": "workflow_dispatch",
        "run_attempt": 1,
        "path": f".github/workflows/{WORKFLOW}",
        "repository": {"full_name": REPO},
        "created_at": "2026-12-12T00:00:00Z",
    }
    value.update(changes)
    return value


class FakeClient:
    def __init__(self, runs=(), archives=None, artifact_overrides=None, jobs=None):
        self.runs = list(runs)
        self.archives = archives or {}  # run id -> {artifact name: bytes}
        self.overrides = artifact_overrides or {}
        self.job_results = jobs or {}
        self.downloads = 0

    def workflow_runs(self, workflow, sha):
        return [r for r in self.runs if r["path"].endswith(workflow)]

    def run(self, run_id):
        try:
            return next(r for r in self.runs if str(r["id"]) == str(run_id))
        except StopIteration:
            raise OSError("HTTP 404") from None

    def run_artifacts(self, run_id):
        out = []
        for index, name in enumerate(self.archives.get(int(run_id), {})):
            item = {
                "id": int(run_id) * 10 + index,
                "name": name,
                "expired": False,
                "workflow_run": {"id": int(run_id)},
                "archive_download_url": f"{run_id}/{name}",
                "created_at": "2026-12-12T00:01:00Z",
            }
            item.update(self.overrides.get((int(run_id), name), {}))
            out.append(item)
        return out

    def jobs(self, run_id):
        return self.job_results.get(int(run_id), [])

    def download(self, artifact):
        self.downloads += 1
        run_id, name = artifact["archive_download_url"].split("/", 1)
        return self.archives[int(run_id)][name]


def source(validator="state_json", member="report.json", kind="workflow_artifact", **extra):
    spec = {
        "kind": kind,
        "workflow": WORKFLOW,
        "artifact": ARTIFACT,
        "member": member,
        "validator": validator,
        "environment_class": "hosted",
    }
    spec.update(extra)
    return spec


def report(sha=SHA, status="pass"):
    return json.dumps({"status": status, "sha": sha}).encode()


def build(client, sources, ctx=None):
    ctx = ctx or Context(sha=SHA, repository=REPO, run_id=SELF_RUN)
    return build_inventory(client, ctx, sources, controls_by_type(), hosted_runner=True)


def one_run_client(members, **kw):
    return FakeClient([run_record()], {7: {ARTIFACT: zipped(members)}}, **kw)


def test_matching_run_yields_valid_item_with_full_provenance():
    inv = build(one_run_client({"report.json": report()}), {"route-security": source()})
    (item,) = inv["evidence"]
    assert item["status"] == "valid" and inv["missing"] == []
    assert verify_artifact(item, SHA, datetime.now(timezone.utc))[0] == "valid"
    assert item["source_member_sha256"] == hashlib.sha256(report()).hexdigest()
    assert item["workflow_run_id"] == "7" and item["environment_class"] == "hosted"


def test_non_actions_runner_forces_local_class():
    client = one_run_client({"report.json": report()})
    inv = build_inventory(
        client, Context(SHA, REPO, SELF_RUN), {"route-security": source()}, controls_by_type(), hosted_runner=False
    )
    assert inv["evidence"][0]["environment_class"] == "local"


@pytest.mark.parametrize(
    "client",
    [
        FakeClient([run_record(sha=OTHER)], {7: {ARTIFACT: zipped({"report.json": report()})}}),
        FakeClient([run_record(event="push")], {7: {ARTIFACT: zipped({"report.json": report()})}}),
        FakeClient([run_record(conclusion="failure")], {7: {ARTIFACT: zipped({"report.json": report()})}}),
        FakeClient([run_record(status="in_progress", conclusion=None)], {7: {ARTIFACT: zipped({})}}),
        FakeClient([], {}),
    ],
    ids=["wrong-sha", "non-dispatch", "failed-run", "incomplete-run", "no-run"],
)
def test_unqualified_runs_yield_missing_with_reason(client):
    inv = build(client, {"secret-scan": source()})
    assert inv["evidence"] == []
    (gap,) = inv["missing"]
    assert gap["evidence_type"] == "secret-scan" and gap["reason"]
    assert "SEC-SECRETS-001" in gap["controls"]


def test_two_successful_runs_are_ambiguous():
    archives = {n: {ARTIFACT: zipped({"report.json": report()})} for n in (7, 8)}
    inv = build(FakeClient([run_record(7), run_record(8)], archives), {"route-security": source()})
    assert inv["evidence"] == [] and inv["missing"][0]["reason"] == "ambiguous_successful_runs"


def test_expired_artifact_is_missing():
    client = one_run_client({"report.json": report()}, artifact_overrides={(7, ARTIFACT): {"expired": True}})
    inv = build(client, {"route-security": source()})
    assert inv["evidence"] == [] and inv["missing"][0]["reason"] == "artifact_missing_or_ambiguous"


def test_unsafe_archive_member_is_missing():
    client = one_run_client({"../escape.json": report()})
    inv = build(client, {"route-security": source()})
    assert inv["evidence"] == [] and inv["missing"][0]["reason"] == "unsafe_archive_member"


def test_validator_failure_yields_failed_item():
    inv = build(one_run_client({"report.json": report(status="fail")}), {"route-security": source()})
    (item,) = inv["evidence"]
    assert item["status"] == "failed" and item["failure_reason"] == "STATUS_NOT_PASS"


def test_wrong_sha_inside_member_fails():
    inv = build(one_run_client({"report.json": report(sha=OTHER)}), {"route-security": source()})
    assert inv["evidence"][0]["status"] == "failed" and inv["evidence"][0]["failure_reason"] == "WRONG_SHA"


def test_pending_report_is_missing_not_valid():
    inv = build(one_run_client({"report.json": report(status="pending")}), {"route-security": source()})
    assert inv["evidence"] == [] and inv["missing"][0]["reason"] == "PRODUCER_REPORTS_PENDING"


def test_absent_member_fails():
    inv = build(one_run_client({"other.json": b"{}"}), {"route-security": source()})
    assert inv["evidence"][0]["failure_reason"] == "MEMBER_ABSENT"


def test_tampered_member_fails_envelope_digest():
    files = {"backup.xml": b"<testsuite/>"}
    doc = envelope(files=files)
    members = {"evidence.json": json.dumps(doc).encode(), "backup.xml": b"<testsuite>tampered</testsuite>"}
    spec = source("envelope", "evidence.json", validator_args={"categories": ["backup"]})
    item = build(one_run_client(members), {"backup-hosted": spec})["evidence"][0]
    assert item["status"] == "failed" and item["failure_reason"] == "MEMBER_CHECKSUM_MISMATCH"


def test_envelope_passes_with_matching_members_and_category():
    files = {"backup.xml": b"<testsuite/>"}
    members = {"evidence.json": json.dumps(envelope(files=files)).encode(), **files}
    spec = source("envelope", "evidence.json", validator_args={"categories": ["backup"]})
    assert build(one_run_client(members), {"backup-hosted": spec})["evidence"][0]["status"] == "valid"


def test_envelope_missing_required_category_fails():
    members = {"evidence.json": json.dumps(envelope(categories=("restore",))).encode()}
    spec = source("envelope", "evidence.json", validator_args={"categories": ["backup"]})
    assert build(one_run_client(members), {"backup-hosted": spec})["evidence"][0]["failure_reason"].startswith(
        "CATEGORY_NOT_PASS"
    )


JUNIT_OK = b'<testsuite><testcase classname="a" name="test_audit_events"/></testsuite>'
JUNIT_SKIP = b'<testsuite><testcase classname="a" name="t"><skipped/></testcase></testsuite>'


@pytest.mark.parametrize(
    ("junit", "args", "status"),
    [
        (JUNIT_OK, {}, "valid"),
        (JUNIT_OK, {"testcase_regex": "audit"}, "valid"),
        (JUNIT_OK, {"testcase_regex": "tenant"}, "failed"),
        (JUNIT_SKIP, {}, "failed"),
        (b"<testsuite/>", {}, "failed"),
        (b"not xml", {}, "failed"),
    ],
)
def test_junit_validator(junit, args, status):
    spec = source("junit", "results.xml", validator_args=args)
    assert build(one_run_client({"results.xml": junit}), {"unit-test": spec})["evidence"][0]["status"] == status


def test_phase_validator_rejects_skips_and_requires_keys():
    def phase(**changes):
        doc = {"status": "pass", "exact_sha": SHA, "workflow_run_id": "7", "executed_tests": 3, "skipped": []}
        doc.update(changes)
        return json.dumps(doc).encode()

    spec = source("phase_pass", "phase.json", validator_args={"required_keys": ["sbom"]})
    ok = build(one_run_client({"phase.json": phase(sbom=["x"])}), {"sbom": spec})["evidence"][0]
    assert ok["status"] == "valid"
    for changes in ({"skipped": ["t"]}, {"executed_tests": 0}, {"workflow_run_id": "8"}, {}):
        item = build(
            one_run_client({"phase.json": phase(**({"sbom": ["x"]} | changes) if changes else {})}), {"sbom": spec}
        )
        assert item["evidence"][0]["status"] == "failed", changes


def test_job_result_uses_job_not_run_conclusion():
    spec = source("json_object", "gate.json", kind="job_result", job="certify")
    failed_run = run_record(conclusion="failure")
    jobs = {7: [{"name": "certify", "conclusion": "success"}, {"name": "assemble-candidate", "conclusion": "failure"}]}
    client = FakeClient([failed_run], {7: {ARTIFACT: zipped({"gate.json": b'{"k":1}'})}}, jobs=jobs)
    assert build(client, {"release-gate": spec})["evidence"][0]["status"] == "valid"
    jobs[7][0]["conclusion"] = "failure"
    assert build(client, {"release-gate": spec})["missing"][0]["reason"] == "job_conclusion_not_success"


def test_self_artifact_requires_current_in_progress_dispatch_run():
    spec = source(kind="self_artifact")
    spec.pop("workflow")
    me = run_record(int(SELF_RUN), status="in_progress", conclusion=None)
    client = FakeClient([me], {int(SELF_RUN): {ARTIFACT: zipped({"report.json": report()})}})
    assert build(client, {"route-security": spec})["evidence"][0]["workflow_run_id"] == SELF_RUN
    me["head_sha"] = OTHER
    assert build(client, {"route-security": spec})["missing"][0]["reason"] == "self_run_not_qualifying"


def test_derived_type_is_never_built_by_the_builder():
    spec = {"kind": "derived", "validator": "verify_evidence_inventory", "environment_class": "hosted"}
    inv = build(FakeClient(), {"evidence-verification": spec})
    assert inv["evidence"] == [] and inv["missing"] == []


# ------------------------------------------------------------------ verifier


def verified(client, inv):
    return verify_inventory(inv, client, Context(SHA, REPO, SELF_RUN), workflow="w.yml", sources=SOURCES_ONE)


SOURCES_ONE = {"route-security": source(), "evidence-verification": {"environment_class": "hosted"}}


def test_verifier_marks_reproducible_items_and_emits_verification_evidence():
    client = one_run_client({"report.json": report()})
    out = verified(client, build(client, {"route-security": source()}))
    by_type = {i["evidence_type"]: i for i in out["evidence"]}
    assert by_type["route-security"]["verifier"].endswith("verify_evidence_inventory.py")
    assert by_type["route-security"]["checksum"] == item_checksum(by_type["route-security"])
    assert by_type["evidence-verification"]["status"] == "valid"
    assert verify_artifact(by_type["evidence-verification"], SHA, datetime.now(timezone.utc))[0] == "valid"


def test_verifier_detects_member_replaced_after_build():
    client = one_run_client({"report.json": report()})
    inv = build(client, {"route-security": source()})
    client.archives[7][ARTIFACT] = zipped({"report.json": report(status="pass") + b" "})
    out = verified(client, inv)
    by_type = {i["evidence_type"]: i for i in out["evidence"]}
    assert by_type["route-security"]["status"] == "failed"
    assert by_type["route-security"]["failure_reason"] == "VERIFY:MEMBER_DIGEST_MISMATCH"
    assert by_type["evidence-verification"]["status"] == "failed"


def test_verifier_detects_tampered_inventory_item_and_changed_run():
    client = one_run_client({"report.json": report()})
    inv = build(client, {"route-security": source()})
    inv["evidence"][0]["status"] = "valid"
    inv["evidence"][0]["sha"] = SHA
    inv["evidence"][0]["created_at"] = "2030-01-01T00:00:00Z"
    out = verified(client, inv)
    assert out["evidence"][0]["failure_reason"] == "VERIFY:INVENTORY_ITEM_CHECKSUM_MISMATCH"
    inv = build(client, {"route-security": source()})
    client.runs[0]["head_sha"] = OTHER
    assert verified(client, inv)["evidence"][0]["failure_reason"] == "VERIFY:REVERIFY_FAILED:run_head_sha_mismatch"


def test_verifier_rejects_inventory_for_other_sha_and_emits_nothing_for_empty_inventory():
    client = one_run_client({"report.json": report()})
    inv = build(client, {"route-security": source()})
    with pytest.raises(ValueError, match="target mismatch"):
        verify_inventory(inv, client, Context(OTHER, REPO, SELF_RUN), workflow="w.yml", sources=SOURCES_ONE)
    empty = verified(FakeClient(), {"sha": SHA, "repository": REPO, "evidence": [], "missing": []})
    assert empty["evidence"] == []


# ------------------------------------------------------------------ real mapping and posture


def test_sources_cover_every_registry_evidence_type_with_known_validators():
    sources = load_sources()
    registry_types = {
        e["evidence_type"]
        for e in yaml.safe_load((ROOT / "docs/security/security-evidence-registry.yaml").read_text())["evidence"]
    }
    # 24 - support-bundle - unit-test (replaced) + token-claims-hosted, iam-governance-hosted, audit-redaction-hosted,
    # support-bundle-hosted (security-final-coverage Part 1)
    # route-policy-coverage: - audit-safety (SEC-SECRETS-002 remapped) + telemetry-leak-hosted
    assert set(sources) == registry_types and len(sources) == 26
    for name, spec in sources.items():
        assert spec["environment_class"] in {"hosted", "hosted_static", "local"}, name
        if spec["kind"] != "derived":
            assert spec["validator"] in VALIDATORS and spec["member"] and spec["artifact"], name
        if spec["kind"] in {"workflow_artifact", "job_result"}:
            assert (ROOT / ".github/workflows" / spec["workflow"]).is_file(), name


def test_real_mapping_workflow_artifact_names_exist_in_producer_workflows():
    for name, spec in load_sources().items():
        if spec["kind"] in {"workflow_artifact", "job_result"} and spec.get("producer_status") == "existing":
            text = (ROOT / ".github/workflows" / spec["workflow"]).read_text()
            assert (
                f"name: {spec['artifact']}" in text
                or f"name: {spec['artifact']}," in text
                or (f"{{name: {spec['artifact']}," in text)
            ), name


def test_empty_producers_yield_incomplete_posture_naming_each_control():
    inv = build(FakeClient(), load_sources())
    assert inv["evidence"] == [] and {g["evidence_type"] for g in inv["missing"]} == set(load_sources()) - {
        "evidence-verification"
    }
    assert all(g["controls"] for g in inv["missing"])
    posture = evaluate(
        load(ROOT / "docs/security/security-controls.yaml"),
        load(ROOT / "docs/security/security-evidence-registry.yaml"),
        inv["evidence"],
        SHA,
        "production",
    )
    assert posture["overall_state"] == "INCOMPLETE"


def test_inventory_round_trips_through_selector_reevaluation():
    client = one_run_client({"report.json": report()})
    inv = verified(client, build(client, {"route-security": source()}))
    posture = evaluate(
        load(ROOT / "docs/security/security-controls.yaml"),
        load(ROOT / "docs/security/security-evidence-registry.yaml"),
        inv["evidence"],
        SHA,
        "production",
    )
    assert _reevaluate(inv, posture)["overall_state"] == posture["overall_state"] == "INCOMPLETE"


# Members emitted by the platform producer (scripts/release/verify_supported_platform.py MANDATORY_PHASES and
# scripts/platform_certification/supply_chain.py). Keep in sync; this set covers the cross-branch seam.
PLATFORM_PHASES = (
    "install",
    "upgrade",
    "oidc",
    "token-claims",
    "hosted-tls",
    "tenant",
    "network-policy",
    "audit-redaction",
    "audit-coverage",
    "support-bundle",
    "telemetry-leak",
    "iam-governance",
    "route-authz",
    "privileged-access",
    "browser",
    "backup-restore",
    "restore-drill",
    "k8s",
)
PLATFORM_MEMBERS = {
    "supply-chain.json",
    "migration.json",
    "kubernetes-report.json",
    *(f"phase-{p}.json" for p in PLATFORM_PHASES),
}


def test_not_yet_produced_members_exist_in_platform_producer_member_set():
    from scripts.security.build_evidence_inventory import load_sources

    for name, spec in load_sources().items():
        if spec.get("producer_status") == "not_yet_produced":
            assert spec["member"] in PLATFORM_MEMBERS, name


def producer_phase(**changes):
    doc = {"status": "pass", "target_sha": SHA, "run_id": "7", "executed_tests": 3, "skipped": 0}
    doc.update(changes)
    return json.dumps(doc).encode()


def producer_supply_chain(**changes):
    record = {
        "component": "api",
        "sbom_sha256": "c" * 64,
        "scan_result": "pass",
        "critical_vulnerabilities": 0,
        "signature_verification": "verified",
        "attestation_verification": "verified",
    }
    doc = {
        "status": "pass",
        "exact_sha": SHA,
        "workflow_run_id": "7",
        "components": [record],
        "chart": {"signature_verification": "verified"},
    }
    doc.update(changes)
    return json.dumps(doc).encode()


def test_phase_validator_accepts_producer_run_id_field():
    spec = source("phase_pass", "phase-hosted-tls.json")
    item = build(one_run_client({"phase-hosted-tls.json": producer_phase()}), {"hosted-tls": spec})["evidence"][0]
    assert item["status"] == "valid"


@pytest.mark.parametrize("check", ["sbom", "provenance", "signature_verification", "vulnerability_scan"])
def test_supply_chain_validator_accepts_producer_schema(check):
    spec = source("supply_chain", "supply-chain.json", validator_args={"check": check})
    item = build(one_run_client({"supply-chain.json": producer_supply_chain()}), {"sbom": spec})["evidence"][0]
    assert item["status"] == "valid"


def test_supply_chain_validator_rejects_unverified_records():
    bad = {
        "sbom": {"sbom_sha256": "zz"},
        "provenance": {"attestation_verification": "failed"},
        "signature_verification": {"signature_verification": "failed"},
        "vulnerability_scan": {"scan_result": "fail", "critical_vulnerabilities": 2},
    }
    for check, change in bad.items():
        record = json.loads(producer_supply_chain())["components"][0] | change
        spec = source("supply_chain", "supply-chain.json", validator_args={"check": check})
        client = one_run_client({"supply-chain.json": producer_supply_chain(components=[record])})
        assert build(client, {"sbom": spec})["evidence"][0]["status"] == "failed", check

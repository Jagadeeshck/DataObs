from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest

from scripts.platform_certification import phases
from scripts.release import build_upgrade_certification as builder
from scripts.release import upgrade_source
from scripts.release import verify_upgrade_certification as vuc
from scripts.release.local_evidence import MARKER_FILE

ROOT = Path(__file__).resolve().parents[2]
SOURCE_PATH = ROOT / "docs/release/upgrade-sources/v1.0.0.json"
SHA = "a" * 40
REPO = "Jagadeeshck/DataObs"
PLATFORM_RUN = "111"
RUN_ID, ATTEMPT = "222", "1"
TERMINAL = "0043_lineage_impact_evaluation_mapping_fields"
WORKFLOW = {
    "name": vuc.WORKFLOW_NAME,
    "run_id": RUN_ID,
    "run_attempt": ATTEMPT,
    "sha": SHA,
    "event": "workflow_dispatch",
}


def _digest(i: int) -> str:
    return "sha256:" + format(i, "x").rjust(64, "0")


def _supply(source: dict[str, Any]) -> dict[str, Any]:
    components = []
    for n, name in enumerate(vuc.COMPONENTS, 1):
        digest = _digest(n)  # differs from every pinned release digest
        components.append(
            {
                "component": name,
                "image": f"ghcr.io/jagadeeshck/dataobs-staging/{name}@{digest}",
                "digest": digest,
                "sbom_sha256": "b" * 64,
                "scan_result": "pass",
                "critical_vulnerabilities": 0,
                "signature_verification": "verified",
                "attestation_verification": "verified",
            }
        )
    return {
        "schema_version": "1.0",
        "exact_sha": SHA,
        "candidate_version": "1.0.1-rc.1",
        "workflow_run_id": PLATFORM_RUN,
        "workflow_run_attempt": "1",
        "certificate_identity": "x",
        "certificate_oidc_issuer": "https://token.actions.githubusercontent.com",
        "components": components,
        "chart": {"digest": _digest(99), "signature_verification": "verified"},
        "status": "pass",
    }


def _phase(name: str, names: list[str], details: dict | None = None, *, states: dict[str, str] | None = None, **kw):
    checks = [{"name": n, "state": (states or {}).get(n, "pass"), "detail": ""} for n in names]
    args = dict(
        phase=name,
        checks=checks,
        started_at="2026-01-01T00:00:00Z",
        finished_at="2026-01-01T00:01:00Z",
        target_sha=SHA,
        run_id=RUN_ID,
        run_attempt=ATTEMPT,
        details=details,
    )
    args.update(kw)
    return phases.build_phase(**args)


def _details(source: dict[str, Any], supply: dict[str, Any]) -> dict[str, Any]:
    return {
        "source_version": "1.0.0",
        "target_version": "1.0.1",
        "target_sha": SHA,
        "source_digests": {i["component"]: i["digest"] for i in source["images"]},
        "candidate_digests": {c["component"]: c["digest"] for c in supply["components"]},
        "chart_digest_source": source["chart"]["digest"],
        "revision_before": 1,
        "revision_after": 2,
        "revision_after_rollback": 3,
        "revision_after_reupgrade": 4,
        "terminal_migration_before": TERMINAL,
        "terminal_migration_after": TERMINAL,
        "terminal_migration_after_rollback": TERMINAL,
        "terminal_migration_after_reupgrade": TERMINAL,
        "scope": "test",
    }


class Bundle:
    def __init__(self, root: Path):
        self.root = root
        self.source = json.loads(SOURCE_PATH.read_text())
        self.supply = _supply(self.source)
        self.identity = {
            "schema_version": "1.0",
            "target_sha": SHA,
            "terminal_migration": TERMINAL,
            "chart_version": "1.0.1",
            "chart_app_version": "1.0.1",
            "source_file_sha256": vuc.sha256_file(SOURCE_PATH),
        }
        self.details = _details(self.source, self.supply)
        self.upgrade_states: dict[str, str] = {}
        self.upgrade_checks = vuc.required_checks()
        self.phase_kw: dict[str, dict] = {}
        self.platform_run = {
            "id": int(PLATFORM_RUN),
            "head_sha": SHA,
            "status": "completed",
            "conclusion": "success",
            "event": "workflow_dispatch",
            "run_attempt": 1,
            "path": ".github/workflows/team-0-first-supported-platform-release-v1.yml",
            "repository": {"full_name": REPO},
        }
        self.workflow = dict(WORKFLOW)
        self.skip: set[str] = set()

    def write(self) -> None:
        (self.root / "supply").mkdir(parents=True, exist_ok=True)
        (self.root / "install").mkdir(parents=True, exist_ok=True)
        (self.root / "identity").mkdir(parents=True, exist_ok=True)
        (self.root / "supply" / vuc.SUPPLY_CHAIN_FILE).write_text(json.dumps(self.supply))
        (self.root / "identity" / vuc.IDENTITY_FILE).write_text(json.dumps(self.identity))
        for phase in vuc.REQUIRED_PHASES:
            if phase in self.skip:
                continue
            if phase == vuc.UPGRADE_PHASE:
                doc = _phase(
                    phase, self.upgrade_checks, self.details, states=self.upgrade_states, **self.phase_kw.get(phase, {})
                )
            else:
                doc = _phase(phase, ["a", "b"], {}, **self.phase_kw.get(phase, {}))
            (self.root / "install" / f"phase-{phase}.json").write_text(json.dumps(doc))

    def verify(self, **override) -> dict[str, Any]:
        self.write()
        kwargs: dict[str, Any] = dict(
            input_dir=self.root,
            target_sha=SHA,
            platform_run_id=PLATFORM_RUN,
            repository=REPO,
            platform_run=self.platform_run,
            source=self.source,
            source_sha256=vuc.sha256_file(SOURCE_PATH),
            workflow=self.workflow,
        )
        kwargs.update(override)
        return vuc.verify(**kwargs)

    def certify(self, verification: dict[str, Any], **override) -> dict[str, Any]:
        path = self.root.parent / "verification.json"
        path.write_text(json.dumps(verification))
        kwargs: dict[str, Any] = dict(
            input_dir=self.root,
            verification_path=path,
            source=self.source,
            target_sha=SHA,
            platform_run_id=PLATFORM_RUN,
            workflow=self.workflow,
        )
        kwargs.update(override)
        return builder.build(**kwargs)


@pytest.fixture
def bundle(tmp_path: Path) -> Bundle:
    root = tmp_path / "in"
    root.mkdir()
    return Bundle(root)


def test_passing_bundle_verifies_and_certifies(bundle: Bundle) -> None:
    verification = bundle.verify()
    assert verification["failures"] == [] and verification["status"] == "pass"
    document = bundle.certify(verification)
    assert document["status"] == "pass" and document["failure_reasons"] == []
    assert document["kind"] == "upgrade-certification" and document["evidence_class"] == "hosted"
    assert document["source"]["version"] == "1.0.0" and document["target"]["version"] == "1.0.1"
    assert document["source"]["manifest_asset_sha256"] == bundle.source["release_manifest_asset_sha256"]
    assert document["migrations"] == {
        "terminal_before": TERMINAL,
        "terminal_after": TERMINAL,
        "terminal_at_sha": TERMINAL,
        "unchanged": True,
        "additive_forward_only": False,
        "applied_by_upgrade": [],
    }
    assert document["retention"] == {"object_hash_equal": True, "cross_tenant_denied_before_and_after": True}
    assert document["rollback"]["classification"] == "application_only_no_migration_change"
    assert document["workflow"]["run_id"] == RUN_ID and document["workflow"]["event"] == "workflow_dispatch"
    assert document["target"]["signature_verified"] is True
    # the document states facts only: no authority words
    assert not {"go", "GO", "supported", "release_decision"} & set(document)


def test_required_checks_are_the_ones_the_scripts_record() -> None:
    script = (ROOT / "scripts/platform_certification/upgrade_from_release_phase.sh").read_text()
    checks_py = (ROOT / "scripts/platform_certification/upgrade_checks.py").read_text()
    for name in vuc.required_checks():
        if name.startswith("deployment "):
            continue  # generated from a loop; covered by the static script test
        stem = name
        for label in vuc.LABELS:
            stem = stem.replace(f" {label}", "")
        assert (
            name in script
            or stem in checks_py
            or any(frag in script for frag in (stem.replace(c, "${component}") for c in vuc.COMPONENTS))
        ), name


def _expect_fail(result: dict[str, Any], needle: str) -> None:
    assert result["status"] == "fail"
    assert any(needle in f for f in result["failures"]), result["failures"]


def test_wrong_target_sha(bundle: Bundle) -> None:
    _expect_fail(bundle.verify(target_sha="b" * 40), "different sha")


@pytest.mark.parametrize(
    ("mutate", "needle"),
    [
        (lambda r: r.update(head_sha="c" * 40), "platform run not qualifying"),
        (lambda r: r.update(event="pull_request"), "platform run not qualifying"),
        (lambda r: r.update(conclusion="failure"), "platform run not qualifying"),
        (lambda r: r.update(path=".github/workflows/other.yml"), "platform run not qualifying"),
        (lambda r: r.update(id=999), "platform run id differs"),
        (lambda r: r.update(status="in_progress"), "platform run not qualifying"),
    ],
)
def test_platform_run_must_be_a_successful_dispatch_of_the_platform_workflow(bundle: Bundle, mutate, needle) -> None:
    mutate(bundle.platform_run)
    _expect_fail(bundle.verify(), needle)


def test_pull_request_event_workflow_is_rejected(bundle: Bundle) -> None:
    bundle.workflow["event"] = "pull_request"
    _expect_fail(bundle.verify(), "not workflow_dispatch")


def test_wrong_workflow_name_or_sha(bundle: Bundle) -> None:
    bundle.workflow["name"] = "Something else"
    _expect_fail(bundle.verify(), "workflow name")
    bundle.workflow.update(name=vuc.WORKFLOW_NAME, sha="d" * 40)
    _expect_fail(bundle.verify(), "workflow run sha")


def test_source_digest_differing_from_pinned_file(bundle: Bundle) -> None:
    bundle.details["source_digests"]["api"] = _digest(77)
    _expect_fail(bundle.verify(), "source image digests differ from the pinned source")


def test_source_chart_digest_differing_from_pinned_file(bundle: Bundle) -> None:
    bundle.details["chart_digest_source"] = _digest(78)
    _expect_fail(bundle.verify(), "source chart digest differs")


def test_source_equal_to_target_for_all_components(bundle: Bundle) -> None:
    same = {i["component"]: i["digest"] for i in bundle.source["images"]}
    for record in bundle.supply["components"]:
        record["digest"] = same[record["component"]]
        record["image"] = f"ghcr.io/jagadeeshck/dataobs-staging/{record['component']}@{record['digest']}"
    bundle.details["candidate_digests"] = same
    _expect_fail(bundle.verify(), "nothing was upgraded")


def test_candidate_digests_must_equal_platform_supply_chain(bundle: Bundle) -> None:
    bundle.details["candidate_digests"]["api"] = _digest(55)
    _expect_fail(bundle.verify(), "candidate digests differ from the platform supply chain")


@pytest.mark.parametrize(
    "stage", ["terminal_migration_after", "terminal_migration_after_rollback", "terminal_migration_before"]
)
def test_terminal_migration_change(bundle: Bundle, stage: str) -> None:
    bundle.details[stage] = "0042_new_thing"
    _expect_fail(bundle.verify(), "terminal migration changed")


def test_terminal_must_equal_the_registry_terminal_at_the_sha(bundle: Bundle) -> None:
    bundle.identity["terminal_migration"] = "0042_new_thing"
    _expect_fail(bundle.verify(), "terminal migration changed or differs")


def test_a_skipped_required_check_never_passes(bundle: Bundle) -> None:
    bundle.upgrade_states = {"seed object unchanged after-upgrade": "skip"}
    result = bundle.verify()
    _expect_fail(result, "seed object unchanged after-upgrade")
    assert any("not an executed pass" in f for f in result["failures"])


def test_a_missing_required_check_fails(bundle: Bundle) -> None:
    bundle.upgrade_checks = [c for c in bundle.upgrade_checks if c != "source image signatures verify"]
    _expect_fail(bundle.verify(), "source image signatures verify")


def test_a_skipped_phase_never_passes(bundle: Bundle) -> None:
    bundle.skip = {"tenant"}
    _expect_fail(bundle.verify(), "phase-tenant.json: expected exactly one file")


def test_failed_auth_phase_fails(bundle: Bundle) -> None:
    bundle.phase_kw["oidc"] = {"checks": [{"name": "a", "state": "fail", "detail": "x"}]}
    _expect_fail(bundle.verify(), "phase oidc: not an executed pass")


def test_phase_bound_to_another_run_attempt(bundle: Bundle) -> None:
    bundle.phase_kw["tenant"] = {"run_attempt": "2"}
    _expect_fail(bundle.verify(), "phase tenant: run id or attempt differs")


def test_tampered_phase_checksum_fails(bundle: Bundle) -> None:
    bundle.write()
    path = bundle.root / "install" / "phase-tenant.json"
    doc = json.loads(path.read_text())
    doc["checks"][0]["detail"] = "edited after the fact"
    path.write_text(json.dumps(doc))
    result = vuc.verify(
        input_dir=bundle.root,
        target_sha=SHA,
        platform_run_id=PLATFORM_RUN,
        repository=REPO,
        platform_run=bundle.platform_run,
        source=bundle.source,
        source_sha256=vuc.sha256_file(SOURCE_PATH),
        workflow=bundle.workflow,
    )
    _expect_fail(result, "checksum mismatch")


def test_tampering_after_verification_fails_the_builder(bundle: Bundle) -> None:
    verification = bundle.verify()
    (bundle.root / "install" / "phase-oidc.json").write_text("{}")
    document = bundle.certify(verification)
    assert document["status"] == "fail"
    assert any("differs from the verified checksum" in r for r in document["failure_reasons"])


def test_local_markers_are_rejected(bundle: Bundle) -> None:
    bundle.write()
    (bundle.root / MARKER_FILE).write_text("{}")
    result = vuc.verify(
        input_dir=bundle.root,
        target_sha=SHA,
        platform_run_id=PLATFORM_RUN,
        repository=REPO,
        platform_run=bundle.platform_run,
        source=bundle.source,
        source_sha256=vuc.sha256_file(SOURCE_PATH),
        workflow=bundle.workflow,
    )
    _expect_fail(result, "local non-evidence marker")


def test_local_run_id_inside_a_document_is_rejected(bundle: Bundle) -> None:
    bundle.details["scope"] = "ok"
    bundle.supply["workflow_run_id"] = "local-1"
    _expect_fail(bundle.verify(), "LOCAL_EVIDENCE")


def test_duplicate_artifacts_are_rejected(bundle: Bundle) -> None:
    bundle.write()
    (bundle.root / "other").mkdir()
    (bundle.root / "other" / "phase-tenant.json").write_text(
        (bundle.root / "install" / "phase-tenant.json").read_text()
    )
    result = vuc.verify(
        input_dir=bundle.root,
        target_sha=SHA,
        platform_run_id=PLATFORM_RUN,
        repository=REPO,
        platform_run=bundle.platform_run,
        source=bundle.source,
        source_sha256=vuc.sha256_file(SOURCE_PATH),
        workflow=bundle.workflow,
    )
    _expect_fail(result, "expected exactly one file, found 2")


def test_candidate_version_must_match_chart_version(bundle: Bundle) -> None:
    bundle.identity["chart_version"] = bundle.identity["chart_app_version"] = "1.0.2"
    _expect_fail(bundle.verify(), "candidate version does not match")


def test_identity_bound_to_another_sha_or_source(bundle: Bundle) -> None:
    bundle.identity["target_sha"] = "e" * 40
    _expect_fail(bundle.verify(), "identity is bound to a different sha")
    bundle.identity["target_sha"] = SHA
    bundle.identity["source_file_sha256"] = "0" * 64
    _expect_fail(bundle.verify(), "identity source file differs")


def test_unsigned_candidate_fails_supply_chain_validation(bundle: Bundle) -> None:
    bundle.supply["components"][0]["signature_verification"] = "failed"
    _expect_fail(bundle.verify(), "supply-chain")


def test_non_consecutive_revisions(bundle: Bundle) -> None:
    bundle.details["revision_after"] = 5
    _expect_fail(bundle.verify(), "helm revisions are not consecutive")


def test_failed_verification_never_certifies(bundle: Bundle) -> None:
    bundle.details["revision_after"] = 5
    verification = bundle.verify()
    document = bundle.certify(verification)
    assert document["status"] == "fail" and "verification did not pass" in document["failure_reasons"]
    assert document["rollback"]["classification"] == "unvalidated"


def test_verification_bound_to_another_run_fails_the_builder(bundle: Bundle) -> None:
    verification = bundle.verify()
    other = copy.deepcopy(bundle.workflow)
    other["run_id"] = "333"
    document = bundle.certify(verification, workflow=other)
    assert document["status"] == "fail"
    assert any("different sha, platform run or workflow run" in r for r in document["failure_reasons"])


def test_cli_roundtrip_and_identity(bundle: Bundle, tmp_path: Path) -> None:
    bundle.write()
    migration = tmp_path / "migration.json"
    migration.write_text(json.dumps({"terminal_migration": TERMINAL, "migration_count": 41, "registry_checksum": "x"}))
    ident = tmp_path / "id.json"
    assert (
        builder.main(
            [
                "identity",
                "--target-sha",
                SHA,
                "--source",
                str(SOURCE_PATH),
                "--migration",
                str(migration),
                "--output",
                str(ident),
            ]
        )
        == 0
    )
    built = json.loads(ident.read_text())
    assert built["terminal_migration"] == TERMINAL and built["source_file_sha256"] == vuc.sha256_file(SOURCE_PATH)
    assert built["chart_version"] == built["chart_app_version"]
    run = tmp_path / "run.json"
    run.write_text(json.dumps(bundle.platform_run))
    verification = tmp_path / "v.json"
    base = [
        "--input-dir",
        str(bundle.root),
        "--target-sha",
        SHA,
    ]
    wf = [
        "--workflow-name",
        vuc.WORKFLOW_NAME,
        "--run-id",
        RUN_ID,
        "--run-attempt",
        ATTEMPT,
        "--workflow-sha",
        SHA,
        "--event",
        "workflow_dispatch",
    ]
    # the identity built from the real Chart.yaml has the repository's chart version, so it is replaced by the fixture identity
    assert (
        vuc.main(
            [
                *base,
                "--source",
                str(SOURCE_PATH),
                "--platform-run-id",
                PLATFORM_RUN,
                "--platform-run",
                str(run),
                "--repository",
                REPO,
                *wf,
                "--output",
                str(verification),
            ]
        )
        == 0
    )
    out = tmp_path / "out"
    assert (
        builder.main(
            [
                "certify",
                "--source",
                str(SOURCE_PATH),
                "--input-dir",
                str(bundle.root),
                "--verification",
                str(verification),
                "--target-sha",
                SHA,
                "--platform-run-id",
                PLATFORM_RUN,
                *wf,
                "--output-dir",
                str(out),
            ]
        )
        == 0
    )
    assert json.loads((out / "upgrade-certification.json").read_text())["status"] == "pass"
    assert upgrade_source.load(SOURCE_PATH)


TERMINAL_0041 = "0041_privileged_access_grants"
ORDERED = ["0040_security_event_audit_fields", TERMINAL_0041, "0042_kafka_observer_lease_mapping_fields", TERMINAL]


def _additive(bundle: Bundle, before: str = TERMINAL_0041) -> None:
    """The v1.0.2 -> v1.0.3 forward-only path: stored terminal 0041 before, 0043 after the upgrade, and the rollback and
    re-upgrade stages recorded as not_applicable with no revision or terminal for them."""
    bundle.identity["ordered_migration_ids"] = ORDERED
    bundle.details.update(
        terminal_migration_before=before,
        terminal_migration_after=TERMINAL,
        terminal_migration_after_rollback=None,
        terminal_migration_after_reupgrade=None,
        revision_after_rollback=None,
        revision_after_reupgrade=None,
        migrations_applied_by_upgrade=ORDERED[ORDERED.index(before) + 1 :],
    )
    bundle.upgrade_states = {n: "not_applicable" for n in vuc.forward_only_not_applicable_checks()}


def test_additive_upgrade_0041_to_0043_verifies_and_is_classified(bundle: Bundle) -> None:
    _additive(bundle)
    # Not vacuous: the stored terminal really moves from 0041 to 0043 and no stage reuses the target as "before".
    assert bundle.details["terminal_migration_before"] == "0041_privileged_access_grants"
    assert bundle.details["terminal_migration_after"] == "0043_lineage_impact_evaluation_mapping_fields"
    assert bundle.details["terminal_migration_before"] != bundle.details["terminal_migration_after"]
    verification = bundle.verify()
    assert verification["failures"] == [] and verification["status"] == "pass"
    document = bundle.certify(verification)
    assert document["status"] == "pass"
    assert document["migrations"]["unchanged"] is False
    assert document["migrations"]["terminal_before"] == "0041_privileged_access_grants"
    assert document["migrations"]["terminal_after"] == "0043_lineage_impact_evaluation_mapping_fields"
    assert document["migrations"]["additive_forward_only"] is True
    assert document["migrations"]["applied_by_upgrade"] == ORDERED[2:]
    assert document["rollback"] == {
        "classification": "blocked_by_migration",
        "stages": {"rollback": "not_applicable", "reupgrade": "not_applicable"},
    }


def test_forward_only_stages_are_recorded_in_the_phase_and_never_counted_as_passes(bundle: Bundle) -> None:
    _additive(bundle)
    bundle.write()
    phase = json.loads((bundle.root / "install" / f"phase-{vuc.UPGRADE_PHASE}.json").read_text())
    recorded = [c["name"] for c in phase["checks"] if c["state"] == "not_applicable"]
    assert sorted(recorded) == sorted(vuc.forward_only_not_applicable_checks())
    assert "helm rollback to the released revision succeeds" in recorded
    assert "helm re-upgrade to the candidate rolls out" in recorded
    assert phase["skipped"] == 0 and phase["status"] == "pass"
    assert phase["executed_tests"] == len(phase["checks"]) - len(recorded)
    # the strict upgrade-stage checks stay required passes
    strict = {
        "helm upgrade from the released version to the candidate rolls out",
        "additive forward migrations only after-upgrade",
        "health endpoints ready after-upgrade",
        "seed object unchanged after-upgrade",
    }
    assert strict.isdisjoint(recorded)
    assert all(c["state"] == "pass" for c in phase["checks"] if c["name"] in strict)


def test_same_terminal_upgrade_with_registry_order_keeps_the_old_class(bundle: Bundle) -> None:
    bundle.identity["ordered_migration_ids"] = ORDERED
    bundle.details["migrations_applied_by_upgrade"] = []
    document = bundle.certify(bundle.verify())
    assert document["migrations"]["unchanged"] is True and document["migrations"]["additive_forward_only"] is False
    assert document["rollback"]["classification"] == "application_only_no_migration_change"
    assert document["rollback"]["stages"] == {"rollback": "executed", "reupgrade": "executed"}


def test_same_terminal_upgrade_cannot_record_stages_as_not_applicable(bundle: Bundle) -> None:
    bundle.upgrade_states = {"helm rollback to the released revision succeeds": "not_applicable"}
    result = bundle.verify()
    _expect_fail(result, "'helm rollback to the released revision succeeds' is not_applicable, expected pass")
    _expect_fail(result, "not_applicable outside a forward-only path")


def test_forward_only_upgrade_cannot_pass_the_rollback_stage(bundle: Bundle) -> None:
    _additive(bundle)
    bundle.upgrade_states.pop("helm rollback to the released revision succeeds")
    _expect_fail(bundle.verify(), "'helm rollback to the released revision succeeds' is pass, expected not_applicable")


def test_forward_only_not_applicable_stage_cannot_be_missing_or_skipped(bundle: Bundle) -> None:
    _additive(bundle)
    bundle.upgrade_states["helm re-upgrade to the candidate rolls out"] = "skip"
    result = bundle.verify()
    _expect_fail(result, "'helm re-upgrade to the candidate rolls out' is skip, expected not_applicable")
    assert any("not an executed pass" in f for f in result["failures"])


def test_forward_only_upgrade_requires_the_target_terminal_after_the_upgrade(bundle: Bundle) -> None:
    _additive(bundle)
    bundle.details["terminal_migration_after"] = ORDERED[2]
    _expect_fail(bundle.verify(), "terminal migration changed")


@pytest.mark.parametrize("stage", ["terminal_migration_after_rollback", "terminal_migration_after_reupgrade"])
def test_forward_only_upgrade_records_no_rollback_terminal(bundle: Bundle, stage: str) -> None:
    _additive(bundle)
    bundle.details[stage] = TERMINAL
    _expect_fail(bundle.verify(), "forward-only upgrade must record no rollback or re-upgrade")


@pytest.mark.parametrize("stage", ["revision_after_rollback", "revision_after_reupgrade"])
def test_forward_only_upgrade_records_no_rollback_revision(bundle: Bundle, stage: str) -> None:
    _additive(bundle)
    bundle.details[stage] = 3
    _expect_fail(bundle.verify(), "forward-only upgrade must record no rollback or re-upgrade")


def test_forward_only_upgrade_needs_consecutive_upgrade_revisions(bundle: Bundle) -> None:
    _additive(bundle)
    bundle.details["revision_after"] = 5
    _expect_fail(bundle.verify(), "helm revisions are not consecutive")


@pytest.mark.parametrize(
    "check",
    [
        "helm upgrade from the released version to the candidate rolls out",
        "additive forward migrations only after-upgrade",
        "health endpoints ready after-upgrade",
        "seed object unchanged after-upgrade",
        "api readyz via service proxy after the upgrade",
    ],
)
def test_forward_only_upgrade_never_relaxes_the_upgrade_stage_checks(bundle: Bundle, check: str) -> None:
    _additive(bundle)
    bundle.upgrade_states[check] = "not_applicable"
    _expect_fail(bundle.verify(), f"{check!r} is not_applicable, expected pass")


@pytest.mark.parametrize("stage", ["terminal_migration_after_rollback", "terminal_migration_after_reupgrade"])
def test_same_terminal_upgrade_requires_the_target_terminal_after_every_stage(bundle: Bundle, stage: str) -> None:
    bundle.identity["ordered_migration_ids"] = ORDERED
    bundle.details[stage] = ORDERED[2]
    _expect_fail(bundle.verify(), "terminal migration changed")


@pytest.mark.parametrize("before", ["0099_unknown", "0044_beyond_the_terminal", None])
def test_before_must_be_a_registry_ancestor(bundle: Bundle, before) -> None:
    _additive(bundle)
    bundle.details["terminal_migration_before"] = before
    _expect_fail(bundle.verify(), "neither the registry terminal nor one of its ancestors")


def test_applied_list_must_agree_with_the_terminals(bundle: Bundle) -> None:
    _additive(bundle)
    bundle.details["migrations_applied_by_upgrade"] = []
    _expect_fail(bundle.verify(), "inconsistent")


def test_registry_order_must_end_at_the_terminal(bundle: Bundle) -> None:
    _additive(bundle)
    bundle.identity["ordered_migration_ids"] = ORDERED[:-1]
    _expect_fail(bundle.verify(), "migration order is invalid")


def test_additive_phase_check_name_is_required(bundle: Bundle) -> None:
    _additive(bundle)
    bundle.upgrade_checks = [c for c in bundle.upgrade_checks if c != "additive forward migrations only after-upgrade"]
    _expect_fail(bundle.verify(), "additive forward migrations only after-upgrade")


def test_phase_script_records_forward_only_stages_as_not_applicable_and_keeps_rollback_for_other_paths() -> None:
    script = (ROOT / "scripts/platform_certification/upgrade_from_release_phase.sh").read_text()
    marker = 'if [[ "$forward_only" -eq 1 ]]; then'
    before_branch, _, rest = script.partition(marker)
    assert 'forward-only --work-dir "$PLATFORM_WORK_DIR"' in before_branch
    forward, _, other = rest.partition(chr(10) + "else" + chr(10))
    assert "not-applicable" in forward and "helm rollback" not in forward
    assert "helm rollback" in other and "helm re-upgrade" in other
    # the strict upgrade-stage checks run before the branch, for every path
    for strict in ("api readyz via service proxy after the upgrade", "with_api verify --label after-upgrade"):
        assert strict in before_branch


def test_not_applicable_is_a_distinct_phase_state_that_never_counts_as_executed() -> None:
    doc = _phase("p", ["a", "b"], {}, states={"b": "not_applicable"})
    assert doc["status"] == "pass" and doc["executed_tests"] == 1 and doc["skipped"] == 0
    assert phases.validate_phase(doc) == []
    only = _phase("p", ["a"], {}, states={"a": "not_applicable"})
    assert only["status"] == "fail" and only["executed_tests"] == 0

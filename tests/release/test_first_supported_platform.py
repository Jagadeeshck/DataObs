from datetime import datetime, timezone

import pytest

from scripts.release.first_supported_platform import (
    evaluate_profile,
    verify_artifacts,
    verify_evidence,
    verify_supply_chain,
)
from scripts.release.release_decision import decide

SHA = "a" * 40
NOW = datetime(2026, 8, 12, tzinfo=timezone.utc)


def evidence(**updates):
    value = {
        "evidence_category": "hosted",
        "artifact_name": "run",
        "exact_sha": SHA,
        "status": "pass",
        "expires_at": "2026-09-01T00:00:00Z",
        "checksum": "sha256:" + "0" * 64,
    }
    value.update(updates)
    return value


@pytest.mark.parametrize(
    ("updates", "reason"),
    [
        ({"exact_sha": "b" * 40}, "hosted:WRONG_SHA"),
        ({"expires_at": "2026-08-01T00:00:00Z"}, "hosted:STALE_EVIDENCE"),
        ({"evidence_class": "FUNCTIONAL_SIMULATION", "hosted_required": True}, "hosted:SIMULATION_NOT_HOSTED"),
        ({"status": "fail"}, "hosted:REQUIRED_SCENARIO_NOT_PASSING"),
    ],
)
def test_evidence_rejections(updates, reason):
    assert reason in verify_evidence([evidence(**updates)], SHA, NOW)


def test_duplicate_and_missing_evidence_are_rejected():
    item = evidence(status="pending", checksum=None)
    assert "hosted:DUPLICATE_EVIDENCE" in verify_evidence([item, item], SHA, NOW)
    assert verify_evidence([], SHA, NOW) == ["inventory:MISSING_EVIDENCE"]


def test_checksum_mismatch(tmp_path):
    artifact = tmp_path / "artifact"
    artifact.write_text("changed")
    failures = verify_evidence([evidence(path=str(artifact))], SHA, NOW)
    assert "hosted:CHECKSUM_MISMATCH" in failures


def gates(result="PASS", category="security"):
    return [{"id": category, "category": category, "mandatory_profiles": ["development"], "result": result}]


def test_eligible_profile_is_promoted():
    assert evaluate_profile({"candidate_profile": "development", "ha_profile": "development"}, gates()) == "eligible"


@pytest.mark.parametrize("category", ["security", "tenant-isolation", "restore"])
def test_failed_mandatory_profile_gate_prevents_promotion(category):
    assert (
        evaluate_profile({"candidate_profile": "development", "ha_profile": "development"}, gates("FAIL", category))
        == "incomplete"
    )


def test_unsupported_ha_is_rejected_after_passing_gates():
    assert evaluate_profile({"candidate_profile": "development", "ha_profile": "unsupported"}, gates()) == "ineligible"


def manifest():
    return {
        "git_sha": SHA,
        "chart_digest": "sha256:" + "1" * 64,
        "terminal_migration": "0030_x",
        "images": [{"repository": "api", "tag": "rc1", "digest": "sha256:" + "2" * 64, "build_sha": SHA}],
    }


def test_mutable_image_and_build_mismatch_rejected():
    value = manifest()
    value["images"][0].update(tag="latest", build_sha="b" * 40)
    result = verify_artifacts(value)
    assert "MUTABLE_OR_MISSING_IMAGE_DIGEST" in result and "IMAGE_BUILD_SHA_MISMATCH" in result


def test_chart_and_install_substitution_rejected():
    value = manifest()
    value["chart_digest"] = "wrong"
    installed = {
        "chart_digest": "different",
        "git_sha": SHA,
        "terminal_migration": "wrong",
        "image_digests": {},
        "readiness": "fail",
        "authentication": "fail",
        "tenant_isolation": "fail",
    }
    result = verify_artifacts(value, installed)
    assert "INVALID_CHART_DIGEST" in result
    assert "INSTALLED_CHART_DIGEST_MISMATCH" in result
    assert "INSTALLED_TERMINAL_MIGRATION_MISMATCH" in result
    assert "INSTALLED_IMAGE_DIGEST_MISMATCH" in result
    assert "INSTALL_READINESS_FAILED" in result
    assert "INSTALL_AUTHENTICATION_FAILED" in result
    assert "INSTALL_TENANT_ISOLATION_FAILED" in result


def test_supply_chain_failures_are_explicit():
    report = {
        "sbom": "missing",
        "provenance": "invalid",
        "signature": "invalid",
        "critical_vulnerabilities": 1,
        "license_policy": "unknown",
        "waivers": [{"expires_at": "2026-01-01T00:00:00Z"}],
    }
    result = verify_supply_chain(report, NOW)
    assert set(result) >= {
        "INVALID_OR_MISSING_SBOM",
        "INVALID_OR_MISSING_PROVENANCE",
        "INVALID_OR_MISSING_SIGNATURE",
        "UNWAIVED_HIGH_OR_CRITICAL_VULNERABILITY",
        "EXPIRED_VULNERABILITY_WAIVER",
        "LICENSE_POLICY_FAILED",
    }


def authority_manifest(result="pass"):
    keys = (
        "deployment_certification_result",
        "security_certification_result",
        "tenant_isolation_result",
        "recovery_result",
        "upgrade_rollback_result",
        "independent_verification_result",
        "redaction_status",
        "vulnerability_policy_result",
    )
    return {**{key: result for key in keys}, "capability_artifact_inventory": [{"status": "pass"}]}


def test_missing_gate_is_no_go_and_all_pass_allows_publication():
    failed = authority_manifest()
    failed["recovery_result"] = "pending"
    assert decide(failed, dry_run=False)["state"] == "NO_GO"
    assert decide(authority_manifest(), dry_run=False)["state"] == "APPROVED_FOR_PUBLICATION"


def test_publication_mismatch_is_verification_failed():
    value = authority_manifest()
    value["publication_status"] = "published"
    assert decide(value, dry_run=False)["state"] == "VERIFICATION_FAILED"


# --- supported-platform producer (verify + emit) and the load_platform consumer contract ---

import io  # noqa: E402
import json  # noqa: E402
import zipfile  # noqa: E402
from pathlib import Path  # noqa: E402

from scripts.platform_certification import phases as phase_lib  # noqa: E402
from scripts.platform_certification import supply_chain as sc  # noqa: E402
from scripts.release import build_supported_platform as builder  # noqa: E402
from scripts.release import verify_supported_platform as verifier  # noqa: E402
from scripts.release.select_producer_evidence import SelectionError, load_platform  # noqa: E402

RUN_ID = "4242"
DIGEST = "sha256:" + "c" * 64
TERMINAL = "0035_example"
IDENTITY = "https://github.com/o/r/.github/workflows/team-0-first-supported-platform-release-v1.yml@refs/heads/x"


def _write(path: Path, value) -> None:
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n")


def _phase(name: str, checks=None):
    checks = checks if checks is not None else [{"name": "c", "state": "pass", "detail": ""}]
    return phase_lib.build_phase(
        phase=name,
        checks=checks,
        started_at="2026-12-01T00:00:00Z",
        finished_at="2026-12-01T00:01:00Z",
        target_sha=SHA,
        run_id=RUN_ID,
        run_attempt="1",
    )


def make_inputs(tmp_path: Path, *, phase_overrides=None, skip_phase=None):
    supply_dir, install_dir = tmp_path / "supply", tmp_path / "install"
    supply_dir.mkdir()
    install_dir.mkdir()
    records = [
        sc.build_record(c, f"r/{c}@{DIGEST}", DIGEST, b"sbom", {"Results": []}, True, True)
        for c in sc.REQUIRED_COMPONENTS
    ]
    chart = {
        "image": f"r/charts/dataobs@{DIGEST}",
        "digest": DIGEST,
        "version": "1.0.0",
        "app_version": "1.0.0",
        "staging_tag": "run-1-1",
        "signature_verification": "verified",
    }
    supply = sc.build_document(
        records,
        sha=SHA,
        candidate_version="1.0.0-rc.1",
        run_id=RUN_ID,
        run_attempt="1",
        signer_identity=IDENTITY,
        issuer=verifier.OIDC_ISSUER,
        chart=chart,
    )
    _write(supply_dir / "supply-chain.json", supply)
    _write(supply_dir / "migration.json", {"terminal_migration": TERMINAL})
    pods = [{"component": c, "containers": [{"image_id_digest": DIGEST}]} for c in sc.REQUIRED_COMPONENTS]
    report = {
        "kubernetes": {"git_version": "v1.30.13"},
        "terminal_migration": TERMINAL,
        "pods": pods,
        "expected_digests": {c: DIGEST for c in sc.REQUIRED_COMPONENTS},
    }
    _write(install_dir / "kubernetes-report.json", report)
    for name in verifier.MANDATORY_PHASES:
        if name == skip_phase:
            continue
        _write(install_dir / verifier.phase_file(name), (phase_overrides or {}).get(name) or _phase(name))
    return supply_dir, install_dir


def run_verify(supply_dir, install_dir, *, sha=SHA, cosign=lambda _args: True):
    return verifier.verify(supply_dir=supply_dir, install_dir=install_dir, target_sha=sha, run_id=RUN_ID, cosign=cosign)


def emit(tmp_path, supply_dir, install_dir, verification):
    out = tmp_path / "out"
    out.mkdir()
    ver = tmp_path / "verification.json"
    _write(ver, verification)
    verifier_stage = builder._stage  # noqa: SLF001
    verifier_stage(out, supply_dir, install_dir, ver)
    return out, builder.build(output_dir=out, target_sha=SHA, run_id=RUN_ID, run_attempt="1")


def as_zip(out: Path, document) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for path in out.iterdir():
            if path.name != builder.OUTPUT_FILE:
                archive.write(path, path.name)
        archive.writestr(builder.OUTPUT_FILE, json.dumps(document))
    return buffer.getvalue()


def test_passing_run_satisfies_load_platform(tmp_path):
    supply_dir, install_dir = make_inputs(tmp_path)
    verification = run_verify(supply_dir, install_dir)
    assert verification["status"] == "pass", verification["failures"]
    out, document = emit(tmp_path, supply_dir, install_dir, verification)
    assert document["status"] == "pass" and document["infrastructure_class"] == "ephemeral-ci"
    loaded = load_platform(as_zip(out, document), target_sha=SHA, run={"id": int(RUN_ID)})
    assert loaded["status"] == "pass" and loaded["independently_verified"] is True
    # Consumer contract for release authorization: images[] of {component, digest}, derived from image_digests.
    assert loaded["images"] == [{"component": n, "digest": d} for n, d in sorted(loaded["image_digests"].items())]


def test_skipped_phase_never_passes(tmp_path):
    skipped = _phase(
        "tenant", [{"name": "a", "state": "pass", "detail": ""}, {"name": "b", "state": "skip", "detail": ""}]
    )
    supply_dir, install_dir = make_inputs(tmp_path, phase_overrides={"tenant": skipped})
    verification = run_verify(supply_dir, install_dir)
    assert verification["status"] == "fail"
    _, document = emit(tmp_path, supply_dir, install_dir, verification)
    assert document["status"] == "fail" and document["independently_verified"] is False


def test_missing_phase_never_passes(tmp_path):
    supply_dir, install_dir = make_inputs(tmp_path, skip_phase="browser")
    verification = run_verify(supply_dir, install_dir)
    assert verification["status"] == "fail"
    _, document = emit(tmp_path, supply_dir, install_dir, verification)
    assert document["status"] == "fail"


def test_tampered_checksum_after_verification_never_passes(tmp_path):
    supply_dir, install_dir = make_inputs(tmp_path)
    verification = run_verify(supply_dir, install_dir)
    assert verification["status"] == "pass"
    tampered = json.loads((install_dir / "kubernetes-report.json").read_text())
    tampered["kubernetes"]["git_version"] = "v1.31.0"
    _write(install_dir / "kubernetes-report.json", tampered)
    _, document = emit(tmp_path, supply_dir, install_dir, verification)
    assert document["status"] == "fail"
    assert "input checksum differs from the verified checksum" in document["failure_reasons"]


def test_tampered_phase_checksum_fails_verification(tmp_path):
    phase = _phase("oidc")
    phase["executed_tests"] = 99
    supply_dir, install_dir = make_inputs(tmp_path, phase_overrides={"oidc": phase})
    assert run_verify(supply_dir, install_dir)["status"] == "fail"


def test_sha_mismatch_never_passes(tmp_path):
    supply_dir, install_dir = make_inputs(tmp_path)
    assert run_verify(supply_dir, install_dir, sha="b" * 40)["status"] == "fail"
    verification = run_verify(supply_dir, install_dir)
    out = tmp_path / "out"
    out.mkdir()
    ver = tmp_path / "v.json"
    _write(ver, verification)
    builder._stage(out, supply_dir, install_dir, ver)  # noqa: SLF001
    document = builder.build(output_dir=out, target_sha="b" * 40, run_id=RUN_ID, run_attempt="1")
    assert document["status"] == "fail"


def test_unverified_signature_never_passes(tmp_path):
    supply_dir, install_dir = make_inputs(tmp_path)
    verification = run_verify(supply_dir, install_dir, cosign=lambda args: args[0] != "verify")
    assert verification["status"] == "fail"
    _, document = emit(tmp_path, supply_dir, install_dir, verification)
    assert document["status"] == "fail"


def test_running_digest_differs_from_staged_digest_fails(tmp_path):
    supply_dir, install_dir = make_inputs(tmp_path)
    report = json.loads((install_dir / "kubernetes-report.json").read_text())
    report["pods"][0]["containers"][0]["image_id_digest"] = "sha256:" + "d" * 64
    _write(install_dir / "kubernetes-report.json", report)
    assert run_verify(supply_dir, install_dir)["status"] == "fail"


def test_failed_document_is_rejected_by_load_platform(tmp_path):
    supply_dir, install_dir = make_inputs(tmp_path, skip_phase="k8s")
    verification = run_verify(supply_dir, install_dir)
    out, document = emit(tmp_path, supply_dir, install_dir, verification)
    with pytest.raises(SelectionError):
        load_platform(as_zip(out, document), target_sha=SHA, run={"id": int(RUN_ID)})


def test_workflow_has_verify_and_emit_without_decide():
    import yaml

    workflow = yaml.safe_load(
        (
            Path(__file__).resolve().parents[2] / ".github/workflows/team-0-first-supported-platform-release-v1.yml"
        ).read_text()
    )
    jobs = workflow["jobs"]
    assert "decide" not in jobs and jobs["emit"]["needs"] == ["verify"]
    assert set(jobs["verify"]["needs"]) >= {"build-stage-sign", "install-and-certify"}


def test_monitor_runtime_is_not_a_supported_component() -> None:
    assert "monitor-runtime" not in sc.REQUIRED_COMPONENTS
    assert len(sc.REQUIRED_COMPONENTS) == 5
    limitations = (Path(__file__).resolve().parents[2] / "docs/release/known-limitations.md").read_text()
    assert "monitor-runtime is not part of the v1.0.0 supported platform" in limitations


def test_scanner_worker_is_not_a_supported_component() -> None:
    # Defect 15: the chart mounts no scanner config, so scanner-worker is opt-in and not certified for v1.0.0.
    assert "scanner-worker" not in sc.REQUIRED_COMPONENTS
    assert sc.REQUIRED_COMPONENTS == ("api", "console", "quality-worker", "pathway-worker", "kafka-observer")
    limitations = (Path(__file__).resolve().parents[2] / "docs/release/known-limitations.md").read_text()
    assert "scanner-worker is not part of the v1.0.0 supported platform" in limitations


# --- local-evidence guards (F-4, F-3, F-2) ---


def _mark(path: Path, **markers) -> None:
    document = json.loads(path.read_text())
    document.update(markers)
    _write(path, document)


@pytest.mark.parametrize(
    ("target", "markers"),
    [
        ("supply-chain.json", {"non_evidence": True}),
        ("supply-chain.json", {"evidence_class": "local_docker"}),
        ("phase-tenant.json", {"non_evidence": True}),
        ("phase-browser.json", {"evidence_class": "local_docker"}),
        ("kubernetes-report.json", {"non_evidence": True}),
    ],
)
def test_valid_but_local_marked_input_is_rejected(tmp_path, target, markers):
    supply_dir, install_dir = make_inputs(tmp_path)
    assert run_verify(supply_dir, install_dir)["status"] == "pass"  # structurally valid before marking
    _mark((supply_dir if target == "supply-chain.json" else install_dir) / target, **markers)
    result = run_verify(supply_dir, install_dir)
    assert result["status"] == "fail"
    assert any(f.startswith("local evidence:") and "LOCAL_EVIDENCE" in f for f in result["failures"])


@pytest.mark.parametrize("where", ["supply", "install"])
def test_local_marker_sidecar_is_rejected(tmp_path, where):
    supply_dir, install_dir = make_inputs(tmp_path)
    _write((supply_dir if where == "supply" else install_dir) / "LOCAL-NON-EVIDENCE.json", {"note": "x"})
    result = run_verify(supply_dir, install_dir)
    assert result["status"] == "fail"
    assert any("LOCAL-NON-EVIDENCE.json" in f and f.startswith("local evidence:") for f in result["failures"])


def test_missing_cosign_binary_is_a_recorded_failure(tmp_path, monkeypatch):
    def no_binary(*_args, **_kwargs):
        raise FileNotFoundError(2, "No such file or directory: 'cosign'")

    monkeypatch.setattr(verifier.subprocess, "run", no_binary)
    supply_dir, install_dir = make_inputs(tmp_path)
    out = tmp_path / "verification.json"
    code = verifier.main(
        [
            "--supply-dir", str(supply_dir),
            "--install-dir", str(install_dir),
            "--target-sha", SHA,
            "--run-id", RUN_ID,
            "--output", str(out),
        ]
    )  # fmt: skip
    assert code == 1 and out.is_file()
    written = json.loads(out.read_text())
    assert written["status"] == "fail"
    assert any("cosign unavailable" in f for f in written["failures"])


def test_producer_hosted_output_is_unchanged(tmp_path, monkeypatch):
    monkeypatch.delenv("DATAOBS_LOCAL_PLATFORM", raising=False)
    supply_dir, install_dir = make_inputs(tmp_path)
    _, document = emit(tmp_path, supply_dir, install_dir, run_verify(supply_dir, install_dir))
    assert document["evidence_class"] == "hosted" and document["platform"].endswith("ephemeral GitHub-hosted")
    assert "non_evidence" not in document


def test_producer_marks_its_own_output_local_and_load_platform_rejects_it(tmp_path):
    supply_dir, install_dir = make_inputs(tmp_path)
    verification = run_verify(supply_dir, install_dir)
    out = tmp_path / "out"
    out.mkdir()
    ver = tmp_path / "verification.json"
    _write(ver, verification)
    builder._stage(out, supply_dir, install_dir, ver)  # noqa: SLF001
    document = builder.build(output_dir=out, target_sha=SHA, run_id=RUN_ID, run_attempt="1", local=True)
    assert document["evidence_class"] == "local_docker" and document["non_evidence"] is True
    assert document["hosted_product_validation"] is False and "ephemeral GitHub-hosted" not in document["platform"]
    with pytest.raises(SelectionError):
        load_platform(as_zip(out, document), target_sha=SHA, run={"id": int(RUN_ID)})


def test_is_local_mode_detects_env_and_marker(tmp_path, monkeypatch):
    monkeypatch.delenv("DATAOBS_LOCAL_PLATFORM", raising=False)
    assert builder.is_local_mode(tmp_path) is False
    _write(tmp_path / "LOCAL-NON-EVIDENCE.json", {})
    assert builder.is_local_mode(tmp_path) is True
    (tmp_path / "LOCAL-NON-EVIDENCE.json").unlink()
    monkeypatch.setenv("DATAOBS_LOCAL_PLATFORM", "1")
    assert builder.is_local_mode(tmp_path) is True


def test_release_component_set_matches_platform_producer_images(tmp_path):
    """Authorization validator and release manifest use the producer's set, not a private list."""
    from scripts.release import verify_release_authorization as authz

    supply_dir, install_dir = make_inputs(tmp_path)
    verification = run_verify(supply_dir, install_dir)
    assert verification["status"] == "pass", verification["failures"]
    _out, document = emit(tmp_path, supply_dir, install_dir, verification)
    assert {i["component"] for i in document["images"]} == set(sc.REQUIRED_COMPONENTS) == set(authz.COMPONENTS)
    assert authz.staged_images_binding(document["images"]) == document["images"]
    workflow = (Path(__file__).parents[2] / ".github/workflows/release.yml").read_text()
    assert "expected = set(REQUIRED_COMPONENTS)" in workflow
    assert "scanner-worker" not in workflow and "monitor-runtime" not in workflow


def test_release_manifest_elastic_version_is_configured_target():
    from scripts.release.release_metadata import ELASTICSEARCH_VERSION

    workflow = (Path(__file__).parents[2] / ".github/workflows/release.yml").read_text()
    assert '"elastic_stack_compatibility": ELASTICSEARCH_VERSION' in workflow
    assert ELASTICSEARCH_VERSION == "9.5.7"

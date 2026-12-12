"""Local-Docker (``local_ci.py --local-platform``) output must be rejected by every release validator."""

import json
from datetime import datetime, timezone

import pytest

from scripts.ci import local_platform
from scripts.release import local_evidence
from scripts.release.first_supported_platform import verify_artifacts, verify_evidence
from scripts.release.select_producer_evidence import PLATFORM_FILE, SelectionError, load_platform
from scripts.release.verify_release_authorization import capability_gate_binding, validate
from tests.release.test_select_producer_evidence import PLATFORM_WORKFLOW, SHA, platform_doc, run, zipped
from tests.release.test_unified_release_authority import authorization

DIGEST = "sha256:" + "a" * 64


def _load(files):
    return load_platform(zipped(files), target_sha=SHA, run=run(PLATFORM_WORKFLOW))


@pytest.mark.parametrize(
    "marker",
    [
        {"environment_class": "local_docker"},
        {"hosted_product_validation": False},
        {"evidence_kind": "local"},
        {"non_evidence": True},
        {"evidence_class": "local_docker"},
        {"workflow_run_id": "local-20261210-1"},
    ],
)
def test_every_marker_is_detected_anywhere_in_a_document(marker):
    assert local_evidence.local_evidence_reasons({"outer": [{"inner": marker}]})
    with pytest.raises(ValueError, match="local non-evidence"):
        local_evidence.reject_local_evidence({"a": {"b": marker}}, "x")


def test_local_registry_image_reference_is_detected_but_loopback_urls_are_not():
    assert local_evidence.local_evidence_reasons({"image": f"localhost:55055/dataobs-staging/api@{DIGEST}"})
    assert local_evidence.local_evidence_reasons(["oci://127.0.0.1:5000/dataobs-staging/charts/dataobs@" + DIGEST])
    assert not local_evidence.local_evidence_reasons({"issuer": "http://127.0.0.1:18081/realms/dataobs"})
    assert not local_evidence.local_evidence_reasons({"image": f"ghcr.io/jagadeeshck/dataobs-staging/api@{DIGEST}"})


def test_hosted_contract_without_markers_is_still_accepted():
    assert _load(platform_doc())[PLATFORM_FILE if False else "status"] == "pass"


@pytest.mark.parametrize(
    "changes",
    [
        {"environment_class": "local_docker"},
        {"hosted_product_validation": False},
        {"evidence_kind": "local", "non_evidence": True},
        {"supply_chain": {"images": [f"localhost:55055/dataobs-staging/api@{DIGEST}"]}},
    ],
)
def test_platform_loader_rejects_local_marks_even_with_forged_hosted_class(changes):
    # evidence_class stays "hosted" (the producer hard-codes it) and every other hosted check passes.
    with pytest.raises(SelectionError, match="platform_local_non_evidence"):
        _load(platform_doc(**changes))


def test_platform_loader_rejects_marker_file_and_marked_sibling_member():
    files = platform_doc()
    files[local_evidence.MARKER_FILE] = json.dumps(local_platform.marker_document("local-x")).encode()
    with pytest.raises(SelectionError, match="platform_local_non_evidence"):
        _load(files)
    files = platform_doc()
    files["supply-chain.json"] = json.dumps({"component": "api", "environment_class": "local_docker"}).encode()
    with pytest.raises(SelectionError, match="platform_local_non_evidence"):
        _load(files)


def test_real_local_marking_output_is_rejected_end_to_end(tmp_path):
    """The runner's own marking of a producer-shaped artifact (producer says hosted) is refused by the loader."""
    for name, data in platform_doc().items():
        (tmp_path / name).write_bytes(data)
    local_platform.mark_artifact(tmp_path, "local-20261210-1")
    marked = json.loads((tmp_path / PLATFORM_FILE).read_text())
    assert marked["evidence_class"] == "local_docker" and marked["producer_evidence_class"] == "hosted"
    assert marked["hosted_product_validation"] is False and marked["non_evidence"] is True
    files = {p.name: p.read_bytes() for p in tmp_path.iterdir()}
    with pytest.raises(SelectionError, match="platform_local_non_evidence"):
        _load(files)
    # Even if an attacker strips the sidecar and the body markers, the local class is not "hosted".
    stripped = {k: v for k, v in files.items() if k != local_evidence.MARKER_FILE}
    doc = json.loads(stripped[PLATFORM_FILE])
    for key in ("environment_class", "hosted_product_validation", "evidence_kind", "non_evidence"):
        doc.pop(key)
    stripped[PLATFORM_FILE] = json.dumps(doc).encode()
    with pytest.raises(SelectionError):
        _load(stripped)


def _report(**changes):
    value = {
        "target_sha": SHA,
        "release_decision": "assemble",
        "status": "pass",
        "results": [{"mandatory": True, "status": "pass"}],
    }
    value.update(changes)
    return value


def test_capability_gate_binding_rejects_local_evidence_but_accepts_the_clean_report():
    assert capability_gate_binding(_report(), SHA)["capabilities"] == 1
    for marker in ({"environment_class": "local_docker"}, {"hosted_product_validation": False}, {"non_evidence": True}):
        with pytest.raises(ValueError, match="local non-evidence"):
            capability_gate_binding(_report(**marker), SHA)
    with pytest.raises(ValueError, match="local non-evidence"):
        capability_gate_binding(_report(results=[{"mandatory": True, "status": "pass", "evidence_kind": "local"}]), SHA)


def test_release_authorization_rejects_local_evidence():
    validate(authorization(), repository="Jagadeeshck/DataObs", sha=SHA, tag="v0.2.0", run_id="42")
    document = authorization(supported_platform_evidence={"environment_class": "local_docker"})
    with pytest.raises(ValueError, match="local non-evidence"):
        validate(document, repository="Jagadeeshck/DataObs", sha=SHA, tag="v0.2.0", run_id="42")


def test_first_supported_platform_validators_reject_local_evidence():
    now = datetime(2026, 8, 12, tzinfo=timezone.utc)
    item = {"evidence_category": "hosted", "artifact_name": "r", "exact_sha": SHA, "status": "pass", "checksum": None}
    assert "hosted:LOCAL_NON_EVIDENCE" not in verify_evidence([item], SHA, now)
    local = {**item, "environment_class": "local_docker"}
    assert "hosted:LOCAL_NON_EVIDENCE" in verify_evidence([local], SHA, now)
    manifest = {
        "images": [{"tag": "t", "digest": DIGEST, "build_sha": SHA, "repository": "localhost:55055/x/api"}],
        "git_sha": SHA,
    }
    assert "LOCAL_NON_EVIDENCE" in verify_artifacts(manifest)
    assert "LOCAL_NON_EVIDENCE" in verify_artifacts({"git_sha": SHA, "images": []}, {"non_evidence": True})
    assert "LOCAL_NON_EVIDENCE" not in verify_artifacts({"git_sha": SHA, "images": []})


def test_cli_rejects_marked_files_and_directories(tmp_path):
    clean = tmp_path / "clean.json"
    clean.write_text(json.dumps({"status": "pass"}))
    assert local_evidence.main([str(clean)]) == 0
    marked = tmp_path / "out"
    local_platform.mark_artifact(marked, "local-x")
    assert local_evidence.main([str(marked)]) == 1
    assert local_evidence.main([str(marked / local_evidence.MARKER_FILE)]) == 1


LOCAL_MARKS = [
    {"environment_class": "local_docker"},
    {"evidence_class": "local_docker"},
    {"hosted_product_validation": False},
    {"evidence_kind": "local"},
    {"non_evidence": True},
    {"run_id": "local-20261210-1"},
    {"image": f"localhost:55055/dataobs-staging/api@{DIGEST}"},
]


@pytest.mark.parametrize("mark", LOCAL_MARKS, ids=lambda m: next(iter(m)))
def test_structurally_valid_authorization_is_rejected_by_content(mark):
    base = authorization()
    validate(base, repository="Jagadeeshck/DataObs", sha=SHA, tag="v0.2.0", run_id="42")  # structurally valid
    marked = {**base, "supported_platform_evidence": {"nested": [mark]}}
    with pytest.raises(ValueError, match="LOCAL_EVIDENCE"):
        validate(marked, repository="Jagadeeshck/DataObs", sha=SHA, tag="v0.2.0", run_id="42")


@pytest.mark.parametrize("mark", LOCAL_MARKS, ids=lambda m: next(iter(m)))
def test_structurally_valid_capability_report_is_rejected_by_content(mark):
    assert capability_gate_binding(_report(), SHA)["target_sha"] == SHA
    marked = _report(results=[{"mandatory": True, "status": "pass", "details": {"x": [mark]}}])
    with pytest.raises(ValueError, match="LOCAL_EVIDENCE"):
        capability_gate_binding(marked, SHA)


@pytest.mark.parametrize("mark", LOCAL_MARKS, ids=lambda m: next(iter(m)))
def test_structurally_valid_supported_platform_is_rejected_by_content(mark):
    assert _load(platform_doc())["status"] == "pass"
    with pytest.raises(SelectionError, match="platform_local_non_evidence"):
        _load(platform_doc(extra_local_mark=[mark]))

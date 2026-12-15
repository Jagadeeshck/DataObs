"""Non-dry certify consumes hosted supported-platform evidence for restart/smoke/upgrade/rollback, failing closed.

Fixtures are real S5 artifacts (tests/release/fixtures/s5_0eb9a727, test-only). S5 predates the restart and rollback
checks, so it must be rejected; a passing archive is built in memory by adding those checks to the real upgrade phase.
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import zipfile
from pathlib import Path

import pytest

from scripts.platform_certification.phases import build_phase
from scripts.release import platform_harness_evidence as harness
from scripts.release.local_evidence import MARKER_FILE
from scripts.release.select_producer_evidence import SelectionError

ROOT = Path(__file__).parents[2]
FIXTURE = ROOT / "tests/release/fixtures/s5_0eb9a727"
SHA = "0eb9a72744db43363db02e01e3878fd676cd326e"
RUN_ID = "49529074923"
REPO = "Jagadeeshck/DataObs"
RUN = {"id": int(RUN_ID)}
PHASES = ("install", "upgrade", "k8s", "browser", "restore-drill")


def _phase(name: str) -> dict:
    return json.loads((FIXTURE / f"phase-{name}.json").read_text())


def _augmented_upgrade() -> dict:
    """The real S5 upgrade phase plus the restart and rollback checks the updated upgrade_phase.sh records."""
    base = _phase("upgrade")
    names = [c["name"] for c in base["checks"]]
    for required in harness.UPGRADE_CHECKS["upgrade"]:
        if required not in names:
            base["checks"].append({"name": required, "state": "pass", "detail": ""})
    return build_phase(
        phase="upgrade",
        checks=base["checks"],
        started_at=base["started_at"],
        finished_at=base["finished_at"],
        target_sha=base["target_sha"],
        run_id=base["run_id"],
        run_attempt=base["run_attempt"],
        details=base["details"],
    )


def archive(*, upgrade=None, drop=(), tamper=None, extra_members=None, platform_changes=None) -> bytes:
    docs = {f"phase-{p}.json": _phase(p) for p in PHASES}
    docs["phase-upgrade.json"] = upgrade if upgrade is not None else _augmented_upgrade()
    for name in drop:
        docs.pop(name)
    members = {name: json.dumps(doc, indent=2).encode() for name, doc in docs.items()}
    platform = json.loads((FIXTURE / "supported-platform.json").read_text())
    platform["checksums"] = {name: hashlib.sha256(data).hexdigest() for name, data in members.items()}
    platform.update(platform_changes or {})
    members["supported-platform.json"] = json.dumps(platform).encode()
    members.update(extra_members or {})
    if tamper:
        members[tamper] = members[tamper] + b" "
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zf:
        for name, data in members.items():
            zf.writestr(name, data)
    return buffer.getvalue()


def derive(blob: bytes, sha: str = SHA, run=RUN):
    return harness.derive_reports(blob, repository=REPO, target_sha=sha, run=run)


def test_valid_hosted_evidence_derives_both_reports_bound_to_sha_and_run(tmp_path: Path) -> None:
    reports = derive(archive())
    assert set(reports) == {harness.SMOKE_FILE, harness.UPGRADE_FILE}
    for report in reports.values():
        assert report["status"] == "pass" and report["evidence_class"] == "hosted"
        assert report["producer_sha"] == SHA and report["source_workflow_run_id"] == RUN_ID
        assert report["redaction_status"] == "passed"
        assert all(report["phase_checksums"].values())
    assert (
        "helm rollback to the pre-upgrade revision succeeds"
        in reports[harness.UPGRADE_FILE]["required_checks"]["upgrade"]
    )
    assert "rolling restart of every workload completes" in reports[harness.UPGRADE_FILE]["required_checks"]["upgrade"]
    # The envelope assembler turns these files into passing deployment-smoke / upgrade-rollback categories.
    from scripts.release.assemble_certify_envelope import category_results

    for name, report in reports.items():
        (tmp_path / name).write_text(json.dumps(report))
    results = category_results(tmp_path)
    assert results["deployment-smoke"] == "pass" and results["upgrade-rollback"] == "pass"


def test_s5_evidence_without_restart_and_rollback_checks_is_rejected() -> None:
    """S5 ran the same-version upgrade only: it cannot honestly prove restart or rollback, so non-dry must fail."""
    with pytest.raises(SelectionError, match=r"check_missing:upgrade:rolling restart of every workload completes"):
        derive(archive(upgrade=_phase("upgrade")))


@pytest.mark.parametrize("phase", PHASES)
def test_missing_phase_is_rejected(phase: str) -> None:
    # The platform checksum map is rebuilt without the member, so the failure is the missing phase, not a checksum.
    with pytest.raises(SelectionError, match=f"phase_missing:{phase}"):
        derive(archive(drop=(f"phase-{phase}.json",)))


@pytest.mark.parametrize(
    ("phase", "check"),
    [
        ("upgrade", "helm rollback to the pre-upgrade revision succeeds"),
        ("upgrade", "running image digests unchanged after rollback"),
        ("install", "api readyz via service proxy"),
        ("k8s", "running image digests equal staged digests"),
        ("restore-drill", "reinstalled API is ready and migrations are ready on the restored data"),
    ],
)
@pytest.mark.parametrize("state", ["fail", "skip"])
def test_failed_or_skipped_required_check_is_rejected(phase: str, check: str, state: str) -> None:
    doc = _augmented_upgrade() if phase == "upgrade" else _phase(phase)
    checks = [{**c, "state": state} if c["name"] == check else c for c in doc["checks"]]
    rebuilt = build_phase(
        phase=phase,
        checks=checks,
        started_at=doc["started_at"],
        finished_at=doc["finished_at"],
        target_sha=doc["target_sha"],
        run_id=doc["run_id"],
        run_attempt=doc["run_attempt"],
        details=doc["details"],
    )
    docs = {"upgrade": rebuilt} if phase == "upgrade" else {}
    blob = archive(upgrade=docs.get("upgrade"), tamper=None)
    if phase != "upgrade":
        # Replace the phase member and re-bind the checksum the producer would have recorded.
        files = {}
        with zipfile.ZipFile(io.BytesIO(blob)) as zf:
            files = {n: zf.read(n) for n in zf.namelist()}
        files[f"phase-{phase}.json"] = json.dumps(rebuilt).encode()
        platform = json.loads(files["supported-platform.json"])
        platform["checksums"][f"phase-{phase}.json"] = hashlib.sha256(files[f"phase-{phase}.json"]).hexdigest()
        files["supported-platform.json"] = json.dumps(platform).encode()
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as zf:
            for n, data in files.items():
                zf.writestr(n, data)
        blob = out.getvalue()
    with pytest.raises(SelectionError, match=r"phase_not_an_executed_pass|check_not_pass|phase_invalid"):
        derive(blob)


def test_wrong_sha_wrong_run_local_and_tampered_evidence_are_rejected() -> None:
    other = "b" * 40
    with pytest.raises(SelectionError, match="platform_sha_mismatch"):
        derive(archive(), sha=other)
    with pytest.raises(SelectionError, match="platform_run_id_mismatch"):
        derive(archive(), run={"id": 1})
    with pytest.raises(SelectionError, match="platform_local_non_evidence"):
        derive(archive(extra_members={MARKER_FILE: b"{}"}))
    with pytest.raises(SelectionError, match="platform_checksum_mismatch"):
        derive(archive(tamper="phase-install.json"))
    with pytest.raises(SelectionError, match="platform_status_not_pass"):
        derive(archive(platform_changes={"status": "fail"}))
    with pytest.raises(SelectionError, match="platform_not_independently_verified"):
        derive(archive(platform_changes={"independently_verified": False}))
    with pytest.raises(SelectionError, match="platform_not_hosted_evidence|platform_local_non_evidence"):
        derive(archive(platform_changes={"evidence_class": "local_docker"}))


def test_phase_from_a_different_run_is_rejected() -> None:
    forged = _augmented_upgrade()
    forged = build_phase(
        phase="upgrade",
        checks=forged["checks"],
        started_at=forged["started_at"],
        finished_at=forged["finished_at"],
        target_sha=forged["target_sha"],
        run_id="1",
        run_attempt="1",
        details=forged["details"],
    )
    with pytest.raises(SelectionError, match="phase_run_id_mismatch:upgrade"):
        derive(archive(upgrade=forged))


def test_required_check_names_are_recorded_by_the_phase_scripts() -> None:
    """Every name the verifier demands is a literal check name emitted by the install/upgrade/k8s/browser scripts."""
    scripts = ROOT / "scripts/platform_certification"
    text = {p: (scripts / f"{p}_phase.sh").read_text() for p in ("install", "upgrade", "k8s")}
    text["browser"] = (scripts / "live_phase.sh").read_text() + (scripts / "live_checks.py").read_text()
    text["restore-drill"] = (scripts / "restore_drill.sh").read_text() + (scripts / "live_checks.py").read_text()
    text["k8s"] += (scripts / "k8s_report.py").read_text()
    for table in (harness.SMOKE_CHECKS, harness.UPGRADE_CHECKS):
        for phase, names in table.items():
            for name in names:
                literal = re.sub(
                    r"\b(api|console|quality-worker|pathway-worker|kafka-observer)\b", "${component}", name
                )
                haystack = text[phase]
                assert name in haystack or literal in haystack, (phase, name)


def test_real_fixture_phases_pass_their_own_schema() -> None:
    from scripts.platform_certification.phases import validate_phase

    for phase in PHASES:
        assert validate_phase(_phase(phase), phase=phase, target_sha=SHA) == []

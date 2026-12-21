from __future__ import annotations

import ast
import json
import re
import sys
from pathlib import Path

import pytest
import yaml

from scripts.platform_certification import supply_chain as sc

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github/workflows/team-0-first-supported-platform-release-v1.yml"
SHA = "a" * 40
DIGEST = "sha256:" + "b" * 64
IDENTITY = "https://github.com/o/r/.github/workflows/team-0-first-supported-platform-release-v1.yml@refs/heads/x"
CLEAN = {"Results": [{"Vulnerabilities": [{"Severity": "HIGH"}]}]}
CRITICAL = {"Results": [{"Vulnerabilities": [{"Severity": "CRITICAL"}]}]}


def record(component: str, *, report=CLEAN, sig=True, att=True) -> dict:
    return sc.build_record(component, f"r/{component}@{DIGEST}", DIGEST, b"sbom", report, sig, att)


def document(records: list[dict], chart_sig: str = "verified") -> dict:
    chart = {
        "image": f"r/charts/dataobs@{DIGEST}",
        "digest": DIGEST,
        "version": "1.0.0",
        "app_version": "1.0.0",
        "staging_tag": "run-1-1",
        "signature_verification": chart_sig,
    }
    return sc.build_document(
        records, sha=SHA, candidate_version="1.0.0-rc.1", run_id="1", run_attempt="1",
        signer_identity=IDENTITY, issuer="https://token.actions.githubusercontent.com", chart=chart,
    )  # fmt: skip


def all_records(**kwargs) -> list[dict]:
    return [record(c, **kwargs) for c in sc.REQUIRED_COMPONENTS]


def test_parse_digest_accepts_bare_and_helm_output():
    assert sc.parse_digest(DIGEST) == DIGEST
    assert sc.parse_digest(f"Pushed: x\nDigest: {DIGEST}\n") == DIGEST


@pytest.mark.parametrize("text", ["", "sha256:abc", f"Digest: {DIGEST}\nDigest: sha256:{'c' * 64}"])
def test_parse_digest_rejects_missing_short_or_ambiguous(text):
    with pytest.raises(ValueError):
        sc.parse_digest(text)


def test_image_reference_is_digest_pinned_and_validated():
    assert sc.image_reference("ghcr.io/o/s", "api", DIGEST) == f"ghcr.io/o/s/api@{DIGEST}"
    with pytest.raises(ValueError):
        sc.image_reference("ghcr.io/o/s", "api", "latest")


def test_critical_count_and_malformed_report_is_not_zero():
    assert sc.critical_count(CRITICAL) == 1
    assert sc.critical_count(CLEAN) == 0
    with pytest.raises(ValueError):
        sc.critical_count({})


def test_pass_document_requires_all_components_verified():
    doc = document(all_records())
    assert doc["status"] == "pass"
    assert sc.validate(doc, require_final_chart=True) == []


def test_unverified_signature_or_attestation_never_passes():
    assert document(all_records(sig=False))["status"] == "fail"
    assert document(all_records(att=False))["status"] == "fail"
    assert document(all_records(), chart_sig="failed")["status"] == "fail"


def test_critical_scan_and_missing_component_never_pass():
    assert document(all_records(report=CRITICAL))["status"] == "fail"
    assert document(all_records()[:-1])["status"] == "fail"


def test_hand_edited_pass_is_rejected_by_validate():
    doc = document(all_records(sig=False))
    doc["status"] = "pass"
    assert any("not scanned clean and verified" in e for e in sc.validate(doc))


def test_schema_rejects_bad_digest_unpinned_image_and_extra_keys():
    doc = document(all_records())
    doc["components"][0]["digest"] = "latest"
    doc["components"][1]["image"] = "r/x:tag"
    doc["components"][2]["extra"] = 1
    errors = sc.validate(doc)
    assert len(errors) >= 3


def test_cli_assemble_exits_nonzero_unless_pass(tmp_path):
    records = tmp_path / "records"
    records.mkdir()
    for rec in all_records(sig=False):
        (records / f"{rec['component']}.json").write_text(json.dumps(rec))
    out = tmp_path / "supply-chain.json"
    args = ["assemble", "--records-dir", str(records), "--sha", SHA, "--candidate-version", "1.0.0-rc.1"]
    args += ["--run-id", "1", "--run-attempt", "1", "--certificate-identity", IDENTITY, "--output", str(out)]
    assert sc.main(args) == 1
    assert json.loads(out.read_text())["status"] == "fail"


def test_producer_output_is_not_a_platform_pass():
    """supply-chain.json is not supported-platform.json; the selector contract stays unsatisfied by this stage."""
    doc = document(all_records())
    assert "evidence_class" not in doc and "independently_verified" not in doc


# --- workflow structure ---
def _wf() -> dict:
    return yaml.safe_load(WORKFLOW.read_text())


def test_workflow_has_no_evidence_reads_or_exit_placeholder():
    text = WORKFLOW.read_text()
    assert "evidence/" not in text.replace("image-evidence/", "").replace("supply-chain-evidence/", "")
    assert "exit 1 #" not in text and "decide" not in _wf()["jobs"]
    assert "first_supported_platform.py" not in text and "release-gates-v1" not in text


def test_workflow_dispatch_only_with_two_inputs_and_identity_checks_kept():
    wf = _wf()
    triggers = wf.get("on") or wf.get(True)
    assert list(triggers) == ["workflow_dispatch"]
    assert set(triggers["workflow_dispatch"]["inputs"]) == {"target_sha", "candidate_version"}
    steps = json.dumps(wf["jobs"]["identity"])
    for needle in (
        "git rev-parse HEAD", "current_terminal_migration.py", "check_migration_immutability.py", "check_release_metadata.py"
    ):  # fmt: skip
        assert needle in steps


def test_scan_runs_before_login_with_no_registry_privileges():
    jobs = _wf()["jobs"]
    scan = jobs["build-scan"]
    assert scan["permissions"] == {"contents": "read"}
    assert "docker/login-action" not in json.dumps(scan)
    crit = [s for s in scan["steps"] if s.get("name") == "Enforce vulnerability policy (all CRITICAL)"][0]
    assert crit["with"]["severity"] == "CRITICAL" and crit["with"]["exit-code"] == "1"
    assert "ignore-unfixed" not in crit["with"]
    gate = [s for s in scan["steps"] if s.get("name") == "Enforce vulnerability policy (fixable HIGH)"][0]
    assert gate["with"]["severity"] == "HIGH" and gate["with"]["exit-code"] == "1"
    assert gate["with"]["ignore-unfixed"] is True
    stage = jobs["build-stage-sign"]
    assert "build-scan" in stage["needs"]
    assert stage["environment"] == "release-candidate"
    assert stage["permissions"] == {"contents": "read", "packages": "write", "id-token": "write"}


def test_signature_verification_pins_workflow_identity_and_issuer():
    text = WORKFLOW.read_text()
    assert 'identity="https://github.com/${GITHUB_WORKFLOW_REF}"' in text
    assert 'issuer="https://token.actions.githubusercontent.com"' in text
    assert "--certificate-identity-regexp" not in text
    assert text.count('--certificate-identity "$identity"') >= 4


def test_cleanup_runs_for_unsuccessful_runs_only_with_run_scoped_selection():
    cleanup = _wf()["jobs"]["cleanup"]
    # A successful run's staged digests must survive for release.yml promotion; failed runs clean up after themselves.
    assert cleanup["if"] == "${{ always() && needs.emit.result != 'success' }}"
    assert "cleanup_staging_versions" in json.dumps(cleanup) and "RUN_TAG" in json.dumps(cleanup)
    assert "--run-start" in json.dumps(cleanup)


def test_matrix_matches_beta_candidate_images():
    beta = yaml.safe_load((ROOT / ".github/workflows/beta-1-release-candidate.yml").read_text())
    # monitor-runtime and scanner-worker are opt-in and outside the v1.0.0 supported set, so the beta candidate carries
    # two more images.
    expected = [
        m
        for m in beta["jobs"]["build-scan"]["strategy"]["matrix"]["include"]
        if m["component"] not in {"monitor-runtime", "scanner-worker"}
    ]
    actual = [
        {k: v for k, v in m.items() if k != "entry_module"}
        for m in _wf()["jobs"]["build-scan"]["strategy"]["matrix"]["include"]
    ]
    assert actual == expected
    assert tuple(m["component"] for m in expected) == sc.REQUIRED_COMPONENTS


def test_chart_revalidation_pins_the_supported_kubernetes_version():
    # The chart pins kubeVersion >=1.30.0 <1.31.0; without the flag current Helm renders for its own default
    # Kubernetes version and the revalidation step fails before authentication.
    lines = [line.strip() for line in WORKFLOW.read_text().splitlines()]
    helm_checks = [line for line in lines if line.startswith(("helm template ", "helm lint "))]
    assert len(helm_checks) >= 2
    assert all("--kube-version 1.30.0" in line for line in helm_checks), helm_checks
    # The production profile rejects placeholder digests, so the render needs the structural digest overlay, and
    # chart_assertions.sh imports yaml, so the job must install it before revalidating.
    steps = _wf()["jobs"]["build-stage-sign"]["steps"]
    names = [step.get("name") or step.get("run") or step.get("uses") for step in steps]
    revalidate = next(step["run"] for step in steps if step.get("name") == "Revalidate chart before authentication")
    pip = next(name for name in names if str(name).startswith("pip install") and "pyyaml" in str(name))
    assert names.index(pip) < names.index("Revalidate chart before authentication")
    assert "write_structural_digest_values.py --output /tmp/structural-digests.yaml" in revalidate
    assert "-f /tmp/structural-digests.yaml" in revalidate


def _third_party_imports(script: Path, seen: set[Path]) -> set[str]:
    """Top-level third-party modules a repo script needs, following shell scripts into the Python they call."""
    if script in seen or not script.is_file():
        return set()
    seen.add(script)
    text = script.read_text()
    found: set[str] = set()
    if script.suffix == ".py":
        for node in ast.walk(ast.parse(text)):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else []
            if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                names = [node.module]
            for name in names:
                top = name.split(".")[0]
                if not (ROOT / top).exists() and top not in sys.stdlib_module_names:
                    found.add(top)
    for ref in re.findall(r"scripts/[\w/.-]+\.(?:py|sh)", text):
        found |= _third_party_imports(ROOT / ref, seen)
    return found


def test_every_job_installs_the_python_dependencies_its_repo_scripts_import():
    pip_name = {"yaml": "pyyaml"}
    for job_name, job in _wf()["jobs"].items():
        installed: set[str] = set()
        for step in job.get("steps", []):
            run = step.get("run", "")
            pip = re.match(r"(?:python3? -m )?pip install (.+)", run.strip())
            if pip:
                installed |= {re.split(r"[<>=]", pkg.strip("'\""))[0].lower() for pkg in pip.group(1).split()}
                continue
            refs = re.findall(r"scripts/[\w/.-]+\.(?:py|sh)", run)
            refs += [m.replace(".", "/") + ".py" for m in re.findall(r"-m (scripts\.[\w.]+)", run)]
            needed: set[str] = set()
            for ref in refs:
                needed |= _third_party_imports(ROOT / ref, set())
            missing = {pip_name.get(m, m) for m in needed} - installed
            assert not missing, f"{job_name}/{step.get('name', run[:40])} needs {missing} installed first"


# --- SLSA provenance predicate ---
PROV_REF = "o/r/.github/workflows/team-0-first-supported-platform-release-v1.yml@refs/heads/x"
PROV = {"workflow_ref": PROV_REF, "repository": "o/r", "target_sha": SHA, "run_id": "7", "run_attempt": "1"}
PROV_EXPECT = {"builder_id": f"https://github.com/{PROV_REF}", "repository": "o/r", "target_sha": SHA}


def _statement(predicate, predicate_type=sc.SLSA_PREDICATE_TYPE) -> str:
    import base64

    payload = {"_type": "https://in-toto.io/Statement/v0.1", "predicateType": predicate_type, "predicate": predicate}
    return json.dumps({"payload": base64.b64encode(json.dumps(payload).encode()).decode()}) + "\n"


def test_valid_slsa_predicate_is_accepted():
    predicate = sc.provenance_predicate(**PROV, component="api")
    assert predicate["builder"]["id"] == f"https://github.com/{PROV_REF}"
    assert predicate["materials"] == [{"uri": "git+https://github.com/o/r", "digest": {"sha1": SHA}}]
    assert sc.provenance_errors(predicate, **PROV_EXPECT, component="api") == []
    assert sc.attested_provenance_errors(_statement(predicate), **PROV_EXPECT, component="api") == []


def test_missing_builder_or_wrong_material_digest_is_rejected():
    predicate = sc.provenance_predicate(**PROV, component="api")
    no_builder = {k: v for k, v in predicate.items() if k != "builder"}
    assert any("builder" in e for e in sc.provenance_errors(no_builder, **PROV_EXPECT, component="api"))
    wrong = json.loads(json.dumps(predicate))
    wrong["materials"][0]["digest"]["sha1"] = "f" * 40
    assert any("materials" in e for e in sc.provenance_errors(wrong, **PROV_EXPECT, component="api"))
    assert sc.attested_provenance_errors(_statement(wrong), **PROV_EXPECT, component="api")
    assert sc.attested_provenance_errors(_statement(predicate, "https://example/other"), **PROV_EXPECT, component="api")
    assert sc.attested_provenance_errors("", **PROV_EXPECT, component="api") == ["no attestation was returned"]


@pytest.mark.parametrize(
    "override",
    [{"target_sha": "abc"}, {"run_id": "x"}, {"repository": "other/r"}, {"workflow_ref": "o/r/evil.yml@refs/heads/x"}],
)
def test_predicate_inputs_are_validated(override):
    with pytest.raises(ValueError):
        sc.provenance_predicate(**{**PROV, **override}, component="api")


def test_workflow_builds_predicate_with_json_and_checks_the_attested_type():
    step = next(s["run"] for s in _wf()["jobs"]["build-stage-sign"]["steps"] if s.get("name", "").startswith("Push by"))
    assert 'printf \'{"target_sha"' not in step
    assert "supply_chain provenance" in step and '--workflow-ref "$GITHUB_WORKFLOW_REF"' in step
    assert step.count("--type slsaprovenance") == 2
    assert "| python -m scripts.platform_certification.supply_chain check-provenance" in step


@pytest.mark.parametrize(
    "candidate,final",
    [("1.0.2-rc.1", "1.0.2"), ("1.0.2-beta.3", "1.0.2"), ("10.20.30-rc.12", "10.20.30")],
)
def test_final_release_version_maps_candidates(candidate, final):
    assert sc.final_release_version(candidate) == final


@pytest.mark.parametrize(
    "bad", ["1.0.2", "1.0.2-rc", "1.0.2-rc.1-run123", "v1.0.2-rc.1", "1.0.2-alpha.1", "", "1.0-rc.1"]
)
def test_final_release_version_rejects_malformed(bad):
    with pytest.raises(ValueError):
        sc.final_release_version(bad)


@pytest.mark.parametrize(
    "key,value",
    [("version", "1.0.0-rc.1-run1"), ("app_version", "1.0.0-rc.1"), ("version", None), ("staging_tag", "")],
)
def test_chart_evidence_must_carry_final_metadata(key, value):
    doc = document(all_records())
    if value is None:
        del doc["chart"][key]
    else:
        doc["chart"][key] = value
    assert sc.validate(doc, require_final_chart=True)


def test_chart_with_a_malformed_candidate_is_reported_not_raised():
    doc = document(all_records())
    doc["candidate_version"] = "garbage"
    assert any("final version" in e for e in sc.validate(doc, require_final_chart=True))


def _package(tmp_path, version, app_version):
    import io
    import tarfile

    body = f'name: dataobs\nversion: {version}\nappVersion: "{app_version}"\n'.encode()
    path = tmp_path / "dataobs.tgz"
    info = tarfile.TarInfo("dataobs/Chart.yaml")
    info.size = len(body)
    with tarfile.open(path, "w:gz") as tar:
        tar.addfile(info, io.BytesIO(body))
    return path


def test_chart_package_errors(tmp_path):
    assert sc.chart_package_errors(_package(tmp_path, "1.0.2", "1.0.2"), "1.0.2") == []
    assert sc.chart_package_errors(_package(tmp_path, "1.0.2-rc.1-run9", "1.0.2"), "1.0.2")
    assert sc.chart_package_errors(_package(tmp_path, "1.0.2", "1.0.2-rc.1"), "1.0.2")
    assert sc.chart_package_errors(tmp_path / "missing.tgz", "1.0.2")


def test_chart_cli_record_and_check(tmp_path, capsys):
    out = tmp_path / "chart.json"
    args = ["chart-record", "--image", f"r/charts/dataobs@{DIGEST}", "--digest", DIGEST, "--staging-tag", "run-9-1"]
    assert (
        sc.main(args + ["--candidate-version", "1.0.2-rc.1", "--signature-verified", "true", "--output", str(out)]) == 0
    )
    assert json.loads(out.read_text()) == {
        "image": f"r/charts/dataobs@{DIGEST}",
        "digest": DIGEST,
        "version": "1.0.2",
        "app_version": "1.0.2",
        "staging_tag": "run-9-1",
        "signature_verification": "verified",
    }
    assert sc.main(["final-version", "--candidate-version", "1.0.2-rc.1"]) == 0
    assert capsys.readouterr().out.strip() == "1.0.2"
    assert sc.main(["final-version", "--candidate-version", "1.0.2"]) == 1
    package = _package(tmp_path, "1.0.2", "1.0.2")
    assert sc.main(["check-chart", "--package", str(package), "--candidate-version", "1.0.2-rc.1"]) == 0
    assert sc.main(["check-chart", "--package", str(package), "--candidate-version", "1.0.3-rc.1"]) == 1

import argparse
import json
import re
from pathlib import Path

import pytest

from scripts.certification import product_evidence_categories as cats
from scripts.certification.verify_product_evidence import EvidenceError, generate, verify

OIDC = cats.OIDC
JOB = cats.JOB


def junit(path: Path, cases):
    """cases: (classname, name, outcome) with outcome pass|fail|error|skip."""
    path.parent.mkdir(parents=True, exist_ok=True)
    body = ""
    for classname, name, outcome in cases:
        child = {"pass": "", "fail": "<failure/>", "error": "<error/>", "skip": "<skipped/>"}[outcome]
        body += f'<testcase classname="{classname}" name="{name}">{child}</testcase>'
    failures = sum(o == "fail" for *_, o in cases)
    errors = sum(o == "error" for *_, o in cases)
    skipped = sum(o == "skip" for *_, o in cases)
    path.write_text(
        f'<testsuite tests="{len(cases)}" failures="{failures}" errors="{errors}" skipped="{skipped}">{body}</testsuite>'
    )


def spec_cases(spec, outcome="pass"):
    return [(c, f, outcome) for c, f in spec["required"]]


def tenant_spec():
    return cats.CATEGORY_MAP["job-run-backend.yml"]["tenant-isolation"][0]


def test_tests_spec_pass_fail_skipped_and_missing(tmp_path):
    spec = tenant_spec()
    junit(tmp_path / "results/backend.xml", spec_cases(spec))
    assert cats.evaluate(tmp_path, spec) == "pass"
    cases = spec_cases(spec)
    cases[0] = (*cases[0][:2], "fail")
    junit(tmp_path / "results/backend.xml", cases)
    assert cats.evaluate(tmp_path, spec) == "fail"
    cases[0] = (*cases[0][:2], "skip")
    junit(tmp_path / "results/backend.xml", cases)
    assert cats.evaluate(tmp_path, spec) == "fail"
    junit(tmp_path / "results/backend.xml", spec_cases(spec)[1:])  # one required test never executed
    assert cats.evaluate(tmp_path, spec) == "not_run"
    (tmp_path / "results/backend.xml").unlink()
    assert cats.evaluate(tmp_path, spec) == "not_run"


def test_parametrised_cases_must_all_pass(tmp_path):
    spec = {"type": "tests", "file": "r.xml", "required": [(OIDC, "test_x")]}
    junit(tmp_path / "r.xml", [(OIDC, "test_x[a]", "pass"), (OIDC, "test_x[b]", "error")])
    assert cats.evaluate(tmp_path, spec) == "fail"


def test_step_exit_code(tmp_path):
    spec = cats.step("postgresql-live-integration")
    assert cats.evaluate(tmp_path, spec) == "not_run"
    (tmp_path / "status").mkdir()
    (tmp_path / "status/postgresql-live-integration.exit").write_text("0\n")
    assert cats.evaluate(tmp_path, spec) == "pass"
    (tmp_path / "status/postgresql-live-integration.exit").write_text("1\n")
    assert cats.evaluate(tmp_path, spec) == "fail"


def test_prefix_and_whole_file(tmp_path):
    junit(tmp_path / "q.xml", [("tests.monitoring.test_a", "t", "pass"), ("tests.other", "t", "fail")])
    assert cats.evaluate(tmp_path, cats.prefix("q.xml", "tests.monitoring.")) == "pass"
    assert cats.evaluate(tmp_path, cats.prefix("q.xml", "tests.absent.")) == "fail"
    assert cats.evaluate(tmp_path, cats.whole("q.xml")) == "fail"


def test_browser_and_accessibility_titles(tmp_path):
    titles = cats.QUALITY_JOURNEYS
    junit(tmp_path / "b.xml", [("[chromium] › spec", f"suite {t}", "pass") for t in titles])
    assert cats.evaluate(tmp_path, cats.journeys("b.xml", titles)) == "pass"
    assert cats.evaluate(tmp_path, cats.axe_journeys("b.xml", titles)) == "pass"
    junit(tmp_path / "b.xml", [("[chromium] › spec", f"suite {t}", "pass") for t in titles[1:]])
    assert cats.evaluate(tmp_path, cats.journeys("b.xml", titles)) == "not_run"
    assert cats.evaluate(tmp_path, cats.axe_journeys("b.xml", titles)) == "not_run"  # the axe journey did not run


def test_axe_journeys_exist_in_console_spec_for_both_workflows():
    scanned = cats.axe_titles()
    assert cats.QUALITY_JOURNEYS[0] in scanned
    assert cats.LINEAGE_JOURNEYS[0] in scanned


@pytest.mark.parametrize(
    "workflow,journeys",
    [("data-quality-console-v1.yml", cats.QUALITY_JOURNEYS), ("lineage-analysis-console.yml", cats.LINEAGE_JOURNEYS)],
)
def test_mapped_journeys_match_workflow_playwright_grep(workflow, journeys):
    text = (cats.ROOT / ".github/workflows" / workflow).read_text()
    grep = re.search(r'--grep "([^"]+)"', text).group(1)
    assert set(grep.split("|")) == set(journeys)


def test_unmapped_workflow_derives_nothing(tmp_path):
    assert cats.derive("unknown.yml", tmp_path) == {}


MANIFEST_REQUIRED = {
    "job-run-backend.yml": {"openlineage", "ordering", "tenant-isolation"},
    "data-quality-monitoring.yml": {"integration", "quality", "security"},
    "data-quality-console-v1.yml": {"quality", "browser", "accessibility"},
    "lineage-analysis-console.yml": {"lineage", "browser", "accessibility"},
    "stream-observer-backend.yml": {"kafka", "integration", "security"},
}


@pytest.mark.parametrize("workflow,required", MANIFEST_REQUIRED.items())
def test_every_manifest_category_has_a_mapping(workflow, required):
    assert required <= set(cats.CATEGORY_MAP[workflow])


def test_manifest_categories_match_this_table():
    import yaml

    manifest = yaml.safe_load((cats.ROOT / "docs/release/beta-1-certification-manifest.yaml").read_text())
    entries = manifest.get("capabilities", manifest) if isinstance(manifest, dict) else manifest
    for entry in entries:
        if entry.get("workflow") in MANIFEST_REQUIRED:
            assert set(entry["required_test_categories"]) == MANIFEST_REQUIRED[entry["workflow"]]


def args_for(path, workflow="job-run-backend.yml"):
    return argparse.Namespace(
        directory=str(path),
        repository="Jagadeeshck/DataObs",
        workflow=workflow,
        run_id="42",
        job_id="99",
        event="pull_request",
        elasticsearch_version="9.5.7",
        python_version="3.12.1",
        node_version="na",
        required_suite=["security", "tenant"],
        expected_sha=None,
    )


def passing_backend(path):
    needed = {}
    for specs in cats.CATEGORY_MAP["job-run-backend.yml"].values():
        for spec in specs:
            for case in spec_cases(spec):
                needed[case[:2]] = case
    junit(path / "results/backend.xml", list(needed.values()))


def test_generate_derives_summaries_and_verify_accepts(tmp_path):
    passing_backend(tmp_path)
    args = args_for(tmp_path)
    generate(args)
    envelope = json.loads((tmp_path / "evidence.json").read_text())
    summaries = {i["category"]: i["status"] for i in envelope["test_summaries"]}
    assert summaries["tenant-isolation"] == "pass" and set(summaries) == set(cats.CATEGORY_MAP["job-run-backend.yml"])
    assert envelope["status"] == "pass"
    verify(args)


def test_missing_tenant_test_is_not_pass_and_fails_envelope_and_verify(tmp_path):
    passing_backend(tmp_path)
    xml = (tmp_path / "results/backend.xml").read_text().replace("test_identity_is_tenant_scoped", "renamed")
    (tmp_path / "results/backend.xml").write_text(xml)
    args = args_for(tmp_path)
    generate(args)
    envelope = json.loads((tmp_path / "evidence.json").read_text())
    assert {i["category"]: i["status"] for i in envelope["test_summaries"]}["tenant-isolation"] == "not_run"
    assert envelope["status"] == "fail"
    with pytest.raises(EvidenceError, match="not pass"):
        verify(args)


def test_verify_rejects_forged_category_status(tmp_path):
    passing_backend(tmp_path)
    xml = (tmp_path / "results/backend.xml").read_text().replace("test_identity_is_tenant_scoped", "renamed")
    (tmp_path / "results/backend.xml").write_text(xml)
    args = args_for(tmp_path)
    generate(args)
    path = tmp_path / "evidence.json"
    envelope = json.loads(path.read_text())
    for item in envelope["test_summaries"]:
        item["status"] = "pass"
    path.write_text(json.dumps(envelope))
    with pytest.raises(EvidenceError, match="do not match"):
        verify(args)


def test_data_quality_integration_requires_recorded_step_exit(tmp_path):
    q = cats.CATEGORY_MAP["data-quality-monitoring.yml"]
    cases = [("tests.monitoring.test_a", "t", "pass")]
    for spec in q["tenant-isolation"] + q["rbac"] + q["security"]:
        cases += spec_cases(spec)
    junit(tmp_path / "results/quality.xml", cases)
    assert cats.derive("data-quality-monitoring.yml", tmp_path)["integration"] == "not_run"
    (tmp_path / "status").mkdir()
    (tmp_path / "status/postgresql-live-integration.exit").write_text("0\n")
    derived = cats.derive("data-quality-monitoring.yml", tmp_path)
    assert derived["integration"] == "pass" and set(derived.values()) == {"pass"}

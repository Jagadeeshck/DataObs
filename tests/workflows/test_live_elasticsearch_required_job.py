"""The live Elasticsearch job is mandatory, uses the pinned image, and cannot pass on skipped or missing tests."""

from __future__ import annotations

import pathlib
import subprocess
import sys

import pytest
import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]
GUARD = ROOT / "scripts/ci/assert_junit_no_skips.py"
JOB = "live-elasticsearch-tests"


def _junit(tmp_path, body, attrs='tests="2" skipped="0" failures="0" errors="0"'):
    path = tmp_path / "junit.xml"
    path.write_text(f'<testsuites><testsuite name="pytest" {attrs}>{body}</testsuite></testsuites>')
    return path


def _run(path, *extra):
    return subprocess.run([sys.executable, str(GUARD), str(path), *extra], capture_output=True, text=True)


def test_guard_accepts_only_fully_executed_reports(tmp_path):
    case = '<testcase classname="t" name="a"/><testcase classname="t" name="b"/>'
    assert _run(_junit(tmp_path, case), "--min-tests", "2").returncode == 0


@pytest.mark.parametrize(
    "body, attrs, extra",
    [
        ("", 'tests="0" skipped="0" failures="0" errors="0"', ()),
        (
            '<testcase classname="t" name="a"><skipped message="x"/></testcase>',
            'tests="1" skipped="1" failures="0" errors="0"',
            (),
        ),
        (
            '<testcase classname="t" name="a"><failure message="x"/></testcase>',
            'tests="1" skipped="0" failures="1" errors="0"',
            (),
        ),
        ('<testcase classname="t" name="a"/>', 'tests="1" skipped="0" failures="0" errors="0"', ("--min-tests", "6")),
    ],
)
def test_guard_rejects_zero_skipped_failed_or_too_few_tests(tmp_path, body, attrs, extra):
    assert _run(_junit(tmp_path, body, attrs), *extra).returncode == 1


def test_guard_rejects_missing_report(tmp_path):
    assert _run(tmp_path / "absent.xml").returncode == 1


def test_live_job_is_wired_with_pinned_elasticsearch_and_the_skip_guard():
    job = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text())["jobs"][JOB]
    assert job["name"] == "Live Elasticsearch tests"
    assert "if" not in job and not job.get("continue-on-error")
    assert job["services"]["elasticsearch"]["image"] == "docker.elastic.co/elasticsearch/elasticsearch:9.5.7"
    steps = {step.get("name"): step for step in job["steps"]}
    run = steps["Run live Elasticsearch tests"]
    assert run["env"]["DATAOBS_OL_ES_URL"] == "http://localhost:9200"
    assert run["env"]["RUN_INTEGRATION_TESTS"] == "1"
    assert "tests/integration/test_openlineage_ingest_live.py" in run["run"]
    assert "--junitxml" in run["run"]
    assert "assert_junit_no_skips.py" in steps["Fail on skipped or missing live tests"]["run"]
    assert "if" not in steps["Fail on skipped or missing live tests"]
    assert "ELASTICSEARCH_PASSWORD" not in yaml.safe_dump(job)


def test_live_job_gates_the_team_0_evidence_job():
    gate = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text())["jobs"]["team0-gate0-evidence"]
    assert JOB in gate["needs"]

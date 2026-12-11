"""Local CI executor: expression semantics and full ci.yml coverage (no Docker needed)."""

import importlib.util
import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("local_ci", ROOT / "scripts/ci/local_ci.py")
local_ci = importlib.util.module_from_spec(spec)
spec.loader.exec_module(local_ci)

CTX = {
    "github": {"sha": "abc", "event_name": "pull_request"},
    "inputs": {},
    "steps": {"docs-base": {"outputs": {"base": "def"}}},
    "needs": {"a": {"result": "success"}, "b": {"result": "failure"}},
    "env": {},
    "runner": {},
}
OK = {"failed": False}
FAILED = {"failed": True}


@pytest.mark.parametrize(
    "expr, expected",
    [
        ("github.sha", "abc"),
        ("steps.docs-base.outputs.base", "def"),
        ("needs.b.result", "failure"),
        ("github.event_name != 'workflow_dispatch' || inputs.certification_scope == 'all'", True),
        ("github.event_name == 'workflow_dispatch' && inputs.certification_scope || 'all'", "all"),
        ("github.event_name == 'PULL_REQUEST'", True),  # GitHub string comparison is case-insensitive
        ("inputs.missing", None),
    ],
)
def test_expression_values(expr, expected):
    assert local_ci.Expr(expr, CTX, OK).evaluate() == expected


def test_implicit_success_and_status_functions():
    assert local_ci.condition(None, CTX, OK) is True
    assert local_ci.condition(None, CTX, FAILED) is False
    assert local_ci.condition("${{ github.sha == 'abc' }}", CTX, FAILED) is False  # implicit success()
    assert local_ci.condition("always()", CTX, FAILED) is True
    assert local_ci.condition("failure()", CTX, FAILED) is True
    assert local_ci.condition(True, CTX, OK) is True


@pytest.mark.parametrize("expr", ["secrets.TOKEN", "matrix.python", "hashFiles('x')", "a < b"])
def test_unmodelled_features_fail_closed(expr):
    with pytest.raises(local_ci.Unsupported):
        local_ci.Expr(expr, CTX, OK).evaluate()


def test_github_output_parsing_supports_heredoc():
    assert local_ci._parse_kv("base=abc\nbody<<EOF\nline1\nline2\nEOF\n") == {"base": "abc", "body": "line1\nline2"}


def test_every_ci_yml_job_step_and_expression_is_modelled():
    workflow = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text())
    handled = {
        "actions/checkout", "actions/setup-python", "actions/setup-node", "pnpm/action-setup", "azure/setup-helm",
        "hashicorp/setup-terraform", "docker/setup-buildx-action", "aquasecurity/trivy-action",
        "raven-actions/actionlint", "actions/upload-artifact", "actions/download-artifact",
    }  # fmt: skip
    for job_id, job in workflow["jobs"].items():
        assert not set(job) - local_ci.JOB_KEYS, job_id
        for step in job.get("steps", []):
            assert not set(step) - local_ci.STEP_KEYS, (job_id, step.get("name"))
            if "uses" in step:
                assert step["uses"].split("@")[0] in handled, (job_id, step["uses"])
        for expr in re.findall(r"\$\{\{(.*?)\}\}", yaml.safe_dump(job), flags=re.S):
            local_ci.Expr(expr, CTX, OK).evaluate()  # raises Unsupported if not modelled


@pytest.mark.parametrize(
    "actual, wanted, ok",
    [
        ("v24.15.0", "24.15.0", True),
        ("v24.15.0", "24", True),
        ("v22.23.5", "22", True),
        ("v22.23.5", "22.23.5", True),
        ("v24.15.0", "22", False),
        ("v22.23.5", "24.15.0", False),
        ("v22.23.5", "2", False),
        ("v22.23.5", "", False),
    ],
)
def test_node_version_matches(actual, wanted, ok):
    assert local_ci.node_version_matches(actual, wanted) is ok


def test_job_outputs_are_modelled_and_rendered_from_step_outputs():
    assert "outputs" in local_ci.JOB_KEYS
    ctx = {**CTX, "steps": {"identity": {"outputs": {"sha": "abc123"}}}}
    assert local_ci.render("${{ steps.identity.outputs.sha }}", ctx, OK) == "abc123"


def _job_with(defaults_job, defaults_workflow=None):
    job = local_ci.Job.__new__(local_ci.Job)
    job.spec = {"defaults": defaults_job} if defaults_job is not None else {}
    job.run = type("R", (), {"workflow": {"defaults": defaults_workflow} if defaults_workflow else {}})()
    return job


def test_defaults_run_working_directory_job_overrides_workflow():
    assert _job_with(None).default_working_directory() == "."
    assert _job_with(None, {"run": {"working-directory": "a"}}).default_working_directory() == "a"
    assert (
        _job_with({"run": {"working-directory": "ui"}}, {"run": {"working-directory": "a"}}).default_working_directory()
        == "ui"
    )


def test_unmodelled_defaults_fail_closed():
    with pytest.raises(local_ci.Unsupported):
        _job_with({"run": {"shell": "sh"}}).default_working_directory()


def test_job_env_expressions_are_rendered():
    job = local_ci.Job.__new__(local_ci.Job)
    job.id, job.steps_ctx, job.status = "validate", {}, {"failed": False}
    job.spec = {
        "env": {
            "CERT_SHA": "${{ github.event_name == 'pull_request' && github.event.pull_request.head.sha || github.sha }}",
            "COPY": "${{ env.WF }}",
        }
    }
    pr_ctx = {**CTX, "github": {**CTX["github"], "event": {"pull_request": {"head": {"sha": "head1"}}}}}
    job.run = type("R", (), {"workflow": {"env": {"WF": "w"}}, "context": lambda self, *_: pr_ctx})()
    assert job.declared_env() == {"WF": "w", "CERT_SHA": "head1", "COPY": "w"}


def test_shell_bash_runs_with_pipefail_like_github():
    assert local_ci.shell_command(None, "s.sh") == ["bash", "-e", "s.sh"]
    assert local_ci.shell_command("bash", "s.sh") == ["bash", "--noprofile", "--norc", "-eo", "pipefail", "s.sh"]


@pytest.mark.parametrize("shell", ["sh", "pwsh", "python", "bash {0}", ""])
def test_other_shells_fail_closed(shell):
    with pytest.raises(local_ci.Unsupported):
        local_ci.shell_command(shell, "s.sh")


def test_shell_bash_step_fails_on_pipeline_failure(tmp_path):
    import subprocess

    script = tmp_path / "s.sh"
    script.write_text("false | tee /dev/null\necho reached\n")
    plain = subprocess.run(local_ci.shell_command(None, str(script)), capture_output=True, text=True)
    piped = subprocess.run(local_ci.shell_command("bash", str(script)), capture_output=True, text=True)
    assert plain.returncode == 0 and "reached" in plain.stdout
    assert piped.returncode != 0 and "reached" not in piped.stdout

"""Local CI executor: expression semantics and full ci.yml coverage (no Docker needed)."""

import importlib.util
import json
import re
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("local_ci", ROOT / "scripts/ci/local_ci.py")
local_ci = importlib.util.module_from_spec(spec)
spec.loader.exec_module(local_ci)
sys.modules.setdefault("local_ci", local_ci)

CTX = {
    "github": {"sha": "abc", "event_name": "pull_request"},
    "inputs": {},
    "steps": {"docs-base": {"outputs": {"base": "def"}}},
    "needs": {"a": {"result": "success"}, "b": {"result": "failure"}},
    "env": {},
    "runner": {},
    "matrix": {"python": "3.12", "n": 2},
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
        ("format('A={0};B={1}', github.sha, true)", "A=abc;B=true"),
        ("format('{{x}}{0}', inputs.missing)", "{x}"),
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


@pytest.mark.parametrize("expr", ["secrets.TOKEN", "hashFiles('x')", "a < b", "nosuchfn(1)"])
def test_unmodelled_features_fail_closed(expr):
    with pytest.raises(local_ci.Unsupported):
        local_ci.Expr(expr, CTX, OK).evaluate()


def test_github_output_parsing_supports_heredoc():
    assert local_ci._parse_kv("base=abc\nbody<<EOF\nline1\nline2\nEOF\n") == {"base": "abc", "body": "line1\nline2"}


def test_every_ci_yml_job_step_and_expression_is_modelled():
    workflow = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text())
    handled = local_ci.MODELLED_ACTIONS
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
    job.key, job.matrix = "validate", None
    job.spec = {
        "env": {
            "CERT_SHA": "${{ github.event_name == 'pull_request' && github.event.pull_request.head.sha || github.sha }}",
            "COPY": "${{ env.WF }}",
        }
    }
    pr_ctx = {**CTX, "github": {**CTX["github"], "event": {"pull_request": {"head": {"sha": "head1"}}}}}
    job.run = type("R", (), {"workflow": {"env": {"WF": "w"}}, "context": lambda self, *_: pr_ctx})()
    assert job.declared_env() == {"WF": "w", "CERT_SHA": "head1", "COPY": "w"}


# ----------------------------------------------------------------- full-coverage additions
def _load(name):
    module_spec = importlib.util.spec_from_file_location(name, ROOT / f"scripts/ci/{name}.py")
    module = importlib.util.module_from_spec(module_spec)
    sys.modules[name] = module
    module_spec.loader.exec_module(module)
    return module


coverage = _load("local_ci_coverage")
local_ci_all = _load("local_ci_all")
CTX_FULL = {**CTX, "inputs": {"run-playwright": True, "off": False, "d": "x"}}


def test_hosted_only_classification_is_explicit_and_blocks_nothing_else():
    report = coverage.classify()
    assert report["blocked"] == {}
    assert set(report["hosted_only"]) == {"release.yml", "team-0-upgrade-certification-v1.yml"}
    # The supported-platform workflow is modelled only by --local-platform; classified explicitly, never blocked.
    assert set(report["local_platform_only"]) == {"team-0-first-supported-platform-release-v1.yml"}
    assert all(report["local_platform_only"].values())
    assert all(report["hosted_only"].values())
    # Release-candidate workflows: certification jobs run locally, publishing jobs never do.
    partial = report["partially_hosted_only"]
    assert set(partial["beta-1-release-candidate.yml"]) == {"build-scan", "assemble-candidate", "publish"}
    assert set(partial["team-0-release-candidate.yml"]) == {"publish-sign-verify"}
    # certify no longer reads repository secrets (it consumes hosted platform evidence with github.token).
    assert report["runnable_with_missing_secrets"] == []


def test_main_refuses_hosted_only_workflow_without_docker(monkeypatch, capsys):
    def boom(*_a, **_k):
        raise AssertionError("Docker must not be touched")

    monkeypatch.setattr(local_ci, "preflight", boom)
    monkeypatch.setattr(sys, "argv", ["local_ci.py", "--workflow", ".github/workflows/release.yml"])
    assert local_ci.main() == 2
    assert "hosted-only" in capsys.readouterr().out


@pytest.mark.parametrize("action", sorted(local_ci.HOSTED_ONLY_ACTIONS))
def test_hosted_only_actions_are_refused(action, tmp_path):
    job = local_ci.Job.__new__(local_ci.Job)
    with pytest.raises(local_ci.Unsupported, match="hosted-only action"):
        job.action({"uses": f"{action}@v1"}, CTX, {}, tmp_path, tmp_path, tmp_path)


def test_secrets_context_stays_unmodelled():
    assert "secrets" not in local_ci.CONTEXTS
    with pytest.raises(local_ci.Unsupported):
        local_ci.Expr("secrets.X", CTX, OK).evaluate()


def test_from_json_and_matrix_expressions():
    assert local_ci.Expr("fromJSON('[1, 2]')", CTX, OK).evaluate() == [1, 2]
    assert local_ci.Expr("fromJSON(inputs.missing)", CTX, OK).evaluate() is None
    assert local_ci.Expr("matrix.python", CTX, OK).evaluate() == "3.12"
    with pytest.raises(local_ci.Unsupported):
        local_ci.Expr("fromJSON('{')", CTX, OK).evaluate()


def test_input_expressions_used_by_reusable_workflows():
    assert local_ci.render("${{ inputs.run-playwright && 'pass' || 'not_run' }}", CTX_FULL, OK) == "pass"
    assert local_ci.render("${{ inputs.off && 'pass' || 'not_run' }}", CTX_FULL, OK) == "not_run"
    assert local_ci.condition("${{ !inputs.off }}", CTX_FULL, OK) is True


def test_expand_matrix_product_include_exclude_and_fromjson():
    expand = local_ci.expand_matrix
    assert expand({"matrix": {"python": ["3.11", "3.12"]}}, CTX, OK) == [{"python": "3.11"}, {"python": "3.12"}]
    product = expand({"matrix": {"a": [1, 2], "b": ["x", "y"], "exclude": [{"a": 1, "b": "y"}]}}, CTX, OK)
    assert product == [{"a": 1, "b": "x"}, {"a": 2, "b": "x"}, {"a": 2, "b": "y"}]
    extended = expand({"matrix": {"a": [1, 2], "include": [{"a": 2, "extra": "e"}, {"a": 3}]}}, CTX, OK)
    assert extended == [{"a": 1}, {"a": 2, "extra": "e"}, {"a": 3}]
    assert expand({"matrix": "${{ fromJSON('{\"a\": [1]}') }}", "fail-fast": False, "max-parallel": 1}, CTX, OK) == [
        {"a": 1}
    ]
    with pytest.raises(local_ci.Unsupported):
        expand({"matrix": {"a": [1]}, "timeout": 1}, CTX, OK)
    with pytest.raises(local_ci.Unsupported):
        expand({"matrix": {"a": [1], "exclude": [{"a": 1}]}}, CTX, OK)


def _run_for(tmp_path, workflow=None, event="workflow_dispatch", inputs=()):
    run = local_ci.Run.__new__(local_ci.Run)
    run.args = type("A", (), {"input": list(inputs)})()
    run.workflow, run.event_name, run.dir = workflow or {}, event, tmp_path
    run.sha = run.base = "abc"
    run.numeric_run_id, run.results, run.call_inputs, run.prefix = "1", {}, None, ""
    run.event_path = tmp_path / "e.json"
    return run


def test_job_keys_are_unique_per_matrix_instance_and_prefix(tmp_path):
    ws = {"a": {"strategy": {}}}
    run = _run_for(tmp_path, {"jobs": ws})
    c1 = run.context("a", {}, "a-m0", {"python": "3.11"})
    c2 = run.context("a", {}, "a-m1", {"python": "3.12"})
    assert c1["github"]["workspace"] != c2["github"]["workspace"]
    assert c2["matrix"] == {"python": "3.12"}
    assert c1["runner"]["temp"].endswith("a-m0")


def test_workflow_dispatch_inputs_apply_declared_defaults(tmp_path):
    wf = {True: {"workflow_dispatch": {"inputs": {"a": {"default": "x"}, "b": {"default": True}}}}, "jobs": {}}
    run = _run_for(tmp_path, wf, inputs=[("a", "y")])
    assert run.dispatch_inputs() == {"a": "y", "b": True}
    assert _run_for(tmp_path, wf, event="pull_request").dispatch_inputs() == {}


def _called(file_name):
    return yaml.safe_load((ROOT / ".github/workflows" / file_name).read_text())


def test_reusable_inputs_resolve_defaults_overrides_and_reject_unknown(tmp_path):
    callee = _called("reusable-console-validation.yml")
    declared = local_ci.workflow_on(callee)["workflow_call"]["inputs"]
    spec = {"uses": "./.github/workflows/reusable-console-validation.yml", "with": {"run-playwright": False}}
    inputs = local_ci.resolve_call_inputs(callee, spec, CTX, OK)
    assert set(inputs) == set(declared)
    assert inputs["run-playwright"] is False
    assert isinstance(inputs["timeout-minutes"], (int, float))
    with pytest.raises(local_ci.Unsupported, match="not declared"):
        local_ci.resolve_call_inputs(callee, {**spec, "with": {"nope": 1}}, CTX, OK)
    with pytest.raises(local_ci.Unsupported):
        local_ci.resolve_call_inputs(callee, {**spec, "strategy": {}}, CTX, OK)
    with pytest.raises(local_ci.Unsupported):
        local_ci.resolve_call_inputs(callee, {**spec, "secrets": {"T": "${{ secrets.T }}"}}, CTX, OK)
    backend = _called("reusable-backend-validation.yml")
    backend_spec = {"uses": "./.github/workflows/reusable-backend-validation.yml", "secrets": "inherit"}
    assert local_ci.resolve_call_inputs(backend, backend_spec, CTX, OK)["requires-elasticsearch"] is not None


def test_reusable_callee_outputs_and_remote_uses_fail_closed(tmp_path):
    callee = {True: {"workflow_call": {"outputs": {"x": {"value": "1"}}}}, "jobs": {}}
    with pytest.raises(local_ci.Unsupported, match="outputs"):
        local_ci.resolve_call_inputs(callee, {"uses": "./.github/workflows/x.yml"}, CTX, OK)
    run = _run_for(tmp_path)
    with pytest.raises(local_ci.Unsupported, match="local reusable"):
        local_ci.run_called_workflow(run, "j", {"uses": "owner/repo/.github/workflows/x.yml@v1"}, {}, "")


def test_environment_job_fails_closed_on_secrets_and_allows_plain(tmp_path):
    job = local_ci.Job.__new__(local_ci.Job)
    job.id, job.key, job.matrix, job.steps_ctx, job.status = "j", "j", None, {}, OK
    job.run = type("R", (), {"context": lambda self, *_: CTX})()
    logged = []
    job.emit = logged.append
    job.spec = {"environment": "release-candidate", "steps": [{"run": "echo ${{ inputs.x }}"}]}
    job.check_environment()
    assert "no local meaning" in logged[0]
    job.spec = {"environment": {"name": "x"}, "steps": [{"run": "echo ${{ secrets.TOKEN }}"}]}
    with pytest.raises(local_ci.Unsupported, match="secrets"):
        job.check_environment()
    assert local_ci.secret_references({"run": "cat secrets.yaml"}) == []


def test_services_with_empty_image_are_skipped():
    job = local_ci.Job.__new__(local_ci.Job)
    job.id, job.key, job.matrix, job.steps_ctx, job.status = "j", "j", None, {}, OK
    job.run = type("R", (), {"context": lambda self, *_: {**CTX, "inputs": {"es": False}}})()
    job.container, job.services, job.emit = "c", [], lambda _t: None
    job.spec = {"services": {"es": {"image": "${{ inputs.es && 'elasticsearch:9' || '' }}"}}}
    job.start_services()  # would call docker if the service were not skipped
    assert job.services == []


def test_kind_and_sbom_command_builders():
    assert local_ci.kind_create_command({}) == ["kind", "create", "cluster", "--name", "chart-testing", "--wait", "60s"]
    assert local_ci.kind_create_command({"cluster_name": "c", "node_image": "n", "config": "k.yaml", "wait": "5m"}) == [
        "kind", "create", "cluster", "--name", "c", "--image", "n", "--config", "k.yaml", "--wait", "5m",
    ]  # fmt: skip
    assert local_ci.sbom_command({"image": "i:1", "format": "cyclonedx-json", "output-file": "o.json"}) == [
        "syft", "i:1", "-o", "cyclonedx-json=o.json",
    ]  # fmt: skip
    assert local_ci.sbom_command({"path": "app"}) == ["syft", "dir:app", "-o", "spdx-json"]
    with pytest.raises(local_ci.Unsupported):
        local_ci.sbom_command({"image": "i", "registry": "x"})


def test_runner_image_pythons_and_pnpm_constant_match_dockerfile():
    dockerfile = (ROOT / "scripts/ci/local-runner/Dockerfile").read_text()
    assert f"ARG PNPM_VERSION={local_ci.PNPM_IMAGE_VERSION}" in dockerfile
    assert all(version in dockerfile for version in local_ci.PYTHON_VERSIONS)
    assert "ARG KIND_VERSION=v0.27.0" in dockerfile


def test_run_all_helpers(tmp_path):
    pr = {True: {"pull_request": None, "workflow_dispatch": None}}
    assert local_ci_all.choose_event(pr) == "pull_request"
    assert local_ci_all.choose_event({True: ["push", "workflow_dispatch"]}) == "push"
    assert local_ci_all.choose_event({True: {"workflow_dispatch": None}}) == "workflow_dispatch"
    assert local_ci_all.classify("release.yml", pr) == "hosted-only"
    assert local_ci_all.classify("x.yml", {True: {"workflow_call": None}}) == "callee-only"
    assert local_ci_all.classify("x.yml", pr) == "runnable"
    wf = {True: {"workflow_dispatch": {"inputs": {
        "target_sha": {"required": True}, "scope": {"default": "all"}, "need": {"required": True},
    }}}}  # fmt: skip
    values, missing = local_ci_all.dispatch_inputs(wf, "sha1", {})
    assert values == {"scope": "all", "target_sha": "sha1"} and missing == ["need"]
    values, missing = local_ci_all.dispatch_inputs(wf, "sha1", {"need": "v", "scope": "one"})
    assert values["scope"] == "one" and missing == []
    assert json.dumps(local_ci_all.NOTE)


def test_secrets_fail_closed_unless_explicitly_blanked():
    ctx = {"github": {}, "inputs": {}, "steps": {}, "needs": {}, "env": {}, "runner": {}, "job": {}, "matrix": {}}
    with pytest.raises(local_ci.Unsupported):
        local_ci.Expr("secrets.DATAOBS_SMOKE_VALUES", ctx, {"failed": False}).evaluate()
    assert local_ci.Expr("secrets.DATAOBS_SMOKE_VALUES", {**ctx, "secrets": {}}, {"failed": False}).evaluate() is None


def test_release_candidate_publish_jobs_are_hosted_only_but_certify_is_not():
    assert "publish" in local_ci.HOSTED_ONLY_JOBS["beta-1-release-candidate.yml"]
    assert "certify" not in local_ci.HOSTED_ONLY_JOBS["beta-1-release-candidate.yml"]
    assert "publish-sign-verify" in local_ci.HOSTED_ONLY_JOBS["team-0-release-candidate.yml"]
    assert "release.yml" in local_ci.HOSTED_ONLY_WORKFLOWS

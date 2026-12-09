#!/usr/bin/env python3
"""Run a GitHub Actions workflow (default: .github/workflows/ci.yml) in local Docker.

Each job runs the way a hosted job does:

* a fresh ``git worktree`` of one exact commit (``--sha``, or ``--working-tree`` which
  snapshots tracked changes with ``git stash create`` without touching your checkout);
* a fresh runner container (scripts/ci/local-runner/Dockerfile: Ubuntu 24.04 with the
  hosted toolchain) on the host network, driving the host Docker daemon through the
  socket, with the repository mounted at the same absolute path so compose bind mounts
  resolve on the host;
* steps executed from the workflow file itself (``run:`` with ``bash -e``, ``env:``,
  ``if:``, ``working-directory:``, ``$GITHUB_OUTPUT``/``$GITHUB_ENV``), jobs in ``needs``
  order, service containers started and health-checked first, and every compose project
  the job started removed afterwards, the way a hosted VM is discarded.

Anything not modelled (unknown actions, expression contexts or functions, job/step keys)
fails closed instead of being guessed. Results are LOCAL evidence: GITHUB_ACTIONS is not
set, run IDs are ``local-*``, and summary.json says so. They never substitute for hosted
exact-SHA evidence when certifying a release.
"""

from __future__ import annotations

import argparse
import datetime as dt
import glob
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]
IMAGE = os.environ.get("DATAOBS_LOCAL_CI_IMAGE", "dataobs/local-ci-runner:dev")
RUNNER_DOCKERFILE = ROOT / "scripts/ci/local-runner"
REPOSITORY = "Jagadeeshck/DataObs"
# Written heavily by the job and read back by upload-artifact: kept on per-job container
# volumes (the macOS bind mount makes Playwright trace/screenshot writes stall context
# teardown past the 30 s test timeout) and copied to the host before uploads/teardown.
CONTAINER_LOCAL_OUTPUT_DIRS = ("ui/dataobs-console/test-results",)
JOB_KEYS = {
    "name",
    "runs-on",
    "needs",
    "if",
    "steps",
    "timeout-minutes",
    "services",
    "permissions",
    "env",
    "outputs",
    "defaults",
}
STEP_KEYS = {"name", "uses", "with", "run", "env", "if", "working-directory", "id", "shell", "continue-on-error"}
DEFAULT_TIMEOUT_MINUTES = 360


# --------------------------------------------------------------------------- shell utils
def sh(args: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
    return subprocess.run(args, text=True, **kwargs)


def git(*args: str) -> str:
    return sh(["git", *args], cwd=ROOT, check=True, capture_output=True).stdout.strip()


def node_version_matches(actual: str, wanted: str) -> bool:
    """``v22.23.5`` satisfies ``22`` and ``22.23.5``; a bare major never matches another major."""
    actual = actual.removeprefix("v")
    wanted = wanted.removeprefix("v")
    if not wanted:
        return False
    return actual == wanted or ("." not in wanted and actual.split(".")[0] == wanted)


class Unsupported(Exception):
    """A workflow feature this executor does not model. Fails the job closed."""


# --------------------------------------------------------------------------- expressions
TOKEN = re.compile(
    r"\s*(?:(?P<str>'(?:[^']|'')*')|(?P<num>-?\d+(?:\.\d+)?)|(?P<op>==|!=|&&|\|\||<=|>=|[!()\[\],.<>])"
    r"|(?P<id>[A-Za-z_][A-Za-z0-9_-]*))"
)
FUNCTIONS = {"always", "success", "failure", "cancelled", "toJSON", "contains", "startsWith", "endsWith"}
CONTEXTS = {"github", "inputs", "steps", "needs", "env", "runner", "job"}


def _tokens(text: str) -> list[tuple[str, str]]:
    out, pos = [], 0
    text = text.strip()
    while pos < len(text):
        m = TOKEN.match(text, pos)
        if not m or m.end() == pos:
            raise Unsupported(f"cannot parse expression near {text[pos:pos + 20]!r}")
        kind = m.lastgroup or ""
        out.append((kind, m.group(kind)))
        pos = m.end()
        while pos < len(text) and text[pos].isspace():
            pos += 1
    return out


def _truthy(value: Any) -> bool:
    return value not in (None, False, "", 0)


def _eq(a: Any, b: Any) -> bool:
    if isinstance(a, str) and isinstance(b, str):
        return a.lower() == b.lower()
    return a == b


class Expr:
    """Recursive-descent evaluator for the GitHub expression subset ci.yml uses."""

    def __init__(self, text: str, ctx: dict[str, Any], status: dict[str, bool]):
        self.toks = _tokens(text)
        self.i = 0
        self.ctx = ctx
        self.status = status  # {"failed": bool} for success()/failure()
        self.used_status_function = False

    def peek(self) -> str | None:
        return self.toks[self.i][1] if self.i < len(self.toks) else None

    def take(self, expected: str | None = None) -> tuple[str, str]:
        if self.i >= len(self.toks):
            raise Unsupported("unexpected end of expression")
        tok = self.toks[self.i]
        if expected is not None and tok[1] != expected:
            raise Unsupported(f"expected {expected!r}, got {tok[1]!r}")
        self.i += 1
        return tok

    def evaluate(self) -> Any:
        value = self.or_()
        if self.i != len(self.toks):
            raise Unsupported(f"trailing tokens in expression: {self.toks[self.i:]}")
        return value

    def or_(self) -> Any:
        value = self.and_()
        while self.peek() == "||":
            self.take()
            right = self.and_()
            value = value if _truthy(value) else right
        return value

    def and_(self) -> Any:
        value = self.unary()
        while self.peek() == "&&":
            self.take()
            right = self.unary()
            value = right if _truthy(value) else value
        return value

    def unary(self) -> Any:
        if self.peek() == "!":
            self.take()
            return not _truthy(self.unary())
        return self.cmp()

    def cmp(self) -> Any:
        left = self.primary()
        op = self.peek()
        if op in ("==", "!="):
            self.take()
            right = self.primary()
            return _eq(left, right) if op == "==" else not _eq(left, right)
        if op in ("<", ">", "<=", ">="):
            raise Unsupported(f"comparison operator {op} not modelled")
        return left

    def primary(self) -> Any:
        kind, text = self.take()
        if text == "(":
            value = self.or_()
            self.take(")")
            return value
        if kind == "str":
            return text[1:-1].replace("''", "'")
        if kind == "num":
            return float(text) if "." in text else int(text)
        if kind != "id":
            raise Unsupported(f"unexpected token {text!r}")
        if text in ("true", "false"):
            return text == "true"
        if text == "null":
            return None
        if self.peek() == "(":
            return self.call(text)
        if text not in CONTEXTS:
            raise Unsupported(f"expression context {text!r} is not modelled")
        value: Any = self.ctx.get(text)
        while self.peek() in (".", "["):
            if self.take()[1] == ".":
                key = self.take()[1]
            else:
                key = str(self.primary())
                self.take("]")
            value = value.get(key) if isinstance(value, dict) else None
        return value

    def call(self, name: str) -> Any:
        if name not in FUNCTIONS:
            raise Unsupported(f"expression function {name}() is not modelled")
        self.take("(")
        args = []
        while self.peek() != ")":
            args.append(self.or_())
            if self.peek() == ",":
                self.take()
        self.take(")")
        if name in ("always", "success", "failure", "cancelled"):
            self.used_status_function = True
            return {
                "always": True,
                "success": not self.status["failed"],
                "failure": self.status["failed"],
                "cancelled": False,
            }[name]
        if name == "toJSON":
            return json.dumps(args[0], indent=2)
        a, b = (str(x if x is not None else "") for x in args[:2])
        if name == "contains":
            return b.lower() in a.lower()
        return a.lower().startswith(b.lower()) if name == "startsWith" else a.lower().endswith(b.lower())


def _to_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def render(text: Any, ctx: dict[str, Any], status: dict[str, bool]) -> Any:
    if not isinstance(text, str):
        return text
    return re.sub(r"\$\{\{(.*?)\}\}", lambda m: _to_text(Expr(m.group(1), ctx, status).evaluate()), text, flags=re.S)


def condition(raw: Any, ctx: dict[str, Any], status: dict[str, bool]) -> bool:
    """Evaluate an if: with GitHub's implicit success() when no status function is used."""
    if raw is None:
        return not status["failed"]
    if isinstance(raw, bool):
        return raw and not status["failed"]
    text = str(raw).strip()
    match = re.fullmatch(r"\$\{\{(.*)\}\}", text, flags=re.S)
    expr = Expr(match.group(1) if match else text, ctx, status)
    value = _truthy(expr.evaluate())
    return value if expr.used_status_function else (value and not status["failed"])


# --------------------------------------------------------------------------- run setup
class Run:
    def __init__(self, args: argparse.Namespace):
        self.args = args
        stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        self.run_id = f"local-{stamp}"
        # Hosted run IDs are integers and some evidence code parses them. Local runs stay
        # distinguishable: GITHUB_ACTIONS is unset, DATAOBS_LOCAL_CI=1, summary.json says local.
        self.numeric_run_id = stamp.replace("-", "")
        self.dir = ROOT / ".local-ci" / self.run_id
        self.artifacts = self.dir / "artifacts"
        self.logs = self.dir / "logs"
        for path in (self.artifacts, self.logs, self.dir / "ws", self.dir / "tmp"):
            path.mkdir(parents=True, exist_ok=True)
        self.sha, self.sha_source = self._resolve_sha()
        # Steps come from the workflow file AT the commit under test, not the host checkout.
        self.workflow = yaml.safe_load(git("show", f"{self.sha}:{args.workflow}"))
        self.event_name = args.event
        self.base = git("rev-parse", args.base) if args.base else git("merge-base", self.sha, "origin/main")
        self.event_path = self.dir / "event.json"
        self.event_path.write_text(json.dumps(self._event(), indent=2))
        self.results: dict[str, dict[str, Any]] = {}

    def _resolve_sha(self) -> tuple[str, str]:
        if self.args.working_tree:
            snapshot = git("stash", "create")
            if snapshot:
                return snapshot, "working tree snapshot (git stash create; tracked changes only)"
            return git("rev-parse", "HEAD"), "HEAD (working tree clean)"
        return git("rev-parse", self.args.sha), f"commit {self.args.sha}"

    def _event(self) -> dict[str, Any]:
        repo = {"full_name": REPOSITORY}
        if self.event_name == "pull_request":
            return {"pull_request": {"base": {"sha": self.base}, "head": {"sha": self.sha}}, "repository": repo}
        if self.event_name == "push":
            return {"before": self.base, "after": self.sha, "ref": "refs/heads/main", "repository": repo}
        return {"inputs": dict(self.args.input), "repository": repo}

    def context(self, job_id: str, steps: dict[str, Any]) -> dict[str, Any]:
        inputs = dict(self.args.input) if self.event_name == "workflow_dispatch" else {}
        return {
            "github": {
                "sha": self.sha,
                "event_name": self.event_name,
                "event": self._event(),
                "repository": REPOSITORY,
                "run_id": self.numeric_run_id,
                "run_attempt": "1",
                "workspace": str(self.dir / "ws" / job_id),
                "job": job_id,
            },
            "inputs": inputs,
            "steps": steps,
            "needs": {
                n: {
                    "result": self.results.get(n, {}).get("result", "skipped"),
                    "outputs": self.results.get(n, {}).get("outputs", {}),
                }
                for n in self.needs(job_id)
            },
            "env": {},
            "runner": {"os": "Linux", "arch": "X64", "temp": str(self.dir / "tmp" / job_id)},
        }

    def needs(self, job_id: str) -> list[str]:
        needs = self.workflow["jobs"][job_id].get("needs") or []
        return [needs] if isinstance(needs, str) else list(needs)

    def order(self, selected: list[str]) -> list[str]:
        jobs = self.workflow["jobs"]
        unknown = [j for j in selected if j not in jobs]
        if unknown:
            raise SystemExit(f"unknown job(s): {unknown}; available: {sorted(jobs)}")
        wanted: set[str] = set()

        def add(job_id: str) -> None:
            if job_id in wanted:
                return
            wanted.add(job_id)
            if not self.args.no_needs:
                for need in self.needs(job_id):
                    add(need)

        for job_id in selected or list(jobs):
            add(job_id)
        ordered: list[str] = []
        while len(ordered) < len(wanted):
            ready = [
                j
                for j in jobs
                if j in wanted and j not in ordered and all(n in ordered or n not in wanted for n in self.needs(j))
            ]
            if not ready:
                raise SystemExit("cycle in job needs")
            ordered.extend(ready)
        return ordered


# --------------------------------------------------------------------------- job execution
class Job:
    def __init__(self, run: Run, job_id: str):
        self.run = run
        self.id = job_id
        self.spec = run.workflow["jobs"][job_id]
        self.ws = run.dir / "ws" / job_id
        self.tmp = run.dir / "tmp" / job_id
        self.container = f"localci-{run.run_id}-{job_id}"[:120]
        self.services: list[str] = []
        self.log = (run.logs / f"{job_id}.log").open("w")
        self.path_prefix: list[str] = []
        self.extra_env: dict[str, str] = {}
        self.steps_ctx: dict[str, Any] = {}
        self.status = {"failed": False}
        self.outputs: dict[str, str] = {}
        self.deadline = time.monotonic() + 60 * int(self.spec.get("timeout-minutes", DEFAULT_TIMEOUT_MINUTES))

    def emit(self, text: str) -> None:
        self.log.write(text + "\n")
        self.log.flush()
        if self.run.args.verbose:
            print(f"[{self.id}] {text}")

    def execute(self) -> str:
        extra = set(self.spec) - JOB_KEYS
        if extra:
            raise Unsupported(f"job keys not modelled: {sorted(extra)}")
        if self.run.args.no_needs:
            assumed = {"result": "success", "assumed": True}
            for need in self.run.needs(self.id):
                self.run.results.setdefault(need, assumed)
        needs_failed = any(self.run.results.get(n, {}).get("result") != "success" for n in self.run.needs(self.id))
        ctx = self.run.context(self.id, self.steps_ctx)
        if not condition(self.spec.get("if"), ctx, {"failed": needs_failed}):
            self.emit("job skipped by if:/needs")
            return "skipped"
        self.tmp.mkdir(parents=True, exist_ok=True)
        git("worktree", "add", "--detach", "--force", str(self.ws), self.run.sha)
        try:
            self.start_services()
            self.start_container()
            for index, step in enumerate(self.spec.get("steps", [])):
                self.step(index, step)
            ctx = self.run.context(self.id, self.steps_ctx)
            self.outputs = {
                k: _to_text(render(v, ctx, self.status)) for k, v in (self.spec.get("outputs") or {}).items()
            }
            return "failure" if self.status["failed"] else "success"
        finally:
            self.teardown()

    # ------------------------------------------------------------------ containers
    def start_services(self) -> None:
        for name, svc in (self.spec.get("services") or {}).items():
            cname = f"{self.container}-svc-{name}"[:120]
            cmd = ["docker", "run", "-d", "--name", cname]
            for port in svc.get("ports", []):
                cmd += ["-p", str(port)]
            for key, value in (svc.get("env") or {}).items():
                cmd += ["-e", f"{key}={value}"]
            cmd += shlex.split(svc.get("options", "")) + [svc["image"]]
            sh(cmd, check=True, capture_output=True)
            self.services.append(cname)
            self.emit(f"service {name}: started {svc['image']}")
            while time.monotonic() < self.deadline:
                state = sh(
                    [
                        "docker",
                        "inspect",
                        "-f",
                        "{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}",
                        cname,
                    ],
                    capture_output=True,
                ).stdout.strip()
                if state in ("healthy", "none"):
                    break
                if state == "unhealthy":
                    raise RuntimeError(f"service {name} is unhealthy")
                time.sleep(3)

    def start_container(self) -> None:
        cmd = [
            "docker", "run", "-d", "--name", self.container, "--network", "host",
            "-v", "/var/run/docker.sock:/var/run/docker.sock",
            "-v", f"{ROOT}:{ROOT}",
            *self.git_common_mount(),
            "-v", "dataobs-localci-pip:/root/.cache/pip",
            "-v", "dataobs-localci-pnpm:/root/.local/share/pnpm",
            "-v", "dataobs-localci-trivy:/root/.cache/trivy",
            # Fresh per-job volume for Console dependencies: thousands of small files over the
            # macOS bind mount make pnpm install crawl or hang.
            "-v", f"{self.container}-node-modules:{self.ws}/ui/dataobs-console/node_modules",
            *[arg for i, d in enumerate(CONTAINER_LOCAL_OUTPUT_DIRS)
              for arg in ("-v", f"{self.container}-out{i}:{self.ws}/{d}")],
            "-w", str(self.ws), IMAGE, "sleep", "infinity",
        ]  # fmt: skip
        sh(cmd, check=True, capture_output=True)
        self.base_path = sh(
            ["docker", "exec", self.container, "printenv", "PATH"], capture_output=True, check=True
        ).stdout.strip()

    def declared_env(self) -> dict[str, str]:
        """Workflow then job ``env:``, with ``${{ }}`` expressions rendered as GitHub does."""
        ctx = self.run.context(self.id, self.steps_ctx)
        declared: dict[str, str] = {}
        for env in (self.run.workflow.get("env"), self.spec.get("env")):
            for key, value in (env or {}).items():
                declared[key] = _to_text(render(value, {**ctx, "env": dict(declared)}, self.status))
        return declared

    @staticmethod
    def git_common_mount() -> list[str]:
        """Job worktrees point at git's common dir; mount it too when ROOT is itself a worktree."""
        common = Path(git("rev-parse", "--path-format=absolute", "--git-common-dir"))
        return [] if common.is_relative_to(ROOT) else ["-v", f"{common}:{common}"]

    def env(self, step_env: dict[str, str], output_file: Path, env_file: Path) -> dict[str, str]:
        return {
            "CI": "true",
            "DATAOBS_LOCAL_CI": "1",
            "HOME": "/root",
            "GITHUB_SHA": self.run.sha,
            "GITHUB_EVENT_NAME": self.run.event_name,
            "GITHUB_EVENT_PATH": str(self.run.event_path),
            "GITHUB_REPOSITORY": REPOSITORY,
            "GITHUB_RUN_ID": self.run.numeric_run_id,
            "GITHUB_RUN_ATTEMPT": "1",
            "GITHUB_JOB": self.id,
            "GITHUB_WORKSPACE": str(self.ws),
            "GITHUB_OUTPUT": str(output_file),
            "GITHUB_ENV": str(env_file),
            "GITHUB_STEP_SUMMARY": str(self.tmp / "step-summary.md"),
            "RUNNER_TEMP": str(self.tmp),
            "RUNNER_OS": "Linux",
            # pnpm defaults its store to the project's filesystem (the macOS bind mount here),
            # where writing every tarball crawls; use the runner's named volume instead.
            "npm_config_store_dir": "/root/.local/share/pnpm/store",
            "PATH": ":".join(self.path_prefix + [self.base_path]),
            **self.declared_env(),
            **self.extra_env,
            **step_env,
        }

    def exec(self, command: list[str], env: dict[str, str], workdir: Path) -> int:
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            self.emit("job timeout-minutes exceeded")
            return 124
        cmd = ["docker", "exec", "-w", str(workdir)]
        for key, value in env.items():
            cmd += ["-e", f"{key}={value}"]
        proc = subprocess.Popen(
            cmd + [self.container, *command], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True
        )
        assert proc.stdout is not None
        try:
            for line in proc.stdout:
                self.emit("  " + line.rstrip("\n"))
            return proc.wait(timeout=max(remaining, 1))
        except subprocess.TimeoutExpired:
            proc.kill()
            self.emit("job timeout-minutes exceeded")
            return 124

    # ------------------------------------------------------------------ steps
    def default_working_directory(self) -> str:
        """``defaults.run.working-directory`` (job overrides workflow); applies to ``run:`` steps only."""
        directory = "."
        for defaults in (self.run.workflow.get("defaults"), self.spec.get("defaults")):
            run_defaults = (defaults or {}).get("run") or {}
            extra = set(defaults or {}) - {"run"} | set(run_defaults) - {"working-directory"}
            if extra:
                raise Unsupported(f"defaults not modelled: {sorted(extra)}")
            directory = run_defaults.get("working-directory", directory)
        return directory

    def step(self, index: int, step: dict[str, Any]) -> None:
        name = step.get("name") or step.get("uses") or (step.get("run") or "").splitlines()[0][:60]
        extra = set(step) - STEP_KEYS
        ctx = self.run.context(self.id, self.steps_ctx)
        step_id = step.get("id")
        if extra:
            raise Unsupported(f"step {name!r} keys not modelled: {sorted(extra)}")
        if not condition(step.get("if"), ctx, self.status):
            self.emit(f"--- skip  [{index}] {name}")
            return
        self.emit(f"--- run   [{index}] {name}")
        output_file = self.tmp / f"output-{index}"
        env_file = self.tmp / f"env-{index}"
        output_file.write_text("")
        env_file.write_text("")
        step_env = {k: _to_text(render(v, ctx, self.status)) for k, v in (step.get("env") or {}).items()}
        default_dir = self.default_working_directory() if "run" in step else "."
        workdir = self.ws / render(step.get("working-directory", default_dir), ctx, self.status)
        try:
            if "run" in step:
                script = self.tmp / f"step-{index}.sh"
                script.write_text(render(step["run"], ctx, self.status))
                code = self.exec(
                    shell_command(step.get("shell"), script), self.env(step_env, output_file, env_file), workdir
                )
            else:
                code = self.action(step, ctx, step_env, output_file, env_file, workdir)
        except Unsupported as error:
            self.emit(f"UNSUPPORTED: {error}")
            code = 3
        outcome = "success" if code == 0 else "failure"
        # continue-on-error: the step's outcome is failure but its conclusion is success.
        tolerated = code != 0 and _truthy(
            render(step.get("continue-on-error", False), ctx, self.status) in (True, "true")
        )
        conclusion = "success" if tolerated else outcome
        self.emit(f"--- {outcome} [{index}] {name} (exit {code}){' (continue-on-error)' if tolerated else ''}")
        if code != 0 and not tolerated:
            self.status["failed"] = True
        if code != 0:
            self.dump_container_logs(index)
        outputs = _parse_kv(output_file.read_text())
        self.extra_env.update(_parse_kv(env_file.read_text()))
        if step_id:
            self.steps_ctx[step_id] = {"outputs": outputs, "outcome": outcome, "conclusion": conclusion}

    def action(
        self, step: dict[str, Any], ctx: dict, step_env: dict, output_file: Path, env_file: Path, workdir: Path
    ) -> int:
        uses = step["uses"].split("@")[0]
        with_ = {k: _to_text(render(v, ctx, self.status)) for k, v in (step.get("with") or {}).items()}
        env = self.env(step_env, output_file, env_file)
        if uses == "actions/checkout":
            self.emit(f"  checkout: fresh worktree of {self.run.sha}")
            return 0
        if uses in ("azure/setup-helm", "hashicorp/setup-terraform", "docker/setup-buildx-action"):
            self.emit(f"  {uses}: provided by the runner image")
            return 0
        if uses == "actions/setup-python":
            version = with_.get("python-version", "3.11")
            if version not in ("3.11", "3.12"):
                raise Unsupported(f"python-version {version} not in runner image")
            # On the container's own filesystem (fresh per job, like a hosted VM): venvs on the
            # macOS bind mount are very slow, and a venv made from the /usr/local/bin symlink
            # cannot find the standalone interpreter's stdlib, so resolve the real path.
            venv = Path(f"/opt/hostedtoolcache/Python/{version}")
            create = f'"$(readlink -f "$(command -v python{version})")" -m venv {venv}'
            code = self.exec(["bash", "-c", create], env, self.ws)
            self.path_prefix.insert(0, str(venv / "bin"))
            return code
        if uses == "actions/setup-node":
            return self.setup_node(str(with_.get("node-version", "")), env)
        if uses == "pnpm/action-setup":
            return self.require_version(["pnpm", "--version"], with_.get("version", ""), env)
        if uses == "aquasecurity/trivy-action":
            cmd = ["trivy", "image", "--format", with_.get("format", "table")]
            if with_.get("ignore-unfixed") == "true":
                cmd.append("--ignore-unfixed")
            for key, flag in (("vuln-type", "--pkg-types"), ("severity", "--severity"), ("exit-code", "--exit-code"),
                              ("scanners", "--scanners")):  # fmt: skip
                if with_.get(key):
                    cmd += [flag, with_[key]]
            return self.exec(cmd + [with_["image-ref"]], env, self.ws)
        if uses == "raven-actions/actionlint":
            return self.exec(["actionlint"], env, self.ws)
        if uses == "actions/upload-artifact":
            return self.upload(with_)
        if uses == "actions/download-artifact":
            return self.download(with_, workdir)
        raise Unsupported(f"action {uses} is not modelled")

    def setup_node(self, wanted: str, env: dict[str, str]) -> int:
        """Default Node is the image's exact 24.x; ``22`` selects the toolcache Node 22.

        A bare major (``22``/``24``) matches any release of that major, as hosted setup-node
        resolves it to the latest; a full version must match exactly.
        """
        if wanted.split(".")[0] == "22":
            self.path_prefix.insert(0, "/opt/hostedtoolcache/node/22/bin")
        path = ":".join(self.path_prefix + [self.base_path])
        actual = sh(["docker", "exec", "-e", f"PATH={path}", self.container, "node", "--version"],
                    capture_output=True).stdout.strip()  # fmt: skip
        self.emit(f"  node {actual} (workflow wants v{wanted})")
        return 0 if node_version_matches(actual, wanted) else 1

    def require_version(self, cmd: list[str], expected: str, env: dict[str, str]) -> int:
        actual = sh(["docker", "exec", self.container, *cmd], capture_output=True).stdout.strip()
        self.emit(f"  {cmd[0]} {actual} (workflow wants {expected})")
        return 0 if actual == expected else 1

    def sync_container_local_outputs(self) -> None:
        """Copy container-volume output dirs to the host worktree so uploads and --keep see them."""
        for d in CONTAINER_LOCAL_OUTPUT_DIRS:
            host = self.ws / d
            host.mkdir(parents=True, exist_ok=True)
            sh(["docker", "cp", f"{self.container}:{self.ws / d}/.", str(host)], capture_output=True)

    def upload(self, with_: dict[str, str]) -> int:
        self.sync_container_local_outputs()
        name = with_.get("name", "artifact")
        files: list[Path] = []
        for pattern in [p.strip() for p in with_.get("path", "").splitlines() if p.strip()]:
            for match in glob.glob(str(self.ws / pattern), recursive=True):
                path = Path(match)
                files += [f for f in path.rglob("*") if f.is_file()] if path.is_dir() else [path]
        if not files:
            mode = with_.get("if-no-files-found", "warn")
            self.emit(f"  upload {name}: no files found ({mode})")
            return 1 if mode == "error" else 0
        root = Path(os.path.commonpath([str(f.parent) for f in files]))
        dest = self.run.artifacts / name
        for f in files:
            target = dest / f.relative_to(root)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, target)
        self.emit(f"  upload {name}: {len(files)} file(s) -> {dest.relative_to(ROOT)}")
        return 0

    def download(self, with_: dict[str, str], workdir: Path) -> int:
        dest = self.ws / with_["path"] if with_.get("path") else workdir
        names = [with_["name"]] if with_.get("name") else sorted(p.name for p in self.run.artifacts.iterdir())
        for name in names:
            source = self.run.artifacts / name
            if not source.exists():
                self.emit(f"  download {name}: not found")
                return 1
            shutil.copytree(source, dest if with_.get("name") else dest / name, dirs_exist_ok=True)
        self.emit(f"  download: {len(names)} artifact(s) -> {dest}")
        return 0

    def dump_container_logs(self, index: int) -> None:
        """Save logs of this job's compose containers before later always() steps remove them."""
        rows = sh(
            ["docker", "ps", "-a", "--format", '{{.Names}}\t{{.Label "com.docker.compose.project.working_dir"}}'],
            capture_output=True,
        ).stdout.splitlines()
        names = [r.split("\t")[0] for r in rows if str(self.ws) in r]
        if not names:
            return
        target = self.run.logs / f"{self.id}-step{index}-containers.log"
        with target.open("w") as out:
            for name in names:
                logs = sh(["docker", "logs", "--tail", "300", name], capture_output=True)
                out.write(f"===== {name}\n{logs.stdout}{logs.stderr}\n")
        self.emit(f"  container logs saved: {target.relative_to(ROOT)}")

    # ------------------------------------------------------------------ teardown
    def teardown(self) -> None:
        # Remove every compose project the job started from its workspace (hosted VMs are discarded).
        projects = sh(
            ["docker", "ps", "-a", "--format", '{{.Label "com.docker.compose.project"}}\t{{.Label "com.docker.compose.project.working_dir"}}'],
            capture_output=True,
        ).stdout.splitlines()  # fmt: skip
        for project in sorted({p.split("\t")[0] for p in projects if str(self.ws) in p}):
            label = f"label=com.docker.compose.project={project}"
            ids = sh(["docker", "ps", "-aq", "--filter", label], capture_output=True).stdout.split()
            if ids:
                sh(["docker", "rm", "-f", *ids], capture_output=True)
            for kind in ("network", "volume"):
                names = sh(["docker", kind, "ls", "-q", "--filter", label], capture_output=True).stdout.split()
                if names:
                    sh(["docker", kind, "rm", "-f", *names] if kind == "volume" else ["docker", kind, "rm", *names],
                       capture_output=True)  # fmt: skip
            self.emit(f"teardown: removed compose project {project}")
        self.sync_container_local_outputs()
        sh(["docker", "rm", "-f", self.container, *self.services], capture_output=True)
        sh(["docker", "volume", "rm", "-f", f"{self.container}-node-modules"], capture_output=True)
        for i in range(len(CONTAINER_LOCAL_OUTPUT_DIRS)):
            sh(["docker", "volume", "rm", "-f", f"{self.container}-out{i}"], capture_output=True)
        if not self.run.args.keep:
            sh(["git", "worktree", "remove", "--force", str(self.ws)], cwd=ROOT, capture_output=True)
        self.log.close()


def shell_command(shell: str | None, script: Path) -> list[str]:
    """GitHub's Linux run-step shells: default is `bash -e {0}`; explicit `shell: bash` adds
    --noprofile --norc and pipefail. Anything else is not modelled and fails closed."""
    if shell is None:
        return ["bash", "-e", str(script)]
    if shell == "bash":
        return ["bash", "--noprofile", "--norc", "-eo", "pipefail", str(script)]
    raise Unsupported(f"step shell {shell!r} is not modelled")


def _parse_kv(text: str) -> dict[str, str]:
    """Parse $GITHUB_OUTPUT / $GITHUB_ENV (key=value and key<<DELIM heredoc forms)."""
    out: dict[str, str] = {}
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        if "<<" in line and ("=" not in line or line.index("<<") < line.index("=")):
            key, delim = line.split("<<", 1)
            body = []
            i += 1
            while i < len(lines) and lines[i] != delim:
                body.append(lines[i])
                i += 1
            out[key] = "\n".join(body)
        elif "=" in line:
            key, value = line.split("=", 1)
            out[key] = value
        i += 1
    return out


# --------------------------------------------------------------------------- preflight
def preflight(args: argparse.Namespace) -> None:
    busy = sh(["docker", "ps", "--format", "{{.Names}}\t{{.Ports}}"], capture_output=True, check=True).stdout
    published = [line for line in busy.splitlines() if "->" in line and not line.startswith("localci-")]
    if published and not args.allow_busy_ports:
        names = ", ".join(line.split("\t")[0] for line in published)
        raise SystemExit(
            "containers already publish host ports and would collide with job stacks "
            f"(hosted jobs start on an empty VM): {names}\n"
            "Stop them first (e.g. scripts/ci/run_local_pipeline.sh down), or pass --allow-busy-ports."
        )
    if args.cold_cache:
        # Hosted jobs build with an empty layer cache; a warm local cache can keep stale
        # `apt-get upgrade` layers and make image scans disagree with hosted results.
        print("pruning Docker build cache (--cold-cache) ...", flush=True)
        sh(["docker", "builder", "prune", "-af"], check=True, capture_output=True)
    if args.build_image or sh(["docker", "image", "inspect", IMAGE], capture_output=True).returncode != 0:
        print(f"building runner image {IMAGE} ...", flush=True)
        sh(["docker", "build", "-q", "-t", IMAGE, str(RUNNER_DOCKERFILE)], check=True, capture_output=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("jobs", nargs="*", help="job ids (default: every job in the workflow)")
    parser.add_argument("--workflow", default=".github/workflows/ci.yml")
    target = parser.add_mutually_exclusive_group()
    target.add_argument("--sha", default="HEAD", help="commit to test (default HEAD)")
    target.add_argument("--working-tree", action="store_true", help="test tracked uncommitted changes too")
    parser.add_argument("--event", choices=["pull_request", "push", "workflow_dispatch"], default="pull_request")
    parser.add_argument("--base", help="comparison base (default: merge-base with origin/main)")
    parser.add_argument("--input", action="append", default=[], type=lambda s: tuple(s.split("=", 1)),
                        help="workflow_dispatch input key=value")  # fmt: skip
    parser.add_argument("--no-needs", action="store_true", help="run only the named jobs; assume needs succeeded")
    parser.add_argument("--keep", action="store_true", help="keep job worktrees for debugging")
    parser.add_argument("--allow-busy-ports", action="store_true")
    parser.add_argument("--build-image", action="store_true", help="rebuild the runner image first")
    parser.add_argument("--cold-cache", action="store_true", help="prune Docker build cache first (hosted parity)")
    parser.add_argument("--list", action="store_true", help="list jobs and exit")
    parser.add_argument("-v", "--verbose", action="store_true", help="stream step output")
    args = parser.parse_args()
    if args.list:
        for job_id, job in yaml.safe_load((ROOT / args.workflow).read_text())["jobs"].items():
            print(f"{job_id:40s} {job.get('name', '')}")
        return 0
    preflight(args)
    run = Run(args)
    order = run.order(args.jobs)
    print(f"local CI {run.run_id}: {args.workflow} @ {run.sha[:12]} ({run.sha_source})")
    print(f"event={run.event_name} base={run.base[:12]} jobs={len(order)} logs={run.logs.relative_to(ROOT)}")
    for job_id in order:
        started = time.monotonic()
        print(f"  ... {job_id}", end="", flush=True)
        job = None
        try:
            job = Job(run, job_id)
            result = job.execute()
        except Unsupported as error:
            result = "failure"
            print(f"\n      unsupported: {error}", end="")
        except Exception as error:  # noqa: BLE001 - a broken job must be reported, not crash the run
            result = "failure"
            print(f"\n      error: {type(error).__name__}: {error}", end="")
        run.results[job_id] = {"result": result, "seconds": round(time.monotonic() - started)}
        if job is not None and job.outputs:
            run.results[job_id]["outputs"] = job.outputs
        print(f"\r  {result:8s} {job_id} ({run.results[job_id]['seconds']}s)")
    summary = {
        "evidence_kind": "local",
        "note": "Local Docker run. Not hosted exact-SHA evidence; cannot certify a release.",
        "workflow": args.workflow,
        "sha": run.sha,
        "sha_source": run.sha_source,
        "event_name": run.event_name,
        "base": run.base,
        "runner_image": IMAGE,
        "build_cache": "cold" if args.cold_cache else "warm (image scans may differ from hosted; use --cold-cache)",
        "results": run.results,
    }
    (run.dir / "summary.json").write_text(json.dumps(summary, indent=2))
    failed = [j for j, r in run.results.items() if r["result"] == "failure"]
    print(f"summary: {run.dir.relative_to(ROOT)}/summary.json; failed: {failed or 'none'}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

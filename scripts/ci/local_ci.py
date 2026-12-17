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
import copy
import datetime as dt
import glob
import hashlib
import itertools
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

sys.path.insert(0, str(Path(__file__).resolve().parent))
import local_lock  # noqa: E402
import local_platform  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
IMAGE = os.environ.get("DATAOBS_LOCAL_CI_IMAGE", "dataobs/local-ci-runner:dev")
RUNNER_DOCKERFILE = ROOT / "scripts/ci/local-runner"
CONTEXT_LABEL = "dataobs.local-ci.context-sha256"
REPOSITORY = "Jagadeeshck/DataObs"
ADD_MASK_RE = re.compile(r"::add-mask::(.*)$")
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
    "strategy",
    "environment",
}
# Keys a job that calls a local reusable workflow (jobs.<id>.uses) may carry.
CALL_JOB_KEYS = {"name", "uses", "with", "secrets", "needs", "if", "permissions"}
STRATEGY_KEYS = {"matrix", "fail-fast", "max-parallel"}
MODELLED_ACTIONS = {
    "actions/checkout", "actions/setup-python", "actions/setup-node", "pnpm/action-setup", "azure/setup-helm",
    "hashicorp/setup-terraform", "docker/setup-buildx-action", "aquasecurity/trivy-action",
    "raven-actions/actionlint", "actions/upload-artifact", "actions/download-artifact",
    "helm/kind-action", "anchore/sbom-action",
}  # fmt: skip
PYTHON_VERSIONS = ("3.11", "3.12", "3.13", "3.14")
# Actions that authenticate with or write to external systems. Never executed locally, so a
# renamed or copied workflow still cannot publish, sign or release from this machine.
HOSTED_ONLY_ACTIONS = {
    "docker/login-action": "authenticates with a container registry (needs repository secrets)",
    "docker/build-push-action": "pushes images to a registry",
    "docker/metadata-action": "derives registry tags/labels for a publish",
    "sigstore/cosign-installer": "installs cosign to sign release artifacts",
    "softprops/action-gh-release": "creates a GitHub release (GitHub write API)",
    "actions/github-script": "calls GitHub APIs with the repository token",
}
# Workflows that publish, sign, release or need repository secrets. Classified explicitly; the
# runner refuses them before touching Docker. Verified by scanning .github/workflows and the
# scripts they call (only the 127.0.0.1 gate-0 registry push in prepare_gate0_kind.sh is local).
HOSTED_ONLY_WORKFLOWS = {
    "release.yml": "pushes images to a registry, signs them and creates a GitHub release",
    "team-0-upgrade-certification-v1.yml": (
        "reads the private release packages with the repository token, verifies release signatures with cosign and "
        "downloads artifacts of another hosted run; its evidence is hosted-only"
    ),
}
# Workflows whose certification jobs are local-safe but whose publishing job is not. Only the
# listed jobs are hosted-only; asking for one fails, and a full run reports it as hosted-only.
HOSTED_ONLY_JOBS = {
    "team-0-release-candidate.yml": {
        "publish-sign-verify": "registry login and push, cosign signing and environment production-release",
    },
    "beta-1-release-candidate.yml": {
        # push: false, but load + provenance attestations through buildx are not modelled faithfully.
        "build-scan": "docker/build-push-action image build with provenance attestations is not modelled locally",
        "assemble-candidate": "consumes build-scan image, SBOM and scan artifacts (hosted-only)",
        "publish": "registry login and publish with secrets.GITHUB_TOKEN and environment beta-release",
    },
}
STEP_KEYS = {"name", "uses", "with", "run", "env", "if", "working-directory", "id", "shell", "continue-on-error"}
DEFAULT_TIMEOUT_MINUTES = 360
PNPM_IMAGE_VERSION = "10.28.1"  # keep in step with PNPM_VERSION in scripts/ci/local-runner/Dockerfile
KIND_ACTION_KEYS = {"install_only", "version", "cluster_name", "node_image", "config", "wait"}
SBOM_ACTION_KEYS = {"image", "path", "format", "output-file", "upload-artifact", "artifact-name"}
BUSY_PORTS_EXIT = 75  # EX_TEMPFAIL: callers may wait and retry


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


SHELL_ARGV = {
    # GitHub: no ``shell:`` on Linux -> ``bash -e {0}``; ``shell: bash`` -> ``bash --noprofile --norc -eo pipefail {0}``.
    None: ["bash", "-e"],
    "bash": ["bash", "--noprofile", "--norc", "-eo", "pipefail"],
}


def shell_command(shell: Any, script: str) -> list[str]:
    """argv for a ``run:`` step; any ``shell:`` value other than ``bash`` fails closed."""
    if shell not in SHELL_ARGV:
        raise Unsupported(f"step shell {shell!r} not modelled (only 'bash')")
    return [*SHELL_ARGV[shell], script]


class Unsupported(Exception):
    """A workflow feature this executor does not model. Fails the job closed."""


# --------------------------------------------------------------------------- expressions
TOKEN = re.compile(
    r"\s*(?:(?P<str>'(?:[^']|'')*')|(?P<num>-?\d+(?:\.\d+)?)|(?P<op>==|!=|&&|\|\||<=|>=|[!()\[\],.<>])"
    r"|(?P<id>[A-Za-z_][A-Za-z0-9_-]*))"
)
FUNCTIONS = {
    "always",
    "success",
    "failure",
    "cancelled",
    "toJSON",
    "fromJSON",
    "contains",
    "startsWith",
    "endsWith",
    "format",
}
CONTEXTS = {"github", "inputs", "steps", "needs", "env", "runner", "job", "matrix"}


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
        if text not in CONTEXTS and not (text == "secrets" and "secrets" in self.ctx):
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
        if name == "fromJSON":
            if not isinstance(args[0], str):
                return args[0]
            try:
                return json.loads(args[0])
            except json.JSONDecodeError as error:
                raise Unsupported(f"fromJSON() argument is not valid JSON: {error}") from error
        if name == "format":

            def _fmt_arg(value: Any) -> str:
                if value is None:
                    return ""
                if isinstance(value, bool):
                    return "true" if value else "false"
                return str(value)

            def _sub(match: re.Match[str]) -> str:
                if match.group(0) in ("{{", "}}"):
                    return match.group(0)[0]
                index = int(match.group(1))
                if index + 1 >= len(args):
                    raise Unsupported(f"format() references missing argument {{{index}}}")
                return _fmt_arg(args[index + 1])

            return re.sub(r"\{\{|\}\}|\{(\d+)\}", _sub, _fmt_arg(args[0]))
        a, b = (str(x if x is not None else "") for x in args[:2])
        if name == "contains":
            return b.lower() in a.lower()
        return a.lower().startswith(b.lower()) if name == "startsWith" else a.lower().endswith(b.lower())


def _strings(node: Any):
    """Every string value (and key) in a parsed YAML node, unmodified."""
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for key, value in node.items():
            yield from _strings(key)
            yield from _strings(value)
    elif isinstance(node, list):
        for value in node:
            yield from _strings(value)


def secret_references(node: Any) -> list[str]:
    """``secrets.X`` / ``secrets[...]`` references inside ``${{ }}`` expressions of a YAML node."""
    found = []
    for text in _strings(node):
        for body in re.findall(r"\$\{\{(.*?)\}\}", text, flags=re.S):
            found += [m.group(0).strip() for m in re.finditer(r"\bsecrets\s*(?:\.\s*[\w-]+|\[)", body)]
    return found


def workflow_on(workflow: dict[str, Any]) -> Any:
    """The ``on:`` block (PyYAML parses the bare key ``on`` as boolean True)."""
    return workflow.get("on", workflow.get(True))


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
    github_token = ""  # class default; set per instance only by --github-token-from-gh
    masks: set[str] = set()  # replaced per instance; values registered with ::add-mask::
    local: local_platform.LocalPlatform | None = None

    def __init__(self, args: argparse.Namespace):
        self.args = args
        stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        self.run_id = args.run_id or f"local-{stamp}"
        if not re.fullmatch(r"local-[A-Za-z0-9._-]{1,80}", self.run_id):
            raise SystemExit(f"--run-id must match local-[A-Za-z0-9._-]+ (got {self.run_id!r})")
        # Hosted run IDs are integers and some evidence code parses them. Local runs stay
        # distinguishable: GITHUB_ACTIONS is unset, DATAOBS_LOCAL_CI=1, summary.json says local.
        self.numeric_run_id = stamp.replace("-", "")
        self.dir = ROOT / ".local-ci" / self.run_id
        # Runs started in the same second must not share job worktrees and logs: claim the
        # default directory atomically and suffix it on collision.
        (ROOT / ".local-ci").mkdir(exist_ok=True)
        for attempt in itertools.count(2):
            if args.run_id:
                break
            try:
                self.dir.mkdir()
                break
            except FileExistsError:
                self.run_id = f"local-{stamp}-{attempt}"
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
        self.github_token = ""  # --github-token-from-gh only; redacted from logs, passed to docker by name
        self.masks = set()
        self.local: local_platform.LocalPlatform | None = None  # set only by --local-platform
        self.blanked_secrets: dict[str, list[str]] = {}
        self.call_inputs: dict[str, Any] | None = None  # set for a called reusable workflow
        self.prefix = ""  # job-key prefix of a called workflow ("<caller>--")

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
        return {"inputs": self.dispatch_inputs(), "repository": repo}

    def dispatch_inputs(self) -> dict[str, Any]:
        """workflow_dispatch inputs: declared defaults under ``--input`` values."""
        if self.event_name != "workflow_dispatch":
            return {}
        on = workflow_on(self.workflow)
        declared = ((on or {}).get("workflow_dispatch") or {}).get("inputs") or {} if isinstance(on, dict) else {}
        values = {k: d["default"] for k, d in declared.items() if isinstance(d, dict) and "default" in d}
        return {**values, **dict(self.args.input)}

    def context(
        self, job_id: str, steps: dict[str, Any], key: str | None = None, matrix: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        key = key or job_id
        inputs = self.call_inputs if self.call_inputs is not None else self.dispatch_inputs()
        return {
            "github": {
                "sha": self.sha,
                "event_name": self.event_name,
                "event": self._event(),
                "repository": REPOSITORY,
                "run_id": self.numeric_run_id,
                "run_attempt": "1",
                "workspace": str(self.dir / "ws" / key),
                "job": job_id,
                # Empty unless --github-token-from-gh; never a secret in a file, log or summary.
                "token": self.github_token,
            },
            "inputs": inputs,
            "matrix": matrix or {},
            "steps": steps,
            "needs": {
                n: {
                    "result": self.results.get(n, {}).get("result", "skipped"),
                    "outputs": self.results.get(n, {}).get("outputs", {}),
                }
                for n in self.needs(job_id)
            },
            "env": {},
            "runner": {"os": "Linux", "arch": "X64", "temp": str(self.dir / "tmp" / key)},
            # Only with --allow-missing-secrets: every secret is unset (empty), as on GitHub when a
            # secret is not configured. Never real values; recorded in the summary.
            **({"secrets": {}} if getattr(self.args, "allow_missing_secrets", False) else {}),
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
    def __init__(self, run: Run, job_id: str, matrix: dict[str, Any] | None = None, index: int | None = None):
        self.run = run
        self.id = job_id
        self.matrix = matrix
        self.key = f"{run.prefix}{job_id}" + (f"-m{index}" if index is not None else "")
        self.spec = run.workflow["jobs"][job_id]
        self.ws = run.dir / "ws" / self.key
        self.tmp = run.dir / "tmp" / self.key
        self.container = f"localci-{run.run_id}-{self.key}"[:120]
        self.services: list[str] = []
        self.kind_clusters: list[str] = []
        self.log = (run.logs / f"{self.key}.log").open("w")
        self.path_prefix: list[str] = list(run.local.path_prefix()) if run.local else []
        self.extra_env: dict[str, str] = {}
        self.steps_ctx: dict[str, Any] = {}
        self.status = {"failed": False}
        self.outputs: dict[str, str] = {}
        timeout = render(self.spec.get("timeout-minutes", DEFAULT_TIMEOUT_MINUTES), self.ctx(), self.status)
        self.deadline = time.monotonic() + 60 * int(timeout)

    def ctx(self) -> dict[str, Any]:
        return self.run.context(self.id, self.steps_ctx, self.key, self.matrix)

    def emit(self, text: str) -> None:
        # GitHub's ::add-mask:: workflow command: hide the value from this and every later line, and never
        # print the command itself (hosted runners swallow it). Masks are run-wide, like GITHUB's.
        for line in text.splitlines():
            match = ADD_MASK_RE.search(line)
            if match and match.group(1).strip():
                self.run.masks.add(match.group(1).strip())
        text = "\n".join("::add-mask::***" if ADD_MASK_RE.search(line) else line for line in text.split("\n"))
        for secret in sorted(
            self.run.masks | ({self.run.github_token} if self.run.github_token else set()), key=len, reverse=True
        ):
            text = text.replace(secret, "***")
        self.log.write(text + "\n")
        self.log.flush()
        if self.run.args.verbose:
            print(f"[{self.key}] {text}")

    def execute(self) -> str:
        extra = set(self.spec) - JOB_KEYS
        if extra:
            raise Unsupported(f"job keys not modelled: {sorted(extra)}")
        self.check_environment()
        self.tmp.mkdir(parents=True, exist_ok=True)
        git("worktree", "add", "--detach", "--force", str(self.ws), self.run.sha)
        try:
            self.start_services()
            self.start_container()
            for index, step in enumerate(self.spec.get("steps", [])):
                self.step(index, step)
            ctx = self.ctx()
            self.outputs = {
                k: _to_text(render(v, ctx, self.status)) for k, v in (self.spec.get("outputs") or {}).items()
            }
            return "failure" if self.status["failed"] else "success"
        finally:
            self.teardown()

    def check_environment(self) -> None:
        """``environment:`` has no local meaning; a job that reads secrets cannot run without them."""
        environment = self.spec.get("environment")
        if environment is None:
            return
        name = environment.get("name") if isinstance(environment, dict) else environment
        self.emit(
            f"environment {render(name, self.ctx(), self.status)}: no local meaning "
            "(no protection rules, reviewers, secrets or variables)"
        )
        refs = secret_references(self.spec)
        if getattr(self.run, "local", None):
            self.emit("  --local-platform: environment secrets are not read; local stand-ins are used instead")
        elif refs:
            raise Unsupported(f"environment job reads {refs[0]}; environment secrets do not exist locally")

    # ------------------------------------------------------------------ containers
    def start_services(self) -> None:
        ctx = self.ctx()
        for name, svc in (self.spec.get("services") or {}).items():
            image = _to_text(render(svc.get("image"), ctx, self.status))
            if not image:
                self.emit(f"service {name}: skipped (image renders empty)")
                continue
            cname = f"{self.container}-svc-{name}"[:120]
            cmd = ["docker", "run", "-d", "--name", cname]
            for port in svc.get("ports", []):
                cmd += ["-p", _to_text(render(str(port), ctx, self.status))]
            for key, value in (svc.get("env") or {}).items():
                cmd += ["-e", f"{key}={_to_text(render(value, ctx, self.status))}"]
            cmd += shlex.split(_to_text(render(svc.get("options", ""), ctx, self.status))) + [image]
            sh(cmd, check=True, capture_output=True)
            self.services.append(cname)
            self.emit(f"service {name}: started {image}")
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
            *(self.run.local.mounts() if self.run.local else []),
            "-v", "dataobs-localci-pip:/root/.cache/pip",
            "-v", "dataobs-localci-pnpm:/root/.local/share/pnpm",
            "-v", "dataobs-localci-trivy:/root/.cache/trivy",
            # Fresh per-job volume for Console dependencies: thousands of small files over the
            # macOS bind mount make pnpm install crawl or hang.
            "-v", f"{self.container}-node-modules:{self.ws}/ui/dataobs-console/node_modules",
            *[arg for i, d in enumerate(CONTAINER_LOCAL_OUTPUT_DIRS)
              for arg in ("-v", f"{self.container}-out{i}:{self.ws}/{d}")],
            "-e", "DATAOBS_LOCAL_OUTPUT_MOUNTS=" + ":".join(str(self.ws / d) for d in CONTAINER_LOCAL_OUTPUT_DIRS),
            "-w", str(self.ws), IMAGE, "sleep", "infinity",
        ]  # fmt: skip
        sh(cmd, check=True, capture_output=True)
        self.base_path = sh(
            ["docker", "exec", self.container, "printenv", "PATH"], capture_output=True, check=True
        ).stdout.strip()

    def declared_env(self) -> dict[str, str]:
        """Workflow then job ``env:``, with ``${{ }}`` expressions rendered as GitHub does."""
        ctx = self.ctx()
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
            **(self.run.local.env() if self.run.local else {}),
            **self.extra_env,
            **step_env,
        }

    def exec(self, command: list[str], env: dict[str, str], workdir: Path) -> int:
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            self.emit("job timeout-minutes exceeded")
            return 124
        cmd = ["docker", "exec", "-w", str(workdir)]
        proc_env = dict(os.environ)
        for key, value in env.items():
            if self.run.github_token and value == self.run.github_token:
                cmd += ["-e", key]  # by name: the value stays out of the process list and the command line
                proc_env[key] = value
            else:
                cmd += ["-e", f"{key}={value}"]
        proc = subprocess.Popen(
            cmd + [self.container, *command], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=proc_env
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
        ctx = self.ctx()
        # Workflow/job ``env:`` is visible to ``${{ env.X }}`` in ``with:``, ``if:`` and ``run:``-adjacent keys.
        ctx["env"] = self.declared_env()
        step_id = step.get("id")
        if extra:
            raise Unsupported(f"step {name!r} keys not modelled: {sorted(extra)}")
        if "shell" in step and "run" not in step:
            raise Unsupported(f"step {name!r}: 'shell' is only valid on run steps")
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
                    shell_command(step.get("shell"), str(script)), self.env(step_env, output_file, env_file), workdir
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
        # Hosted-only actions are refused unless --local-platform names a local stand-in for that exact action.
        local = getattr(getattr(self, "run", None), "local", None)
        if uses in HOSTED_ONLY_ACTIONS and not (local and uses in local_platform.LOCAL_ACTIONS):
            raise Unsupported(f"hosted-only action {uses}: {HOSTED_ONLY_ACTIONS[uses]}; never executed locally")
        with_ = {k: _to_text(render(v, ctx, self.status)) for k, v in (step.get("with") or {}).items()}
        env = self.env(step_env, output_file, env_file)
        if local and uses in local_platform.LOCAL_ACTIONS:
            try:
                command = local.action(uses, with_, self.emit)
            except local_platform.LocalPlatformError as error:
                raise Unsupported(str(error)) from error
            return 0 if command is None else self.exec(command, env, workdir)
        if uses == "actions/checkout":
            self.emit(f"  checkout: fresh worktree of {self.run.sha}")
            return 0
        if uses in ("azure/setup-helm", "hashicorp/setup-terraform", "docker/setup-buildx-action"):
            self.emit(f"  {uses}: provided by the runner image")
            return 0
        if uses == "actions/setup-python":
            version = with_.get("python-version", "3.11")
            if version not in PYTHON_VERSIONS:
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
            return self.setup_pnpm(with_.get("version", ""), env)
        if uses == "helm/kind-action":
            return self.kind_action(with_, env)
        if uses == "anchore/sbom-action":
            return self.sbom_action(with_, env)
        if uses == "aquasecurity/trivy-action":
            cmd = ["trivy", "image", "--format", with_.get("format", "table")]
            if with_.get("ignore-unfixed") == "true":
                cmd.append("--ignore-unfixed")
            for key, flag in (("vuln-type", "--pkg-types"), ("severity", "--severity"), ("exit-code", "--exit-code"),
                              ("scanners", "--scanners")):  # fmt: skip
                if with_.get(key):
                    cmd += [flag, with_[key]]
            if with_.get("output"):
                cmd += ["--output", with_["output"]]
            return self.exec(cmd + [with_["image-ref"]], env, workdir)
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
        path = ":".join(self.path_prefix + [self.base_path])
        actual = sh(["docker", "exec", "-e", f"PATH={path}", self.container, *cmd], capture_output=True).stdout.strip()
        self.emit(f"  {cmd[0]} {actual} (workflow wants {expected})")
        return 0 if node_version_matches(actual, expected) else 1

    def setup_pnpm(self, wanted: str, env: dict[str, str]) -> int:
        """The image ships PNPM_IMAGE_VERSION; any other version is installed job-locally."""
        if wanted and not node_version_matches(PNPM_IMAGE_VERSION, wanted):
            prefix = f"/opt/hostedtoolcache/pnpm/{wanted}"
            code = self.exec(["npm", "install", "-g", f"pnpm@{wanted}", "--prefix", prefix], env, self.ws)
            if code != 0:
                return code
            self.path_prefix.insert(0, f"{prefix}/bin")
        return self.require_version(["pnpm", "--version"], wanted, env)

    def kind_action(self, with_: dict[str, str], env: dict[str, str]) -> int:
        unknown = set(with_) - KIND_ACTION_KEYS
        if unknown:
            raise Unsupported(f"helm/kind-action inputs not modelled: {sorted(unknown)}")
        installed = sh(["docker", "exec", self.container, "kind", "version"], capture_output=True).stdout.strip()
        wanted = with_.get("version", "")
        if wanted and f"kind {wanted} " not in f"{installed} ":
            self.emit(f"  helm/kind-action: runner image has {installed!r}, workflow wants {wanted}")
            return 1
        if with_.get("install_only") == "true":
            self.emit(f"  helm/kind-action: install_only; {installed} provided by the runner image")
            return 0
        command = kind_create_command(with_)
        code = self.exec(command, env, self.ws)
        if code == 0:
            self.kind_clusters.append(command[command.index("--name") + 1])
        return code

    def sbom_action(self, with_: dict[str, str], env: dict[str, str]) -> int:
        code = self.exec(sbom_command(with_), env, self.ws)
        output = with_.get("output-file")
        if code == 0 and output and with_.get("upload-artifact", "true") != "false":
            return self.upload({"name": with_.get("artifact-name") or Path(output).name, "path": output})
        return code

    def sync_container_local_outputs(self) -> None:
        """Copy container-volume output dirs to the host worktree so uploads and --keep see them."""
        for d in CONTAINER_LOCAL_OUTPUT_DIRS:
            host = self.ws / d
            host.mkdir(parents=True, exist_ok=True)
            sh(["docker", "cp", f"{self.container}:{self.ws / d}/.", str(host)], capture_output=True)

    def stage_container_paths(self, pattern: str) -> list[Path]:
        """Absolute upload paths (e.g. /tmp/x.json) live on the job container, not the host: copy them out."""
        listed = sh(
            [
                "docker",
                "exec",
                self.container,
                "bash",
                "-c",
                'shopt -s nullglob globstar; for f in $1; do printf "%s\\n" "$f"; done',
                "_",
                pattern,
            ],
            capture_output=True,
        ).stdout.splitlines()
        # Mirror each absolute path under one stage root so upload()'s common ancestor matches the
        # least common ancestor actions/upload-artifact uses (e.g. phases/ stays at the artifact root).
        stage = self.tmp / "upload-abs"
        found: list[Path] = []
        for remote in listed:
            local = stage / Path(remote).relative_to("/")
            shutil.rmtree(local, ignore_errors=True) if local.is_dir() else local.unlink(missing_ok=True)
            local.parent.mkdir(parents=True, exist_ok=True)
            copied = sh(["docker", "cp", f"{self.container}:{remote}", str(local)], capture_output=True)
            if copied.returncode != 0:
                continue
            found += [f for f in local.rglob("*") if f.is_file()] if local.is_dir() else [local]
        return found

    def upload(self, with_: dict[str, str]) -> int:
        self.sync_container_local_outputs()
        name = with_.get("name", "artifact")
        files: list[Path] = []
        for pattern in [p.strip() for p in with_.get("path", "").splitlines() if p.strip()]:
            if pattern.startswith("/") and not Path(pattern).is_relative_to(self.ws):
                files += self.stage_container_paths(pattern)
                continue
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
        if self.run.local:
            local_platform.mark_artifact(dest, self.run.run_id)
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
        for cluster in self.kind_clusters:  # only clusters this job created
            sh(["docker", "exec", self.container, "kind", "delete", "cluster", "--name", cluster], capture_output=True)
            self.emit(f"teardown: deleted kind cluster {cluster}")
        sh(["docker", "rm", "-f", self.container, *self.services], capture_output=True)
        sh(["docker", "volume", "rm", "-f", f"{self.container}-node-modules"], capture_output=True)
        for i in range(len(CONTAINER_LOCAL_OUTPUT_DIRS)):
            sh(["docker", "volume", "rm", "-f", f"{self.container}-out{i}"], capture_output=True)
        if not self.run.args.keep:
            sh(["git", "worktree", "remove", "--force", str(self.ws)], cwd=ROOT, capture_output=True)
        self.log.close()


def kind_create_command(with_: dict[str, str]) -> list[str]:
    """``kind create cluster`` arguments for helm/kind-action inputs (defaults as the action)."""
    command = ["kind", "create", "cluster", "--name", with_.get("cluster_name") or "chart-testing"]
    for key, flag in (("node_image", "--image"), ("config", "--config")):
        if with_.get(key):
            command += [flag, with_[key]]
    return command + ["--wait", with_.get("wait") or "60s"]


def sbom_command(with_: dict[str, str]) -> list[str]:
    """``syft`` arguments for anchore/sbom-action inputs."""
    unknown = set(with_) - SBOM_ACTION_KEYS
    if unknown:
        raise Unsupported(f"anchore/sbom-action inputs not modelled: {sorted(unknown)}")
    if with_.get("image") and with_.get("path"):
        raise Unsupported("anchore/sbom-action: image and path are mutually exclusive")
    source = with_["image"] if with_.get("image") else f"dir:{with_.get('path') or '.'}"
    output = f"{with_.get('format') or 'spdx-json'}" + (f"={with_['output-file']}" if with_.get("output-file") else "")
    return ["syft", source, "-o", output]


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
        print(
            "containers already publish host ports and would collide with job stacks "
            f"(hosted jobs start on an empty VM): {names}\n"
            "Wait for them to finish and retry (exit 75), or stop your own with "
            "scripts/ci/run_local_pipeline.sh down.",
            file=sys.stderr,
        )
        raise SystemExit(BUSY_PORTS_EXIT)
    if args.cold_cache:
        # Hosted jobs build with an empty layer cache; a warm local cache can keep stale
        # `apt-get upgrade` layers and make image scans disagree with hosted results.
        print("pruning Docker build cache (--cold-cache) ...", flush=True)
        sh(["docker", "builder", "prune", "-af"], check=True, capture_output=True)
    context = runner_context_digest()
    inspected = sh(
        ["docker", "image", "inspect", "-f", '{{index .Config.Labels "' + CONTEXT_LABEL + '"}}', IMAGE],
        capture_output=True,
    )
    if args.build_image or inspected.returncode != 0 or inspected.stdout.strip() != context:
        # An image built from an older Dockerfile lacks tools the workflows now need.
        print(f"building runner image {IMAGE} ...", flush=True)
        build = ["docker", "build", "-q", "--label", f"{CONTEXT_LABEL}={context}", "-t", IMAGE, str(RUNNER_DOCKERFILE)]
        sh(build, check=True, capture_output=True)


def runner_context_digest() -> str:
    """sha256 over the runner image build context, so a changed Dockerfile forces a rebuild."""
    digest = hashlib.sha256()
    for path in sorted(p for p in RUNNER_DOCKERFILE.rglob("*") if p.is_file()):
        digest.update(path.relative_to(RUNNER_DOCKERFILE).as_posix().encode() + b"\0" + path.read_bytes() + b"\0")
    return digest.hexdigest()


def expand_matrix(strategy: dict[str, Any], ctx: dict[str, Any], status: dict[str, bool]) -> list[dict[str, Any]]:
    """Job instances for ``strategy.matrix`` with GitHub's include/exclude semantics.

    ``fail-fast`` is applied by the caller; ``max-parallel`` is ignored (instances run sequentially).
    """
    extra = set(strategy) - STRATEGY_KEYS
    if extra:
        raise Unsupported(f"strategy keys not modelled: {sorted(extra)}")

    def structured(value: Any, what: str) -> Any:
        if isinstance(value, str):
            whole = re.fullmatch(r"\s*\$\{\{(.*)\}\}\s*", value, flags=re.S)
            value = Expr(whole.group(1), ctx, status).evaluate() if whole else render(value, ctx, status)
            if isinstance(value, str):
                try:
                    value = json.loads(value)
                except json.JSONDecodeError as error:
                    raise Unsupported(f"{what} is not valid JSON: {error}") from error
        return value

    matrix = structured(strategy.get("matrix"), "matrix")
    if not isinstance(matrix, dict):
        raise Unsupported("strategy.matrix must be a mapping or a fromJSON() string")
    include = structured(matrix.get("include") or [], "matrix.include")
    exclude = structured(matrix.get("exclude") or [], "matrix.exclude")
    dims = {k: structured(v, f"matrix.{k}") for k, v in matrix.items() if k not in ("include", "exclude")}
    if not all(isinstance(v, list) for v in dims.values()):
        raise Unsupported("matrix dimensions must be lists")
    combos = [dict(zip(dims, values)) for values in itertools.product(*dims.values())] if dims else []
    combos = [c for c in combos if not any(all(k in c and c[k] == v for k, v in e.items()) for e in exclude)]
    appended = []
    for entry in include:
        matched = False
        for combo in combos:
            if all(combo[k] == entry[k] for k in entry if k in dims):
                matched = True
                combo.update({k: v for k, v in entry.items() if k not in dims})
        if not matched:
            appended.append(dict(entry))
    combos += appended
    if not combos:
        raise Unsupported("strategy.matrix produced no job instances")
    return combos


def matrix_label(job_id: str, combo: dict[str, Any]) -> str:
    return f"{job_id} ({', '.join(_to_text(v) for v in combo.values())})"


def resolve_call_inputs(callee: dict[str, Any], spec: dict[str, Any], ctx: dict[str, Any], status: dict[str, bool]):
    """Inputs for a called workflow: ``with:`` over the callee's declared defaults, coerced by type."""
    extra = set(spec) - CALL_JOB_KEYS
    if extra:
        raise Unsupported(f"reusable workflow call keys not modelled: {sorted(extra)}")
    on = workflow_on(callee)
    if not isinstance(on, dict) or "workflow_call" not in on:
        raise Unsupported(f"{spec['uses']} does not declare on.workflow_call")
    call = on["workflow_call"] or {}
    if call.get("outputs"):
        raise Unsupported(f"{spec['uses']} declares workflow_call outputs; not modelled")
    secrets = spec.get("secrets")
    if isinstance(secrets, dict):
        for value in secrets.values():
            render(value, ctx, status)  # a secrets.* reference raises Unsupported
    elif secrets not in (None, "inherit"):
        raise Unsupported("secrets: must be 'inherit' or a mapping")
    # `secrets: inherit` is accepted only because no job in the callee reads a secret: any
    # secrets.* expression there still fails closed in Expr.
    declared = call.get("inputs") or {}
    unknown = set(spec.get("with") or {}) - set(declared)
    if unknown:
        raise Unsupported(f"with: keys not declared by {spec['uses']}: {sorted(unknown)}")
    inputs: dict[str, Any] = {}
    for name, decl in declared.items():
        decl = decl or {}
        kind = decl.get("type", "string")
        given = (spec.get("with") or {}).get(name, decl.get("default"))
        value = render(given, ctx, status)
        if kind == "boolean":
            inputs[name] = value in (True, "true")
        elif kind == "number":
            inputs[name] = 0 if value in (None, "") else (float(value) if "." in str(value) else int(value))
        else:
            inputs[name] = _to_text(value)
    return inputs


def run_called_workflow(
    run: Run, job_id: str, spec: dict[str, Any], report: dict[str, dict[str, Any]], label: str
) -> str:
    match = re.fullmatch(r"\./(\.github/workflows/[A-Za-z0-9_.-]+\.ya?ml)", str(spec["uses"]))
    if not match:
        raise Unsupported(f"only local reusable workflows (./.github/workflows/x.yml) are modelled: {spec['uses']}")
    callee = yaml.safe_load(git("show", f"{run.sha}:{match.group(1)}"))
    status = {"failed": False}
    ctx = run.context(job_id, {})
    child = copy.copy(run)
    child.workflow = callee
    child.call_inputs = resolve_call_inputs(callee, spec, ctx, status)
    child.prefix = f"{run.prefix}{job_id}--"
    child.results = {}
    run_jobs(child, child.order([]), report, f"{label}{job_id} / ")
    return "failure" if any(r["result"] == "failure" for r in child.results.values()) else "success"


def run_matrix_job(run: Run, job_id: str, spec: dict[str, Any], report: dict[str, dict[str, Any]], label: str) -> str:
    if spec.get("outputs"):
        raise Unsupported("outputs on a matrix job are not modelled")
    status = {"failed": False}
    ctx = run.context(job_id, {})
    strategy = spec["strategy"]
    combos = expand_matrix(strategy, ctx, status)
    fail_fast = render(strategy.get("fail-fast", True), ctx, status) not in (False, "false")
    failed = False
    for index, combo in enumerate(combos):
        name = f"{label}{matrix_label(job_id, combo)}"
        if failed and fail_fast:
            report[name] = {"result": "cancelled", "seconds": 0}
            print(f"  cancelled {name} (fail-fast)")
            continue
        started = time.monotonic()
        print(f"  ... {name}", flush=True)
        result = "failure"
        try:
            result = Job(run, job_id, combo, index).execute()
        except Unsupported as error:
            print(f"      unsupported: {error}")
        except Exception as error:  # noqa: BLE001 - a broken instance must be reported, not crash the run
            print(f"      error: {type(error).__name__}: {error}")
        report[name] = {"result": result, "seconds": round(time.monotonic() - started)}
        print(f"  {result:8s} {name} ({report[name]['seconds']}s)")
        failed = failed or result == "failure"
    return "failure" if failed else "success"


def run_jobs(run: Run, order: list[str], report: dict[str, dict[str, Any]], label: str = "") -> None:
    """Run jobs in order. ``run.results`` feeds ``needs``; ``report`` collects every entry for the summary."""
    for job_id in order:
        spec = run.workflow["jobs"][job_id]
        started = time.monotonic()
        name = f"{label}{job_id}"
        if run.args.no_needs:
            for need in run.needs(job_id):
                run.results.setdefault(need, {"result": "success", "assumed": True})
        needs_failed = any(run.results.get(n, {}).get("result") != "success" for n in run.needs(job_id))
        outputs: dict[str, str] = {}
        job = None
        hosted_only_reason = HOSTED_ONLY_JOBS.get(Path(run.args.workflow).name, {}).get(job_id)
        if hosted_only_reason:
            print(f"  hosted-only {name}: {hosted_only_reason}; never executed locally")
            run.results[job_id] = {"result": "hosted-only", "seconds": 0}
            report[name] = {"result": "hosted-only", "seconds": 0, "reason": hosted_only_reason}
            continue
        substituted = local_platform.SUBSTITUTED_JOBS.get(job_id) if run.local else None
        if substituted:
            print(f"  skipped {name}: {substituted}")
            run.results[job_id] = {"result": "skipped", "seconds": 0}
            report[name] = {"result": "skipped", "seconds": 0, "reason": f"--local-platform: {substituted}"}
            continue
        if getattr(run.args, "allow_missing_secrets", False):
            blanked = sorted(set(secret_references(spec)))
            if blanked:
                run.blanked_secrets[name] = blanked
                print(f"  {name}: secrets blanked (--allow-missing-secrets): {', '.join(blanked)}")
        try:
            if not condition(spec.get("if"), run.context(job_id, {}), {"failed": needs_failed}):
                result = "skipped"
            elif "uses" in spec:
                print(f"  ... {name} (reusable workflow {spec['uses']})", flush=True)
                result = run_called_workflow(run, job_id, spec, report, label)
            elif "strategy" in spec:
                result = run_matrix_job(run, job_id, spec, report, label)
            else:
                print(f"  ... {name}", end="", flush=True)
                job = Job(run, job_id)
                result = job.execute()
                outputs = job.outputs
                print("\r", end="")
        except Unsupported as error:
            result = "failure"
            print(f"\n      unsupported: {error}", end="")
        except Exception as error:  # noqa: BLE001 - a broken job must be reported, not crash the run
            result = "failure"
            print(f"\n      error: {type(error).__name__}: {error}", end="")
        seconds = round(time.monotonic() - started)
        run.results[job_id] = {"result": result, "seconds": seconds}
        if outputs:
            run.results[job_id]["outputs"] = outputs
        report[name] = run.results[job_id]
        print(f"  {result:8s} {name} ({seconds}s)")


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
    parser.add_argument("--run-id", help="run id (local-<name>); default local-<timestamp>")
    parser.add_argument("--build-image", action="store_true", help="rebuild the runner image first")
    parser.add_argument("--cold-cache", action="store_true", help="prune Docker build cache first (hosted parity)")
    parser.add_argument(
        "--allow-missing-secrets",
        action="store_true",
        help="evaluate secrets.* as unset (empty), as GitHub does for unconfigured secrets; recorded in the summary",
    )
    parser.add_argument(
        "--local-platform",
        action="store_true",
        help="LOCAL NON-EVIDENCE mode for team-0-first-supported-platform-release-v1.yml: local registry and "
        "throwaway key pair instead of GHCR and keyless cosign; every artifact is marked local_docker",
    )
    parser.add_argument(
        "--github-token-from-gh",
        action="store_true",
        help="expose `gh auth token` as github.token (read-only API calls such as exact-SHA run inventory); "
        "never combined with --local-platform; redacted from logs",
    )
    parser.add_argument("--local-registry-port", type=int, default=local_platform.DEFAULT_REGISTRY_PORT)
    parser.add_argument(
        "--lock-timeout", type=float, default=7200, help="seconds to wait for /tmp/dataobs-local-ci.lock (default 7200)"
    )
    parser.add_argument("--list", action="store_true", help="list jobs and exit")
    parser.add_argument("-v", "--verbose", action="store_true", help="stream step output")
    args = parser.parse_args()
    if args.list:
        for job_id, job in yaml.safe_load((ROOT / args.workflow).read_text())["jobs"].items():
            print(f"{job_id:40s} {job.get('name', '')}")
        return 0
    if Path(args.workflow).name in HOSTED_ONLY_WORKFLOWS:
        print(
            f"{args.workflow} is hosted-only and is never executed locally: {HOSTED_ONLY_WORKFLOWS[Path(args.workflow).name]}"
        )
        return 2
    if args.local_platform:
        if Path(args.workflow).name != local_platform.WORKFLOW_NAME:
            print(f"--local-platform only supports {local_platform.WORKFLOW_NAME}", file=sys.stderr)
            return 2
        if args.event != "workflow_dispatch":
            print("--local-platform requires --event workflow_dispatch (the workflow's only trigger)", file=sys.stderr)
            return 2
        args.allow_missing_secrets = True  # GITHUB_TOKEN etc. are never available locally
    if args.github_token_from_gh and args.local_platform:
        print("--github-token-from-gh cannot be combined with --local-platform", file=sys.stderr)
        return 2
    try:
        with local_lock.held(args.lock_timeout):
            return execute(args)
    except local_lock.LockTimeout as error:
        print(f"local CI lock: {error}", file=sys.stderr)
        return 2


def execute(args: argparse.Namespace) -> int:
    preflight(args)
    run = Run(args)
    if args.github_token_from_gh:
        token = sh(["gh", "auth", "token"], capture_output=True)
        if token.returncode != 0 or not token.stdout.strip():
            print("gh auth token failed; run `gh auth login`", file=sys.stderr)
            return 2
        run.github_token = token.stdout.strip()
    order = run.order(args.jobs)
    print(f"local CI {run.run_id}: {args.workflow} @ {run.sha[:12]} ({run.sha_source})")
    print(f"event={run.event_name} base={run.base[:12]} jobs={len(order)} logs={run.logs.relative_to(ROOT)}")
    report: dict[str, dict[str, Any]] = {}
    if args.local_platform:
        run.local = local_platform.LocalPlatform(run.run_id, IMAGE, args.local_registry_port)
        print(
            "LOCAL NON-EVIDENCE MODE: local registry + throwaway key pair; artifacts are marked local_docker "
            "and release validators reject them"
        )
        try:
            run.local.start()
            run_jobs(run, order, report)
        except local_platform.LocalPlatformError as error:
            print(f"--local-platform: {error}", file=sys.stderr)
            return 2
        finally:
            run.local.stop()
    else:
        run_jobs(run, order, report)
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
        "results": report,
        # Non-empty means secrets.* were evaluated as unset: such results never equal hosted ones.
        "blanked_secrets": run.blanked_secrets,
        "hosted_only_jobs": sorted(j for j, r in report.items() if r["result"] == "hosted-only"),
    }
    if run.local:
        summary.update(run.local.summary())
        summary["note"] = "LOCAL NON-EVIDENCE: local registry and throwaway key pair. Cannot certify a release."
    (run.dir / "summary.json").write_text(json.dumps(summary, indent=2))
    failed = [j for j, r in report.items() if r["result"] == "failure"]
    print(f"summary: {run.dir.relative_to(ROOT)}/summary.json; failed: {failed or 'none'}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

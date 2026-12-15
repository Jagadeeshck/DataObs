"""--local-platform: substitutions are explicit, local-only and never reachable from the hosted path (no Docker)."""

import importlib.util
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("local_ci_lp", ROOT / "scripts/ci/local_ci.py")
local_ci = importlib.util.module_from_spec(spec)
spec.loader.exec_module(local_ci)
lp = local_ci.local_platform
SHIM = ROOT / "scripts/ci/local-platform-shims/cosign"


def make_platform(tmp_path, monkeypatch):
    monkeypatch.setattr(lp.tempfile, "tempdir", str(tmp_path))
    monkeypatch.setattr(lp, "_docker", lambda *a, **k: subprocess.CompletedProcess(a, 0, "", ""))
    # stop() lists and deletes Kind clusters through _docker_free; unpatched, a test run deletes a live local
    # platform trial's real cluster on the same host.
    monkeypatch.setattr(lp, "_docker_free", lambda *a, **k: subprocess.CompletedProcess(a, 0, "", ""))
    return lp.LocalPlatform("local-t", "img", 55999)


def test_keys_live_outside_the_repository_and_are_removed(tmp_path, monkeypatch):
    platform = make_platform(tmp_path, monkeypatch)
    assert not platform.keys.resolve().is_relative_to(ROOT)
    (platform.keys / "cosign.key").write_text("throwaway")
    platform.stop()
    assert not platform.keys.exists()


def test_env_points_at_local_registry_and_marks_the_job(tmp_path, monkeypatch):
    platform = make_platform(tmp_path, monkeypatch)
    env = platform.env()
    assert env["STAGING_REGISTRY"] == "localhost:55999/dataobs-staging"
    assert env["DATAOBS_ENVIRONMENT_CLASS"] == "local_docker"
    assert env["DATAOBS_HOSTED_PRODUCT_VALIDATION"] == "false"
    ref = env["GITHUB_WORKFLOW_REF"]
    assert re.match(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/\.github/workflows/[A-Za-z0-9_.-]+\.ya?ml@refs/\S+$", ref)
    assert ref.endswith("@refs/local-docker/local-t")  # never a hosted ref (refs/heads|tags|pull)
    assert platform.summary()["hosted_product_validation"] is False and platform.summary()["non_evidence"] is True
    platform.stop()


def test_local_actions_never_push_or_authenticate(tmp_path, monkeypatch):
    platform = make_platform(tmp_path, monkeypatch)
    log = []
    assert platform.action("docker/login-action", {"password": "x"}, log.append) is None
    assert platform.action("sigstore/cosign-installer", {}, log.append) is None
    build = platform.action(
        "docker/build-push-action",
        {"context": ".", "file": "Dockerfile.api", "load": "true", "push": "false", "tags": "t:api"},
        log.append,
    )
    assert build[:4] == ["docker", "buildx", "build", "--load"] and "push" not in " ".join(build)
    with pytest.raises(lp.LocalPlatformError):
        platform.action("docker/build-push-action", {"push": "true"}, log.append)
    with pytest.raises(lp.LocalPlatformError):
        platform.action("softprops/action-gh-release", {}, log.append)
    platform.stop()


def fake_job(local):
    job = object.__new__(local_ci.Job)
    job.run = SimpleNamespace(local=local)
    job.status = {"failed": False}
    job.emit = lambda _t: None
    job.env = lambda *a, **k: {}
    job.ws = ROOT
    return job


@pytest.mark.parametrize("action", sorted(lp.LOCAL_ACTIONS))
def test_hosted_path_still_refuses_the_substituted_actions(action):
    step = {"uses": f"{action}@v1", "with": {}}
    with pytest.raises(local_ci.Unsupported, match="hosted-only"):
        fake_job(None).action(step, {}, {}, Path("o"), Path("e"), ROOT)


def test_unrelated_hosted_only_actions_stay_refused_in_local_mode(tmp_path, monkeypatch):
    platform = make_platform(tmp_path, monkeypatch)
    for action in ("softprops/action-gh-release", "actions/github-script", "docker/metadata-action"):
        with pytest.raises(local_ci.Unsupported, match="hosted-only"):
            fake_job(platform).action({"uses": f"{action}@v1"}, {}, {}, Path("o"), Path("e"), ROOT)
    platform.stop()


def test_substitution_set_is_exactly_the_documented_one():
    assert lp.LOCAL_ACTIONS == {"docker/login-action", "docker/build-push-action", "sigstore/cosign-installer"}
    assert set(lp.SUBSTITUTED_JOBS) == {"cleanup"}
    assert set(local_ci.HOSTED_ONLY_ACTIONS) >= lp.LOCAL_ACTIONS  # still hosted-only by default


@pytest.mark.parametrize(
    "argv, code",
    [
        (["--local-platform", "--workflow", ".github/workflows/ci.yml", "--event", "workflow_dispatch"], 2),
        (
            ["--local-platform", "--workflow", ".github/workflows/" + lp.WORKFLOW_NAME],
            2,
        ),  # default event is not dispatch
    ],
)
def test_local_platform_is_refused_for_other_workflows_and_events(monkeypatch, argv, code):
    monkeypatch.setattr(sys, "argv", ["local_ci.py", *argv])
    assert local_ci.main() == code


def test_artifact_marking_covers_sidecar_and_final_document_only(tmp_path):
    (tmp_path / "other.json").write_text(json.dumps({"checksummed": True}))
    (tmp_path / "supported-platform.json").write_text(json.dumps({"evidence_class": "hosted", "status": "pass"}))
    lp.mark_artifact(tmp_path, "local-1")
    assert json.loads((tmp_path / "other.json").read_text()) == {"checksummed": True}  # hash chains untouched
    final = json.loads((tmp_path / "supported-platform.json").read_text())
    assert final["evidence_class"] == "local_docker" and final["non_evidence"] is True
    marker = json.loads((tmp_path / lp.MARKER_FILE).read_text())
    assert marker["environment_class"] == "local_docker" and marker["hosted_product_validation"] is False


def test_uploads_are_marked_only_in_local_mode():
    source = (ROOT / "scripts/ci/local_ci.py").read_text()
    assert "if self.run.local:\n            local_platform.mark_artifact" in source


@pytest.fixture
def stub(tmp_path):
    real = tmp_path / "cosign.real"
    real.write_text('#!/usr/bin/env bash\nprintf "%s\\n" "$*" > "$STUB_OUT"\n')
    real.chmod(0o755)
    return real


def shim(args, stub, tmp_path, local=True):
    env = {
        **os.environ,
        "DATAOBS_COSIGN_REAL": str(stub),
        "DATAOBS_LOCAL_COSIGN_KEY": "/k/cosign.key",
        "DATAOBS_LOCAL_COSIGN_PUB": "/k/cosign.pub",
        "STUB_OUT": str(tmp_path / "out"),
    }
    if local:
        env.update(DATAOBS_LOCAL_PLATFORM="1", DATAOBS_ENVIRONMENT_CLASS="local_docker")
    result = subprocess.run([str(SHIM), *args], env=env, capture_output=True, text=True)
    out = (tmp_path / "out").read_text().strip() if (tmp_path / "out").exists() else ""
    return result, out


def test_shim_refuses_outside_local_platform_mode(stub, tmp_path):
    result, out = shim(["sign", "--yes", "r@sha256:x"], stub, tmp_path, local=False)
    assert result.returncode == 2 and out == ""


def test_shim_signs_with_key_no_tlog_and_local_annotations(stub, tmp_path):
    _, out = shim(["sign", "--yes", "localhost:1/a@sha256:x"], stub, tmp_path)
    assert "--key /k/cosign.key" in out and "--tlog-upload=false" in out
    assert "environment_class=local_docker" in out and "hosted_product_validation=false" in out


def test_shim_verify_drops_keyless_identity_and_requires_local_annotations(stub, tmp_path):
    _, out = shim(
        [
            "verify",
            "r@sha256:x",
            "--certificate-identity",
            "https://github.com/x",
            "--certificate-oidc-issuer=https://i",
        ],
        stub,
        tmp_path,
    )
    assert "certificate" not in out and "--key /k/cosign.pub" in out and "environment_class=local_docker" in out


def test_shim_rejects_unknown_subcommands(stub, tmp_path):
    result, _ = shim(["login"], stub, tmp_path)
    assert result.returncode == 2


def test_github_token_is_redacted_in_logs_and_absent_from_context_by_default(tmp_path):
    assert local_ci.Run.github_token == ""
    job = object.__new__(local_ci.Job)
    job.run = SimpleNamespace(github_token="gho_secretvalue", masks=set(), args=SimpleNamespace(verbose=False))
    job.key = "j"
    job.log = (tmp_path / "log").open("w")
    job.emit("token is gho_secretvalue here")
    job.log.close()
    assert "gho_secretvalue" not in (tmp_path / "log").read_text()


def test_github_token_flag_is_refused_with_local_platform(monkeypatch, capsys):
    argv = ["local_ci.py", "--local-platform", "--github-token-from-gh", "--event", "workflow_dispatch"]
    monkeypatch.setattr(sys, "argv", [*argv, "--workflow", ".github/workflows/" + lp.WORKFLOW_NAME])
    assert local_ci.main() == 2
    assert "cannot be combined" in capsys.readouterr().err


def test_kind_shim_patches_a_copy_and_uses_node_reachable_registry():
    shim = (Path(__file__).resolve().parents[2] / "scripts/ci/local-platform-shims/kind").read_text()
    assert 'config_path = "/etc/containerd/certs.d"' in shim
    assert "hosts.toml" in shim and "docker network connect" in shim
    assert 'cat "${args[$((i + 1))]}" >"$patched"' in shim  # patches a copy, never the checked-in config
    assert 'if [[ "${DATAOBS_LOCAL_PLATFORM:-}" != "1"' in shim  # inert outside local mode


def _lock_module():
    spec = importlib.util.spec_from_file_location(
        "local_lock", Path(__file__).resolve().parents[2] / "scripts/ci/local_lock.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_lock_is_exclusive_names_owner_and_releases(tmp_path):
    lock = _lock_module()
    path = tmp_path / "x.lock"
    with lock.held(1, path):
        assert f"pid={os.getpid()} " in (path / "owner").read_text()
        with pytest.raises(lock.LockTimeout, match="held by: session="):
            lock.acquire(0.2, path, retry=0.05, log=lambda *_: None)
    assert not path.exists()


def test_release_never_removes_a_foreign_lock(tmp_path):
    lock = _lock_module()
    path = tmp_path / "y.lock"
    path.mkdir()
    (path / "owner").write_text("session=other pid=1 started=x\n")
    lock.release(path)
    assert path.exists()


def test_stop_removes_only_platform_resources_this_run_created(monkeypatch):
    module = lp
    calls = []
    monkeypatch.setattr(module, "_kind_clusters", lambda: {"old", "dataobs-platform"})
    monkeypatch.setattr(module, "_platform_containers", lambda: {"dataobs-platform-es", "dataobs-platform-keycloak"})
    monkeypatch.setattr(module, "_docker_free", lambda args: calls.append(args))
    monkeypatch.setattr(module, "_docker", lambda args, **_: calls.append(["docker", *args]))
    platform = module.LocalPlatform.__new__(module.LocalPlatform)
    platform.registry_name, platform.keys, platform.started = "reg", Path("/nonexistent-lpt"), True
    platform.preexisting_clusters, platform.preexisting_containers = {"old"}, {"dataobs-platform-keycloak"}
    platform.stop()
    assert ["kind", "delete", "cluster", "--name", "dataobs-platform"] in calls
    assert not any("old" in c for c in calls)
    assert ["docker", "rm", "-f", "-v", "dataobs-platform-es"] in calls


def test_kind_node_containers_are_not_platform_containers(monkeypatch):
    module = lp
    names = (
        "dataobs-platform-control-plane\ndataobs-platform-worker2\ndataobs-platform-es\ndataobs-platform-es-restore\n"
    )
    monkeypatch.setattr(module, "_docker", lambda args, **_: SimpleNamespace(stdout=names, returncode=0))
    assert module._platform_containers() == {"dataobs-platform-es", "dataobs-platform-es-restore"}


def test_emit_honours_add_mask_like_hosted_runners():
    import io

    job = local_ci.Job.__new__(local_ci.Job)
    job.key = "j"
    job.log = io.StringIO()
    job.run = SimpleNamespace(github_token="", masks=set(), args=SimpleNamespace(verbose=False))
    job.emit("  ::add-mask::s3cr3tValue")
    job.emit("check failed | password=s3cr3tValue Release missing")
    out = job.log.getvalue()
    assert "s3cr3tValue" not in out
    assert "::add-mask::***" in out and "password=***" in out


def test_rm_shim_only_tolerates_empty_registered_mount_points(tmp_path):
    shim = ROOT / "scripts/ci/local-platform-shims/rm"
    keep = tmp_path / "keep"
    keep.mkdir()
    (keep / "f").write_text("x")
    env = {**os.environ, "DATAOBS_LOCAL_OUTPUT_MOUNTS": str(tmp_path / "elsewhere")}
    # An invalid option makes the real rm fail for any uid (root cannot bypass it); the operand is not a registered
    # mount point, so the shim must preserve rm's non-zero exit.
    failed = subprocess.run([str(shim), "--dataobs-no-such-option", str(keep)], env=env, capture_output=True)
    assert failed.returncode != 0
    assert (keep / "f").exists()
    gone = tmp_path / "gone"
    gone.mkdir()
    assert subprocess.run([str(shim), "-rf", str(gone)], env=env, capture_output=True).returncode == 0
    assert not gone.exists()


def test_job_container_registers_output_mounts_for_the_rm_shim():
    source = (ROOT / "scripts/ci/local_ci.py").read_text()
    assert '"DATAOBS_LOCAL_OUTPUT_MOUNTS=" + ":".join(' in source

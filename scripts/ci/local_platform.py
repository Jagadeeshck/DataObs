"""Explicit local mode for .github/workflows/team-0-first-supported-platform-release-v1.yml.

``local_ci.py --local-platform`` swaps the three hosted-only supply-chain pieces for local stand-ins so
the digest flow (push by digest, sign, attest, verify, record) really executes on a developer machine:

* GHCR            -> a throwaway ``registry:2`` container on 127.0.0.1 (removed at the end);
* keyless cosign  -> ``cosign`` with a throwaway key pair created at runtime OUTSIDE the repository
                     (no Fulcio, no Rekor, no GitHub OIDC), via scripts/ci/local-platform-shims/cosign;
* docker/login, docker/build-push-action, sigstore/cosign-installer -> local equivalents (no credentials,
  no push by the action, cosign provided by the runner image).

Nothing produced this way is evidence. Every uploaded artifact gets LOCAL-NON-EVIDENCE.json, the final
supported-platform.json is rewritten to ``evidence_class: local_docker`` with LOCAL_MARKERS, signatures
carry local annotations, and scripts/release/local_evidence.py makes the release validators refuse all of it.
The substitution is wired only through ``--local-platform``; the hosted workflow file is untouched.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from scripts.release.local_evidence import LOCAL_MARKERS, MARKER_FILE  # noqa: E402

WORKFLOW_NAME = "team-0-first-supported-platform-release-v1.yml"
SHIMS = ROOT / "scripts/ci/local-platform-shims"
SHIMS_IN_CONTAINER = "/opt/dataobs-local-platform-shims"
KEYS_IN_CONTAINER = "/run/dataobs-local-cosign"
DEFAULT_REGISTRY_PORT = 55055  # not 5000: macOS AirPlay Receiver owns it
# Actions replaced locally. Without --local-platform the runner keeps refusing them (HOSTED_ONLY_ACTIONS).
LOCAL_ACTIONS = {"docker/login-action", "docker/build-push-action", "sigstore/cosign-installer"}
# Jobs with no local meaning: they delete GHCR package versions through the GitHub API.
SUBSTITUTED_JOBS = {
    "cleanup": "deletes GHCR package versions via the GitHub API; the local registry container is removed instead",
}
PLATFORM_FILE = "supported-platform.json"
# Third-party report formats are never rewritten.
_THIRD_PARTY_KEYS = {"bomFormat", "SchemaVersion", "Results"}


class LocalPlatformError(RuntimeError):
    pass


def _docker(args: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["docker", *args], text=True, capture_output=True, **kwargs)


def marker_document(run_id: str, artifact: str | None = None) -> dict[str, Any]:
    return {
        **LOCAL_MARKERS,
        "run_id": run_id,
        **({"artifact": artifact} if artifact else {}),
        "note": (
            "Produced by scripts/ci/local_ci.py --local-platform: local registry, throwaway key pair, "
            "no GitHub OIDC or transparency log. Not hosted exact-SHA evidence; release gates must reject it."
        ),
    }


def mark_artifact(dest: Path, run_id: str) -> None:
    """Mark one uploaded artifact directory as local non-evidence."""
    dest.mkdir(parents=True, exist_ok=True)
    (dest / MARKER_FILE).write_text(json.dumps(marker_document(run_id, dest.name), indent=2, sort_keys=True) + "\n")
    final = dest / PLATFORM_FILE
    if final.is_file():
        # supported-platform.json is never listed in any checksum map (it cannot checksum itself), so
        # rewriting it breaks no hash chain. The producer hard-codes evidence_class "hosted"; replace it.
        document = json.loads(final.read_text())
        if isinstance(document, dict) and not (_THIRD_PARTY_KEYS & set(document)):
            document["producer_evidence_class"] = document.get("evidence_class")
            document.update(LOCAL_MARKERS)
            document["evidence_class"] = LOCAL_MARKERS["environment_class"]
            document["run_id_local"] = run_id
            final.write_text(json.dumps(document, indent=2, sort_keys=True) + "\n")


LOCAL_REPOSITORY = "Jagadeeshck/DataObs"
PLATFORM_CLUSTER = "dataobs-platform"
PLATFORM_CONTAINER_PREFIX = "dataobs-platform-"


def _docker_free(args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(args, capture_output=True, text=True, check=False)


def _kind_clusters() -> set[str]:
    listed = _docker_free(["kind", "get", "clusters"])
    return {line.strip() for line in listed.stdout.splitlines() if line.strip()} if listed.returncode == 0 else set()


def _platform_containers() -> set[str]:
    """Platform-script containers (external ES, Keycloak, restore ES), excluding Kind node containers."""
    listed = _docker(["ps", "-a", "--format", "{{.Names}}", "--filter", f"name=^{PLATFORM_CONTAINER_PREFIX}"])
    names = {n.strip() for n in listed.stdout.splitlines() if n.strip()}
    return {n for n in names if not re.search(r"-(control-plane\d*|worker\d*)$", n)}


class LocalPlatform:
    def __init__(self, run_id: str, image: str, registry_port: int = DEFAULT_REGISTRY_PORT) -> None:
        self.run_id = run_id
        self.image = image
        self.port = registry_port
        self.registry_name = f"localci-{run_id}-registry"[:120]
        self.keys = Path(tempfile.mkdtemp(prefix="dataobs-local-cosign-"))
        if self.keys.resolve().is_relative_to(ROOT):
            raise LocalPlatformError("throwaway key directory must be outside the repository")
        self.public_key_sha256 = ""
        self.started = False
        self.preexisting_clusters: set[str] = set()
        self.preexisting_containers: set[str] = set()

    @property
    def registry(self) -> str:
        return f"localhost:{self.port}"

    @property
    def staging_registry(self) -> str:
        return f"{self.registry}/dataobs-staging"

    # ------------------------------------------------------------------ lifecycle
    def start(self) -> None:
        shim_check = [p for p in SHIMS.iterdir() if p.is_file() and not os.access(p, os.X_OK)]
        if shim_check:
            raise LocalPlatformError(f"shims not executable: {shim_check}")
        self.preexisting_clusters = _kind_clusters()
        self.preexisting_containers = _platform_containers()
        if self.preexisting_clusters & {PLATFORM_CLUSTER} or self.preexisting_containers:
            raise LocalPlatformError(
                f"stale platform resources from an earlier run would be reused (kind clusters "
                f"{sorted(self.preexisting_clusters)}, containers {sorted(self.preexisting_containers)}); "
                f"remove them first: kind delete cluster --name {PLATFORM_CLUSTER}; docker rm -f <containers>"
            )
        self.keys.chmod(0o700)
        user = f"{os.getuid()}:{os.getgid()}"
        generated = _docker(
            ["run", "--rm", "--user", user, "-e", "COSIGN_PASSWORD=", "-e", "HOME=/tmp", "-v", f"{self.keys}:/keys",
             "-w", "/keys", self.image, "cosign.real", "generate-key-pair"]
        )  # fmt: skip
        if generated.returncode != 0 or not (self.keys / "cosign.pub").is_file():
            raise LocalPlatformError(f"cannot generate throwaway key pair: {generated.stderr.strip()[-400:]}")
        self.public_key_sha256 = hashlib.sha256((self.keys / "cosign.pub").read_bytes()).hexdigest()
        _docker(["rm", "-f", self.registry_name])
        started = _docker(
            ["run", "-d", "--name", self.registry_name, "-p", f"127.0.0.1:{self.port}:5000", "registry:2"]
        )
        if started.returncode != 0:
            self.stop()
            raise LocalPlatformError(
                f"cannot start local registry on port {self.port}: {started.stderr.strip()[-400:]}"
            )
        self.started = True
        for _ in range(30):
            probe = _docker(["exec", self.registry_name, "wget", "-q", "-O", "-", "http://127.0.0.1:5000/v2/"])
            if probe.returncode == 0:
                return
            time.sleep(1)
        self.stop()
        raise LocalPlatformError("local registry did not become ready")

    def stop(self) -> None:
        """Remove the registry (and with it every pushed image) and shred the throwaway private key.

        A hosted VM is discarded after the job; locally, the Kind cluster and the external Elasticsearch/Keycloak
        containers that the platform scripts start would outlive the run, so remove exactly the ones this run created.
        """
        for cluster in sorted(_kind_clusters() - self.preexisting_clusters):
            _docker_free(["kind", "delete", "cluster", "--name", cluster])
        created = sorted(_platform_containers() - self.preexisting_containers)
        if created:
            _docker(["rm", "-f", "-v", *created])
        _docker(["rm", "-f", "-v", self.registry_name])
        shutil.rmtree(self.keys, ignore_errors=True)
        self.started = False

    # ------------------------------------------------------------------ job integration
    def mounts(self) -> list[str]:
        return ["-v", f"{SHIMS}:{SHIMS_IN_CONTAINER}:ro", "-v", f"{self.keys}:{KEYS_IN_CONTAINER}:ro"]

    def path_prefix(self) -> list[str]:
        return [SHIMS_IN_CONTAINER]

    def env(self) -> dict[str, str]:
        """Applied over workflow ``env:`` (so STAGING_REGISTRY points at the local registry)."""
        return {
            "STAGING_REGISTRY": self.staging_registry,
            # GitHub's shape (the producer validates it), but under a ref no hosted run can have, so the
            # provenance builder.id and signing identity of every local attestation say local-docker.
            "GITHUB_WORKFLOW_REF": f"{LOCAL_REPOSITORY}/.github/workflows/{WORKFLOW_NAME}@refs/local-docker/{self.run_id}",
            "DATAOBS_LOCAL_PLATFORM": "1",
            "DATAOBS_LOCAL_REGISTRY_NAME": self.registry_name,
            "DATAOBS_LOCAL_REGISTRY_PORT": str(self.port),
            "DATAOBS_ENVIRONMENT_CLASS": LOCAL_MARKERS["environment_class"],
            "DATAOBS_HOSTED_PRODUCT_VALIDATION": "false",
            "DATAOBS_EVIDENCE_KIND": "local",
            "DATAOBS_LOCAL_COSIGN_KEY": f"{KEYS_IN_CONTAINER}/cosign.key",
            "DATAOBS_LOCAL_COSIGN_PUB": f"{KEYS_IN_CONTAINER}/cosign.pub",
            "COSIGN_PASSWORD": "",
            "COSIGN_YES": "true",
        }

    def action(self, uses: str, with_: dict[str, str], emit: Any) -> list[str] | None:
        """Local stand-in for a hosted-only action: a command to run in the job, or None for a no-op."""
        if uses == "docker/login-action":
            emit(f"  {uses}: skipped; local registry {self.registry} needs no credentials and none were read")
            return None
        if uses == "sigstore/cosign-installer":
            emit(f"  {uses}: skipped; cosign shim (throwaway key pair, no keyless) provided by --local-platform")
            return None
        if uses == "docker/build-push-action":
            if str(with_.get("push", "false")).lower() == "true":
                raise LocalPlatformError("local mode never pushes from docker/build-push-action")
            command = ["docker", "buildx", "build", "--load"]
            if with_.get("file"):
                command += ["-f", with_["file"]]
            for tag in with_.get("tags", "").split():
                command += ["-t", tag]
            return command + [with_.get("context") or "."]
        raise LocalPlatformError(f"{uses} has no local substitute")

    def summary(self) -> dict[str, Any]:
        return {
            **LOCAL_MARKERS,
            "mode": "local-platform",
            "registry": self.registry,
            "signature": "throwaway local key pair; no keyless identity, no transparency log",
            "public_key_sha256": self.public_key_sha256,
            "substituted_actions": sorted(LOCAL_ACTIONS),
            "substituted_jobs": SUBSTITUTED_JOBS,
        }

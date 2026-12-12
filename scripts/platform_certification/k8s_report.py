#!/usr/bin/env python3
"""Build the observed-state Kubernetes report (evidence type ``kubernetes-report``) from kubectl JSON dumps.

Only observed facts and explicit checks are recorded. Nothing here marks a platform supported.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

DIGEST_IN_ID_RE = re.compile(r"sha256:[0-9a-f]{64}")
WORKLOAD_LABEL = "app.kubernetes.io/component"


def _items(document: dict[str, Any]) -> list[dict[str, Any]]:
    return list(document.get("items", []))


def _pod_summary(pod: dict[str, Any]) -> dict[str, Any]:
    spec, status = pod.get("spec", {}), pod.get("status", {})
    containers = []
    for container in spec.get("containers", []):
        security = container.get("securityContext") or {}
        observed: dict[str, Any] = next(
            (s for s in status.get("containerStatuses", []) if s.get("name") == container.get("name")), {}
        )
        match = DIGEST_IN_ID_RE.search(observed.get("imageID", ""))
        containers.append(
            {
                "name": container.get("name"),
                "image": container.get("image"),
                "image_id_digest": match.group(0) if match else None,
                "ready": bool(observed.get("ready")),
                "restart_count": observed.get("restartCount", 0),
                "privileged": bool(security.get("privileged")),
                "run_as_non_root": bool(security.get("runAsNonRoot")),
                "read_only_root_filesystem": bool(security.get("readOnlyRootFilesystem")),
                "has_resource_requests": bool((container.get("resources") or {}).get("requests")),
            }
        )
    return {
        "name": pod["metadata"]["name"],
        "component": (pod["metadata"].get("labels") or {}).get(WORKLOAD_LABEL),
        "phase": status.get("phase"),
        "host_network": bool(spec.get("hostNetwork")),
        "containers": containers,
    }


def build_report(
    *,
    version: dict[str, Any],
    nodes: dict[str, Any],
    system_pods: dict[str, Any],
    pods: dict[str, Any],
    deployments: dict[str, Any],
    jobs: dict[str, Any],
    network_policies: dict[str, Any],
    helm_status: dict[str, Any],
    expected_digests: dict[str, str],
    terminal_migration: str,
) -> dict[str, Any]:
    """Return ``{"report": ..., "checks": [...]}``. ``expected_digests`` maps component -> staged digest."""
    summaries = [_pod_summary(p) for p in _items(pods)]
    checks: list[dict[str, str]] = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        checks.append({"name": name, "state": "pass" if ok else "fail", "detail": detail})

    server = version.get("serverVersion", {})
    check(
        "kubernetes server is 1.30",
        f"{server.get('major')}.{str(server.get('minor', '')).rstrip('+')}" == "1.30",
        str(server.get("gitVersion")),
    )
    calico = [p for p in _items(system_pods) if "calico-node" in p["metadata"]["name"]]
    check(
        "calico-node running",
        bool(calico) and all(p["status"].get("phase") == "Running" for p in calico),
        f"{len(calico)} pods",
    )
    check("workload pods observed", bool(summaries), f"{len(summaries)} pods")
    not_running = [s["name"] for s in summaries if s["phase"] not in ("Running", "Succeeded")]
    check("all pods running or completed", not not_running, ", ".join(not_running))
    unready = [s["name"] for s in summaries if s["phase"] == "Running" for c in s["containers"] if not c["ready"]]
    check("all running containers ready", not unready, ", ".join(unready))
    privileged = [s["name"] for s in summaries if s["host_network"] or any(c["privileged"] for c in s["containers"])]
    check("no privileged or host-network pods", not privileged, ", ".join(privileged))
    unhardened = [
        s["name"]
        for s in summaries
        if s["phase"] == "Running"
        for c in s["containers"]
        if not (c["run_as_non_root"] and c["read_only_root_filesystem"])
    ]
    check("running containers non-root with read-only root filesystem", not unhardened, ", ".join(unhardened))
    mismatches = []
    for summary in summaries:
        expected = expected_digests.get(summary["component"] or "")
        if expected is None:
            continue
        for container in summary["containers"]:
            if container["image_id_digest"] != expected:
                mismatches.append(f"{summary['name']}:{container['image_id_digest']}!={expected}")
    seen = {s["component"] for s in summaries}
    absent = sorted(set(expected_digests) - seen)
    check("every expected component has a running pod", not absent, ", ".join(absent))
    check("running image digests equal staged digests", not mismatches, "; ".join(mismatches))
    not_available = [
        d["metadata"]["name"]
        for d in _items(deployments)
        if (d.get("status", {}).get("availableReplicas") or 0) < (d.get("spec", {}).get("replicas") or 1)
    ]
    check("deployments available", bool(_items(deployments)) and not not_available, ", ".join(not_available))
    migration_jobs = [j for j in _items(jobs) if "migration" in j["metadata"]["name"]]
    migrated = [j for j in migration_jobs if (j.get("status", {}).get("succeeded") or 0) >= 1]
    check("migration job succeeded", bool(migrated), terminal_migration)
    check("network policies present", bool(_items(network_policies)), f"{len(_items(network_policies))} policies")
    info = helm_status.get("info", {})
    check("helm release deployed", info.get("status") == "deployed", f"revision {helm_status.get('version')}")
    report = {
        "evidence_type": "kubernetes-report",
        "kubernetes": {"git_version": server.get("gitVersion"), "platform": server.get("platform")},
        "nodes": [
            {
                "name": n["metadata"]["name"],
                "kubelet_version": n["status"]["nodeInfo"].get("kubeletVersion"),
                "os_image": n["status"]["nodeInfo"].get("osImage"),
                "container_runtime": n["status"]["nodeInfo"].get("containerRuntimeVersion"),
            }
            for n in _items(nodes)
        ],
        "cni": {"calico_node_pods": len(calico)},
        "helm": {
            "release": helm_status.get("name"),
            "revision": helm_status.get("version"),
            "status": info.get("status"),
        },
        "terminal_migration": terminal_migration,
        "network_policies": sorted(p["metadata"]["name"] for p in _items(network_policies)),
        "pods": summaries,
        "expected_digests": expected_digests,
    }
    return {"report": report, "checks": checks}


def _load(directory: Path, name: str) -> dict[str, Any]:
    return json.loads((directory / name).read_text())  # type: ignore[no-any-return]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-dir", required=True, type=Path)
    parser.add_argument("--supply-chain", required=True, type=Path)
    parser.add_argument("--terminal-migration", required=True)
    parser.add_argument("--report-output", required=True, type=Path)
    parser.add_argument("--checks-output", required=True, type=Path)
    args = parser.parse_args(argv)
    supply = json.loads(args.supply_chain.read_text())
    directory = args.input_dir
    try:
        result = build_report(
            version=_load(directory, "version.json"),
            nodes=_load(directory, "nodes.json"),
            system_pods=_load(directory, "kube-system-pods.json"),
            pods=_load(directory, "pods.json"),
            deployments=_load(directory, "deployments.json"),
            jobs=_load(directory, "jobs.json"),
            network_policies=_load(directory, "networkpolicies.json"),
            helm_status=_load(directory, "helm-status.json"),
            expected_digests={c["component"]: c["digest"] for c in supply.get("components", [])},
            terminal_migration=args.terminal_migration,
        )
    except (OSError, KeyError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    args.report_output.write_text(json.dumps(result["report"], indent=2, sort_keys=True) + "\n")
    args.checks_output.write_text("".join(f"{c['state']}\t{c['name']}\t{c['detail']}\n" for c in result["checks"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Seed data before an in-place release upgrade and verify it afterwards (stdlib only, no new API routes).

``seed`` creates one tenant-A role binding through the public API (the same endpoint family ``phase_tenant`` exercises),
records its body hash, that tenant B is denied access to it, the applied Elasticsearch migrations and per-index document
counts. ``verify`` re-reads all of it. Check lines are appended as ``<state>\\t<name>\\t<detail>``. The check names are a
contract with ``scripts/release/build_upgrade_certification.py``; change both together.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import re
import secrets
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # run as a file from any cwd

from scripts.platform_certification.live_checks import (
    api,
    error_code,
    get_tokens,
    http_request,
    load_env,
    make_recorder,
    require,
    run_context,
)

MIGRATION_STATE_INDEX = "dataobs-system-migrations-v1"
SEED_FILE = "upgrade-seed.json"
OWNER, OTHER = "tenant-a", "tenant-b"
OWNER_USER, OTHER_USER = "tenant-a-admin", "tenant-b-operator"
SEED_PATH = "/api/v1/iam/role-bindings"


# --- pure logic (unit tested) -------------------------------------------------------------------------------------
def body_hash(document: Any) -> str:
    return hashlib.sha256(json.dumps(document, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def terminal_migration(applied: dict[str, str]) -> str:
    """Highest migration by its zero-padded numeric prefix. An empty set is an error, never a pass."""
    if not applied:
        raise ValueError("no applied migrations were observed")
    return sorted(applied, key=lambda mid: (int(mid.split("_", 1)[0]), mid))[-1]


def count_regressions(before: dict[str, int], after: dict[str, int]) -> list[str]:
    """Indices whose document count dropped or that disappeared. An empty ``before`` is an error, never a pass."""
    if not before:
        raise ValueError("no document counts were recorded before the upgrade")
    return sorted(i for i, n in before.items() if after.get(i, -1) < n)


def migration_drift(before: dict[str, str], after: dict[str, str]) -> list[str]:
    """Applied migrations that disappeared or whose stored checksum changed."""
    return sorted(m for m, checksum in before.items() if after.get(m) != checksum)


def additive_forward_violations(before: dict[str, str], after: dict[str, str], registry_ids: list[str]) -> list[str]:
    """Why an upgrade is not "additive forward migrations only" (empty list means it is).

    ``registry_ids`` is the executable registry order of the target. Every migration applied before must still be applied
    with an identical checksum; the applied set before must be a leading run of the registry (a missing, reordered or
    unknown id fails); the applied set after must be exactly the registry, so its terminal is the target terminal.
    """
    if not registry_ids:
        return ["the target migration registry is empty"]
    problems = [f"applied migration changed or disappeared: {m}" for m in migration_drift(before, after)]
    problems += [
        f"applied before the upgrade but not in the target registry: {m}"
        for m in sorted(set(before) - set(registry_ids))
    ]
    problems += [f"applied after but not in the target registry: {m}" for m in sorted(set(after) - set(registry_ids))]
    leading = set(registry_ids[: len(before)])
    if before and set(before) != leading:
        problems.append("migrations applied before the upgrade are not a leading run of the registry order")
    missing = [m for m in registry_ids if m not in after]
    if missing:
        problems.append(f"target registry migrations not applied: {missing}")
    return problems


def cross_tenant_denied(status: int, text: str) -> bool:
    return status == 403 and error_code(text) == "tenant_access_denied"


COMPONENT_LABEL = "app.kubernetes.io/component"
WORKLOADS = ("api", "console", "quality-worker", "pathway-worker", "kafka-observer")
DIGEST_IN_ID = re.compile(r"sha256:[0-9a-f]{64}")


def running_digests(pods: dict[str, Any]) -> dict[str, set[str]]:
    """Image digest(s) of the Running containers of each workload component, from ``kubectl get pods -o json``.

    A pod being deleted (``metadata.deletionTimestamp`` set) keeps ``phase: Running`` while it shuts down, but it is no
    longer part of the workload: ``helm --wait`` returns once the new pods are ready, before old ones are gone.
    Counting it made the post-rollback and post-re-upgrade checks race (upgrade run 50057881875). A wrong digest on a
    live pod is still a mismatch.
    """
    found: dict[str, set[str]] = {name: set() for name in WORKLOADS}
    for pod in pods.get("items", []):
        metadata = pod.get("metadata", {})
        component = metadata.get("labels", {}).get(COMPONENT_LABEL)
        if component not in found or pod.get("status", {}).get("phase") != "Running":
            continue
        if metadata.get("deletionTimestamp"):
            continue
        for container in pod["status"].get("containerStatuses", []):
            match = DIGEST_IN_ID.search(container.get("imageID", ""))
            found[component].add(match.group(0) if match else "unresolved")
    return found


def digest_mismatches(observed: dict[str, set[str]], chain: dict[str, Any]) -> list[str]:
    """Components whose running digests are not exactly the supply-chain digest. No running pod is a mismatch."""
    expected = {c["component"]: c["digest"] for c in chain["components"]}
    return sorted(c for c in WORKLOADS if observed.get(c) != {expected.get(c)})


def changed_components(source_chain: dict[str, Any], candidate_chain: dict[str, Any]) -> list[str]:
    old = {c["component"]: c["digest"] for c in source_chain["components"]}
    new = {c["component"]: c["digest"] for c in candidate_chain["components"]}
    return sorted(c for c in WORKLOADS if old.get(c) != new.get(c))


# --- Elasticsearch reads ------------------------------------------------------------------------------------------
def _es(env: dict[str, Any], method: str, path: str) -> Any:
    auth = "Basic " + base64.b64encode(f"elastic:{env['es_password']}".encode()).decode()
    status, _, text = http_request(
        method,
        f"https://{env['es_ip']}:9200{path}",
        headers={"Authorization": auth},
        context=run_context(env["ca_file"]),
    )
    require(status == 200, f"Elasticsearch {method} {path.split('?')[0]} returned {status}")
    return json.loads(text)


def applied_migrations(env: dict[str, Any]) -> dict[str, str]:
    _es(env, "POST", f"/{MIGRATION_STATE_INDEX}/_refresh")
    hits = _es(env, "GET", f"/{MIGRATION_STATE_INDEX}/_search?size=1000")["hits"]["hits"]
    return {h["_source"]["migration_id"]: str(h["_source"].get("checksum")) for h in hits}


def index_counts(env: dict[str, Any]) -> dict[str, int]:
    _es(env, "POST", "/dataobs-*/_refresh?expand_wildcards=all")
    rows = _es(env, "GET", "/_cat/indices/dataobs-*?format=json&h=index,docs.count&expand_wildcards=all")
    return {r["index"]: int(r["docs.count"] or 0) for r in rows}


# --- subcommands --------------------------------------------------------------------------------------------------
def seed(env: dict[str, Any], api_url: str, rec: Any, work_dir: Path, run_id: str) -> None:
    state_path = work_dir / SEED_FILE
    if state_path.exists():
        rec.run("seed state does not already exist", lambda: require(False, f"{SEED_FILE} already exists"))
        return
    tokens: dict[str, str] = {}
    if not rec.run(
        "tokens obtained for the seed and the cross-tenant probe", lambda: tokens.update(get_tokens(env, rec)) or "ok"
    ):
        return
    state: dict[str, Any] = {}
    unique = secrets.token_hex(4)

    def create() -> str:
        binding = {
            "issuer": env["issuer"],
            "principal_type": "user",
            "principal_id": f"upgrade-seed-{unique}",
            "tenant_id": OWNER,
            "environments": ["production"],
            "roles": ["viewer"],
            "description": "upgrade certification seed",
        }
        status, text = api(
            api_url,
            SEED_PATH,
            tokens[OWNER_USER],
            method="POST",
            tenant=OWNER,
            extra={"Idempotency-Key": f"upgrade-seed-{run_id}-{unique}"},
            body=binding,
        )
        require(status == 201, f"seed create returned {status}")
        state["binding_id"] = json.loads(text)["binding_id"]
        return "201"

    if not rec.run("seed object created through the API by the tenant administrator", create):
        return

    def read_back() -> str:
        status, text = api(api_url, f"{SEED_PATH}/{state['binding_id']}", tokens[OWNER_USER], tenant=OWNER)
        require(status == 200, f"seed read returned {status}")
        state["body_hash"] = body_hash(json.loads(text))
        return "200"

    if not rec.run("seed object readable by its tenant before the upgrade", read_back):
        return

    def denied() -> str:
        status, text = api(api_url, f"{SEED_PATH}/{state['binding_id']}", tokens[OTHER_USER], tenant=OWNER)
        require(cross_tenant_denied(status, text), f"cross-tenant read returned {status} {error_code(text)}")
        own_status, _ = api(api_url, f"{SEED_PATH}/{state['binding_id']}", tokens[OTHER_USER], tenant=OTHER)
        require(own_status == 404, f"other tenant own-scope read returned {own_status}")
        return "403 tenant_access_denied and 404 in own scope"

    rec.run("seed object denied to another tenant before the upgrade", denied)

    def record_es() -> str:
        state["migrations"] = applied_migrations(env)
        state["terminal_migration"] = terminal_migration(state["migrations"])
        state["counts"] = index_counts(env)
        require(state["counts"], "no dataobs indices found")
        return f"terminal {state['terminal_migration']}, {len(state['counts'])} indices"

    if rec.run("applied migrations and index document counts recorded before the upgrade", record_es):
        state_path.write_text(json.dumps(state, indent=2))
        state_path.chmod(0o600)


def verify(env: dict[str, Any], api_url: str, rec: Any, work_dir: Path, label: str) -> None:
    state = json.loads((work_dir / SEED_FILE).read_text())
    out: dict[str, Any] = {"label": label}
    tokens: dict[str, str] = {}
    if not rec.run(f"tokens obtained {label}", lambda: tokens.update(get_tokens(env, rec)) or "ok"):
        return
    path = f"{SEED_PATH}/{state['binding_id']}"

    def unchanged() -> str:
        status, text = api(api_url, path, tokens[OWNER_USER], tenant=OWNER)
        require(status == 200, f"seed read returned {status}")
        require(body_hash(json.loads(text)) == state["body_hash"], "seed object body changed")
        return "200, body hash equal"

    rec.run(f"seed object unchanged {label}", unchanged)

    def denied() -> str:
        status, text = api(api_url, path, tokens[OTHER_USER], tenant=OWNER)
        require(cross_tenant_denied(status, text), f"cross-tenant read returned {status} {error_code(text)}")
        return "403 tenant_access_denied"

    rec.run(f"seed object denied to another tenant {label}", denied)

    def migrations() -> str:
        from packages.elastic_store.manifest import migrations as registry

        registry_ids = [m.migration_id for m in registry()]
        after = applied_migrations(env)
        out["migrations_after"] = after
        out["terminal_migration_after"] = terminal_migration(after)
        problems = additive_forward_violations(state["migrations"], after, registry_ids)
        require(not problems, "; ".join(problems))
        require(
            out["terminal_migration_after"] == registry_ids[-1],
            f"terminal migration {out['terminal_migration_after']} is not the target registry terminal {registry_ids[-1]}",
        )
        out["migrations_applied_by_upgrade"] = [m for m in registry_ids if m not in state["migrations"]]
        return (
            f"terminal {out['terminal_migration_after']}, prior checksums identical, "
            f"{len(out['migrations_applied_by_upgrade'])} additive migration(s) since the seed"
        )

    rec.run(f"additive forward migrations only {label}", migrations)

    def counts() -> str:
        after = index_counts(env)
        out["counts_after"] = after
        lost = count_regressions(state["counts"], after)
        require(not lost, f"document counts dropped or indices lost: {lost}")
        return f"{len(state['counts'])} indices not lower"

    rec.run(f"index document counts not lower {label}", counts)

    def health() -> str:
        for route in ("/livez", "/readyz"):
            status, _ = api(api_url, route)
            require(status == 200, f"{route} returned {status}")
        status, text = api(api_url, "/readyz")
        require(json.loads(text).get("migration_status", {}).get("ready") is True, "readyz migration_status not ready")
        return "200 livez, 200 readyz with migrations ready"

    rec.run(f"health endpoints ready {label}", health)
    (work_dir / f"upgrade-verify-{label}.json").write_text(json.dumps(out, indent=2))


def _digest_cli(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="upgrade_checks.py digests")
    parser.add_argument("--expected", required=True, type=Path, help="supply-chain.json shaped file")
    args = parser.parse_args(argv)
    bad = digest_mismatches(running_digests(json.load(sys.stdin)), json.loads(args.expected.read_text()))
    if bad:
        print("running digest differs from expected for: " + ", ".join(bad), file=sys.stderr)
        return 1
    return 0


def _changed_cli(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="upgrade_checks.py changed")
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--candidate", required=True, type=Path)
    args = parser.parse_args(argv)
    changed = changed_components(json.loads(args.source.read_text()), json.loads(args.candidate.read_text()))
    print("\n".join(changed))
    return 0 if changed else 1


def is_forward_only_path(seeded: dict[str, str], registry_ids: list[str]) -> bool:
    """True when the target registry has migrations the source release never applied (additive forward migrations)."""
    return bool(registry_ids) and bool(set(registry_ids) - set(seeded))


def _forward_only_cli(argv: list[str]) -> int:
    """Exit 0 when the seeded source state lacks target migrations (forward-only), 1 otherwise or when unreadable."""
    parser = argparse.ArgumentParser(prog="upgrade_checks.py forward-only")
    parser.add_argument("--work-dir", required=True, type=Path)
    args = parser.parse_args(argv)
    from packages.elastic_store.manifest import migrations as registry

    try:
        seeded = json.loads((args.work_dir / SEED_FILE).read_text())["migrations"]
    except (OSError, ValueError, KeyError):
        return 1
    return 0 if is_forward_only_path(seeded, [m.migration_id for m in registry()]) else 1


def _not_applicable_cli(argv: list[str]) -> int:
    """Record every rollback and re-upgrade stage check as an explicit ``not_applicable`` line (never a pass)."""
    parser = argparse.ArgumentParser(prog="upgrade_checks.py not-applicable")
    parser.add_argument("--checks", required=True, type=Path)
    args = parser.parse_args(argv)
    from scripts.release.verify_upgrade_certification import forward_only_not_applicable_checks

    reason = "forward-only upgrade: additive migrations block rollback to the released version"
    with args.checks.open("a") as handle:
        for name in forward_only_not_applicable_checks():
            handle.write(f"not_applicable\t{name}\t{reason}\n")
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["forward-only"]:
        return _forward_only_cli(argv[1:])
    if argv[:1] == ["not-applicable"]:
        return _not_applicable_cli(argv[1:])
    if argv[:1] == ["digests"]:
        return _digest_cli(argv[1:])
    if argv[:1] == ["changed"]:
        return _changed_cli(argv[1:])
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["seed", "verify"])
    parser.add_argument("--work-dir", required=True, type=Path)
    parser.add_argument("--checks", required=True, type=Path)
    parser.add_argument("--api-url", default="http://127.0.0.1:18088")
    parser.add_argument("--run-id", default="0")
    parser.add_argument("--label", default="after-upgrade", help="verify: suffix of the check names")
    args = parser.parse_args(argv)
    env = load_env(args.work_dir)
    rec = make_recorder(env)
    if args.command == "seed":
        seed(env, args.api_url, rec, args.work_dir, args.run_id)
    else:
        verify(env, args.api_url, rec, args.work_dir, args.label)
    rec.write(args.checks)
    for state, name, detail in rec.lines:
        print(f"{state}: {name}" + (f" ({detail})" if state == "fail" else ""), file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

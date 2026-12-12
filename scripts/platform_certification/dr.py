#!/usr/bin/env python3
"""Bounded Elasticsearch snapshot, restore and restore-to-clean-environment drill helpers (stdlib only).

Scope is deliberately small: concrete ``dataobs-*`` indices on a single node with a shared filesystem repository.
Data streams, cross-version restore and multi-node recovery are not exercised and are not claimed.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import sys
import time
from pathlib import Path
from typing import Any

from scripts.platform_certification.live_checks import Recorder, http_request, require, run_context

MARKER_INDEX = "dataobs-cert-dr-marker"
MIGRATION_INDEX = "dataobs-system-migrations-v1"
REPOSITORY = "dataobs-cert-repo"
SNAPSHOT_PATH = "/snapshots"
INDICES = "dataobs-*"
MARKER_DOCS = 25


def marker_documents(seed: str) -> list[dict[str, Any]]:
    return [
        {"doc": i, "seed": seed, "value": hashlib.sha256(f"{seed}:{i}".encode()).hexdigest()}
        for i in range(MARKER_DOCS)
    ]


def documents_digest(documents: list[dict[str, Any]]) -> str:
    canonical = sorted(json.dumps(d, sort_keys=True, separators=(",", ":")) for d in documents)
    return hashlib.sha256("\n".join(canonical).encode()).hexdigest()


def snapshot_problems(response: dict[str, Any]) -> list[str]:
    """Reasons a create-snapshot response is not a complete success."""
    snapshot = response.get("snapshot", {})
    shards = snapshot.get("shards", {})
    problems = []
    if snapshot.get("state") != "SUCCESS":
        problems.append(f"state {snapshot.get('state')}")
    if shards.get("failed", 1) != 0 or shards.get("total", 0) == 0:
        problems.append(f"shards {shards}")
    if snapshot.get("failures"):
        problems.append("failures reported")
    return problems


class Es:
    def __init__(self, base: str, password: str, ca_file: Path) -> None:
        self.base = base.rstrip("/")
        self.context = run_context(ca_file)
        self.headers = {
            "Authorization": "Basic " + base64.b64encode(f"elastic:{password}".encode()).decode(),
            "Content-Type": "application/json",
        }

    def call(
        self, method: str, path: str, body: Any = None, *, expect: tuple[int, ...] = (200,), timeout: float = 120
    ) -> Any:
        data = json.dumps(body).encode() if body is not None else None
        status, _, text = http_request(
            method, f"{self.base}{path}", headers=self.headers, body=data, context=self.context, timeout=timeout
        )
        require(status in expect, f"{method} {path} returned {status}: {text[:160]}")
        return json.loads(text) if text.strip() else {}

    def documents(self, index: str) -> list[dict[str, Any]]:
        self.call("POST", f"/{index}/_refresh")
        hits = self.call("POST", f"/{index}/_search", {"size": 1000, "sort": [{"doc": "asc"}]})["hits"]["hits"]
        return [h["_source"] for h in hits]

    def migration_ids(self) -> list[str]:
        self.call("POST", f"/{MIGRATION_INDEX}/_refresh")
        hits = self.call("POST", f"/{MIGRATION_INDEX}/_search", {"size": 1000, "_source": False})["hits"]["hits"]
        return sorted(h["_id"] for h in hits)

    def concrete_indices(self) -> list[str]:
        return sorted(
            row["index"] for row in self.call("GET", f"/_cat/indices/{INDICES}?format=json&expand_wildcards=all")
        )


def phase_backup_restore(source: Es, rec: Recorder, run_id: str) -> dict[str, Any]:
    state: dict[str, Any] = {"snapshot": f"snap-{run_id}-{int(time.time())}"}
    seed = f"{run_id}-{int(time.time())}"

    def register() -> str:
        source.call("PUT", f"/_snapshot/{REPOSITORY}", {"type": "fs", "settings": {"location": SNAPSHOT_PATH}})
        source.call("POST", f"/_snapshot/{REPOSITORY}/_verify")
        return "fs repository registered and verified"

    if not rec.run("snapshot repository registers and verifies", register):
        return state

    def seed_data() -> str:
        documents = marker_documents(seed)
        source.call("DELETE", f"/{MARKER_INDEX}", expect=(200, 404))
        source.call("PUT", f"/{MARKER_INDEX}", {"settings": {"number_of_shards": 1, "number_of_replicas": 0}})
        for document in documents:
            source.call("PUT", f"/{MARKER_INDEX}/_doc/{document['doc']}", document, expect=(200, 201))
        state["digest"] = documents_digest(documents)
        state["migration_ids"] = source.migration_ids()
        require(state["migration_ids"], "migration ledger on the source cluster is empty")
        require(
            documents_digest(source.documents(MARKER_INDEX)) == state["digest"],
            "seeded documents do not read back identically",
        )
        return f"{MARKER_DOCS} marker documents and {len(state['migration_ids'])} migration records"

    if not rec.run("marker data is written next to the migration ledger", seed_data):
        return state

    def snapshot() -> str:
        response = source.call(
            "PUT",
            f"/_snapshot/{REPOSITORY}/{state['snapshot']}?wait_for_completion=true",
            {"indices": INDICES, "include_global_state": False, "ignore_unavailable": False},
            timeout=600,
        )
        problems = snapshot_problems(response)
        require(not problems, "; ".join(problems))
        state["snapshot_indices"] = sorted(response["snapshot"]["indices"])
        require(
            MARKER_INDEX in state["snapshot_indices"] and MIGRATION_INDEX in state["snapshot_indices"],
            "snapshot misses the marker or migration index",
        )
        return f"{len(state['snapshot_indices'])} indices, 0 failed shards"

    if not rec.run("snapshot completes with no failed shards", snapshot):
        return state

    def destroy_and_restore() -> str:
        source.call("DELETE", f"/{MARKER_INDEX}")
        source.call("GET", f"/{MARKER_INDEX}", expect=(404,))
        response = source.call(
            "POST",
            f"/_snapshot/{REPOSITORY}/{state['snapshot']}/_restore?wait_for_completion=true",
            {"indices": MARKER_INDEX, "include_global_state": False},
            timeout=600,
        )
        require(response.get("snapshot", {}).get("shards", {}).get("failed", 1) == 0, "restore reported failed shards")
        return "index deleted, then restored"

    rec.run("a deleted index is absent before and present after restore", destroy_and_restore)
    rec.run(
        "restored documents are byte-identical to the originals",
        lambda: _equal(documents_digest(source.documents(MARKER_INDEX)), state["digest"], "digest"),
    )
    return state


def _equal(actual: Any, expected: Any, label: str) -> str:
    require(actual == expected, f"{label} differs after restore")
    return f"{label} matches"


def phase_restore_drill(fresh: Es, rec: Recorder, expected: dict[str, Any]) -> None:
    def is_clean() -> str:
        require(fresh.concrete_indices() == [], "the fresh Elasticsearch already holds dataobs indices")
        return "no dataobs indices before restore"

    rec.run("the new Elasticsearch starts with no DataObs data", is_clean)

    def register_and_find() -> str:
        fresh.call(
            "PUT", f"/_snapshot/{REPOSITORY}", {"type": "fs", "settings": {"location": SNAPSHOT_PATH, "readonly": True}}
        )
        listing = fresh.call("GET", f"/_snapshot/{REPOSITORY}/{expected['snapshot']}")
        require(listing["snapshots"][0]["state"] == "SUCCESS", "snapshot is not readable from the new cluster")
        return "snapshot visible read-only from the new cluster"

    if not rec.run("the new cluster reads the snapshot repository", register_and_find):
        return

    def restore() -> str:
        response = fresh.call(
            "POST",
            f"/_snapshot/{REPOSITORY}/{expected['snapshot']}/_restore?wait_for_completion=true",
            {"indices": INDICES, "include_global_state": False},
            timeout=900,
        )
        require(response.get("snapshot", {}).get("shards", {}).get("failed", 1) == 0, "restore reported failed shards")
        restored = fresh.concrete_indices()
        require(
            restored == sorted(expected["snapshot_indices"]), f"restored indices {restored} differ from the snapshot"
        )
        return f"{len(restored)} indices restored"

    if not rec.run("every snapshotted index is restored into the new cluster", restore):
        return
    rec.run(
        "marker data is identical in the new cluster",
        lambda: _equal(documents_digest(fresh.documents(MARKER_INDEX)), expected["digest"], "marker digest"),
    )
    rec.run(
        "the migration ledger is identical in the new cluster",
        lambda: _equal(fresh.migration_ids(), expected["migration_ids"], "migration ids"),
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("backup-restore", "restore-drill"):
        p = sub.add_parser(name)
        p.add_argument("--es-url", required=True)
        p.add_argument("--password-file", required=True, type=Path)
        p.add_argument("--ca-file", required=True, type=Path)
        p.add_argument("--checks", required=True, type=Path)
        p.add_argument(
            "--state", required=True, type=Path, help="JSON written by backup-restore, read by restore-drill"
        )
        p.add_argument("--run-id", default="0")
    args = parser.parse_args(argv)
    password = args.password_file.read_text().strip()
    rec = Recorder([password])
    es = Es(args.es_url, password, args.ca_file)
    if args.command == "backup-restore":
        state = phase_backup_restore(es, rec, args.run_id)
        args.state.write_text(json.dumps(state, sort_keys=True))
    else:
        expected = json.loads(args.state.read_text())
        if not rec.run(
            "backup state from the backup-restore phase is present",
            lambda: require("digest" in expected and "snapshot" in expected, "backup state incomplete") or "present",
        ):
            rec.write(args.checks)
            return 0
        phase_restore_drill(es, rec, expected)
    rec.write(args.checks)
    for state_name, name, detail in rec.lines:
        print(f"{state_name}: {name}" + (f" ({detail})" if state_name == "fail" else ""), file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Bounded Elasticsearch snapshot, restore and restore-to-clean-environment drill checks.

Backup and restore run through the product entry points (scripts/operations/backup_dataobs.py and restore_dataobs.py),
which scope the snapshot to registered DataObs resources, scan it for secrets and reject wildcard and destructive
restores. Single node, shared filesystem repository. Cross-version restore and multi-node recovery are not exercised
and are not claimed.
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

MARKER_INDEX = "dataobs-incidents-v1"  # a registered DataObs index: the product backup only covers registered resources
MIGRATION_INDEX = "dataobs-system-migrations-v1"
REPOSITORY = "dataobs-cert-repo"
SNAPSHOT_PATH = "/snapshots"
INDICES = "dataobs-*"
MARKER_DOCS = 25
MARKER_ENVIRONMENT = "ephemeral-ci"
WILDCARD_SELECTIONS = (["dataobs-*"], ["_all"], [f"{MARKER_INDEX},{MIGRATION_INDEX}"], ["dataobs-incident?-v1"])


def marker_documents(seed: str) -> list[dict[str, Any]]:
    """Marker documents for the registered incidents index, using only fields its strict mapping already accepts."""
    return [
        {
            "tenant_id": f"dr-cert-{seed}",
            "environment": MARKER_ENVIRONMENT,
            "title": f"{i:02d}:{hashlib.sha256(f'{seed}:{i}'.encode()).hexdigest()}",
            "@timestamp": "2026-01-01T00:00:00Z",
        }
        for i in range(MARKER_DOCS)
    ]


def documents_digest(documents: list[dict[str, Any]]) -> str:
    canonical = sorted(json.dumps(d, sort_keys=True, separators=(",", ":")) for d in documents)
    return hashlib.sha256("\n".join(canonical).encode()).hexdigest()


def collect_run_secrets(work_dir: Path) -> list[bytes]:
    """Every secret value generated for this run (never printed): run-secrets.txt, ES passwords, Keycloak user passwords."""
    values: set[bytes] = set()
    for name in ("run-secrets.txt", "es-password", "es-restore-password"):
        path = work_dir / name
        if path.is_file():
            values.update(line.strip() for line in path.read_bytes().splitlines())
    users = work_dir / "keycloak-users.env"
    if users.is_file():
        values.update(line.split(b"=", 1)[1].strip() for line in users.read_bytes().splitlines() if b"=" in line)
    return sorted(v for v in values if len(v) >= 8)


class Product:
    """The product backup and restore entry points (scripts/operations), bound to one client and the run's secrets."""

    def __init__(self, client: Any, secrets: list[bytes]) -> None:
        self.client, self.secrets = client, tuple(secrets)

    def backup(self, snapshot: str, manifest_path: Path) -> dict[str, Any]:
        from scripts.operations.backup_dataobs import backup

        return backup(
            self.client,
            REPOSITORY,
            snapshot,
            repository_location=SNAPSHOT_PATH,
            register_repository=True,
            manifest_path=manifest_path,
            secrets=self.secrets,
        )

    def restore(
        self, snapshot: str, indices: list[str] | None = None, allow_overwrite: str | None = None
    ) -> dict[str, Any]:
        from scripts.operations.restore_dataobs import restore

        return restore(
            self.client, REPOSITORY, snapshot, indices=indices, allow_overwrite=allow_overwrite, secrets=self.secrets
        )


def rejection_code(call: Any) -> str:
    """The stable rejection code of a guarded product call; a call that is not rejected raises."""
    from scripts.operations.snapshot_common import RestoreRejected

    try:
        call()
    except RestoreRejected as rejected:
        return rejected.code
    raise AssertionError("the product accepted a request it must reject")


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

    def documents(self, index: str, tenant: str) -> list[dict[str, Any]]:
        self.call("POST", f"/{index}/_refresh")
        query = {"size": 1000, "query": {"term": {"tenant_id": tenant}}}
        hits = self.call("POST", f"/{index}/_search", query)["hits"]["hits"]
        return sorted((h["_source"] for h in hits), key=lambda d: d["title"])

    def migration_ids(self) -> list[str]:
        self.call("POST", f"/{MIGRATION_INDEX}/_refresh")
        hits = self.call("POST", f"/{MIGRATION_INDEX}/_search", {"size": 1000, "_source": False})["hits"]["hits"]
        return sorted(h["_id"] for h in hits)

    def concrete_indices(self) -> list[str]:
        return sorted(
            row["index"] for row in self.call("GET", f"/_cat/indices/{INDICES}?format=json&expand_wildcards=all")
        )

    def data_streams(self) -> list[str]:
        response = self.call("GET", "/_data_stream/logs-dataobs.*?expand_wildcards=all", expect=(200, 404))
        return sorted(d["name"] for d in response.get("data_streams", []))


def manifest_selection(manifest: dict[str, Any]) -> list[str]:
    """Explicit restore selection derived from a backup manifest: data streams plus indices that do not back one."""
    streams = list(manifest.get("data_streams", []))
    plain = [name for name in manifest.get("indices", []) if not (streams and name.startswith(".ds-"))]
    return sorted(streams + plain)


def scan_repository_files(directory: Path, secrets: list[bytes]) -> Any:
    from scripts.operations.snapshot_common import SecretScan, scan_bytes

    scan = SecretScan(secret_values=len(secrets))
    for path in sorted(p for p in directory.rglob("*") if p.is_file()):
        scan_bytes(path.name, path.read_bytes(), secrets, scan)
    return scan


def phase_backup_restore(
    source: Es,
    product: Product,
    rec: Recorder,
    run_id: str,
    *,
    manifest_path: Path,
    snapshots_dir: Path,
    secrets: list[bytes],
) -> dict[str, Any]:
    from scripts.operations.snapshot_common import SECRET_BEARING_INDEX_NAME, scan_bytes

    seed = f"{run_id}-{int(time.time())}"
    state: dict[str, Any] = {"snapshot": f"snap-{run_id}-{int(time.time())}", "marker_tenant": f"dr-cert-{seed}"}
    tenant = state["marker_tenant"]

    def seed_data() -> str:
        documents = marker_documents(seed)
        source.call(
            "POST", f"/{MARKER_INDEX}/_delete_by_query?refresh=true", {"query": {"term": {"tenant_id": tenant}}}
        )
        for i, document in enumerate(documents):
            source.call("PUT", f"/{MARKER_INDEX}/_doc/dr-cert-marker-{seed}-{i}", document, expect=(200, 201))
        state["digest"] = documents_digest(documents)
        state["migration_ids"] = source.migration_ids()
        require(state["migration_ids"], "migration ledger on the source cluster is empty")
        require(
            documents_digest(source.documents(MARKER_INDEX, tenant)) == state["digest"],
            "seeded documents do not read back identically",
        )
        return f"{MARKER_DOCS} marker documents in {MARKER_INDEX} and {len(state['migration_ids'])} migration records"

    if not rec.run("marker data is written to a registered index next to the migration ledger", seed_data):
        return state
    expected_secrets = len(secrets)

    def backup() -> str:
        report = product.backup(state["snapshot"], manifest_path)
        problems = []
        if report.get("status") != "pass":
            problems.append(f"status {report.get('status')} ({report.get('failure_reason')})")
        if report.get("redaction_status") != "pass":
            problems.append(f"redaction_status {report.get('redaction_status')}")
        if report.get("redaction_scan", {}).get("secret_values_checked", 0) < max(1, expected_secrets):
            problems.append("known secret values were not all checked")
        require(not problems, "; ".join(problems))
        manifest = json.loads(manifest_path.read_text())
        state["manifest"] = {k: manifest[k] for k in ("indices", "data_streams")}
        state["snapshot_indices"] = sorted(manifest["indices"])
        state["selection"] = manifest_selection(manifest)
        state["manifest_sha256"] = report["manifest_sha256"]
        require(
            MARKER_INDEX in manifest["indices"] and MIGRATION_INDEX in manifest["indices"],
            "manifest misses the marker or migration index",
        )
        require(manifest["snapshot"] == state["snapshot"], "manifest names another snapshot")
        return f"{len(manifest['indices'])} indices in the manifest, {report['redaction_scan']['secret_values_checked']} secret values scanned"

    if not rec.run("the product backup completes, writes a manifest and its secret scan passes", backup):
        return state

    def scope_names() -> str:
        manifest = json.loads(manifest_path.read_text())
        names = list(manifest["indices"]) + list(manifest["data_streams"]) + list(manifest["requested_resources"])
        bearing = sorted({n for n in names if SECRET_BEARING_INDEX_NAME.search(n)})
        require(not bearing, f"secret-bearing index names in the backup: {', '.join(bearing)}")
        require(names, "manifest lists no indices")
        return f"{len(names)} names checked"

    rec.run("the manifest and backup scope contain no secret-bearing index names", scope_names)

    def bytes_absent() -> str:
        require(secrets, "no run-generated secrets were available to scan for")
        scan = scan_bytes("manifest", manifest_path.read_bytes(), secrets)
        files = scan_repository_files(snapshots_dir, secrets)
        require(scan.status == "pass", f"run secrets found in the manifest: {scan.findings}")
        require(files.status == "pass", f"snapshot repository scan is {files.status}: {files.summary()['findings']}")
        return f"{len(secrets)} secret values absent from the manifest and {files.scanned} repository files"

    rec.run("no run-generated secret bytes are in the manifest or the snapshot repository", bytes_absent)

    def control() -> str:
        require(secrets, "no run-generated secrets were available")
        positive = scan_bytes("control", b"x" + secrets[0] + b"y", secrets)
        require(positive.status == "fail", "the scanner did not detect a planted run secret")
        require(scan_bytes("control", b"nothing", secrets).status == "pass", "the scanner flagged clean bytes")
        return "planted secret detected, clean bytes pass"

    rec.run("the secret scanner detects a planted run secret", control)

    def unchanged() -> bool:
        return documents_digest(source.documents(MARKER_INDEX, tenant)) == state["digest"]

    def wildcard_rejected() -> str:
        for selection in WILDCARD_SELECTIONS:
            code = rejection_code(lambda selection=selection: product.restore(state["snapshot"], indices=selection))
            require(code == "WILDCARD_SELECTION_REJECTED", f"{selection} was rejected with {code}")
        require(unchanged(), "data changed after rejected wildcard restores")
        return f"{len(WILDCARD_SELECTIONS)} wildcard, _all and comma selections rejected; data unchanged"

    rec.run("a restore request with a wildcard index pattern is rejected", wildcard_rejected)

    def destructive_refused() -> str:
        snap = state["snapshot"]
        code = rejection_code(lambda: product.restore(snap, indices=[MARKER_INDEX]))
        require(code == "DESTRUCTIVE_RESTORE_REFUSED", f"overwrite without the flag gave {code}")
        code = rejection_code(lambda: product.restore(snap))
        require(code == "DESTRUCTIVE_RESTORE_REFUSED", f"default selection over existing indices gave {code}")
        code = rejection_code(lambda: product.restore(snap, indices=[MARKER_INDEX], allow_overwrite="another-snapshot"))
        require(code == "OVERWRITE_FLAG_MISMATCH", f"a flag naming another snapshot gave {code}")
        require(unchanged(), "data changed after refused destructive restores")
        return "overwrite refused without the flag and with a mismatched flag; data unchanged"

    rec.run(
        "a destructive restore over existing DataObs indices is refused without the explicit flag", destructive_refused
    )

    def delete_and_restore() -> str:
        source.call("DELETE", f"/{MARKER_INDEX}")
        source.call("GET", f"/{MARKER_INDEX}", expect=(404,))
        report = product.restore(state["snapshot"], indices=[MARKER_INDEX])
        require(report["status"] == "pass" and report["overwrite"]["replaced"] == [], "unexpected restore report")
        require(report["redaction_status"] == "pass", f"restore redaction_status {report['redaction_status']}")
        require(unchanged(), "restored documents are not identical to the originals")
        return "index deleted, restored by the guarded path without the overwrite flag"

    rec.run("a deleted index is absent before and identical after a guarded restore", delete_and_restore)

    def overwrite_works() -> str:
        source.call(
            "PUT",
            f"/{MARKER_INDEX}/_doc/dr-cert-extra-{seed}",
            dict(marker_documents(seed)[0], title="99:extra"),
            expect=(200, 201),
        )
        require(len(source.documents(MARKER_INDEX, tenant)) == MARKER_DOCS + 1, "the extra document was not written")
        report = product.restore(state["snapshot"], indices=[MARKER_INDEX], allow_overwrite=state["snapshot"])
        require(
            report["overwrite"] == {"allowed": True, "snapshot": state["snapshot"], "replaced": [MARKER_INDEX]},
            "report does not record the overwrite",
        )
        require(unchanged(), "overwrite restore did not return the snapshot state")
        return "explicit --allow-overwrite replaced the modified index with the snapshot copy"

    rec.run("a restore with the explicit overwrite flag replaces modified data", overwrite_works)
    return state


def _equal(actual: Any, expected: Any, label: str) -> str:
    require(actual == expected, f"{label} differs after restore")
    return f"{label} matches"


def phase_restore_drill(fresh: Es, product: Product, rec: Recorder, expected: dict[str, Any]) -> None:
    def is_clean() -> str:
        require(fresh.concrete_indices() == [], "the fresh Elasticsearch already holds dataobs indices")
        require(fresh.data_streams() == [], "the fresh Elasticsearch already holds dataobs data streams")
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
        selection = expected["selection"]
        require(selection and not any(c in "".join(selection) for c in "*?,"), "the drill selection is not explicit")
        report = product.restore(expected["snapshot"], indices=selection)
        require(
            report["status"] == "pass" and report["redaction_status"] == "pass",
            f"restore report {report['status']}/{report['redaction_status']}",
        )
        require(report["overwrite"]["replaced"] == [], "the restore replaced existing data on a clean cluster")
        restored = [n for n in fresh.concrete_indices()]
        wanted = sorted(n for n in expected["snapshot_indices"] if n.startswith("dataobs-"))
        require(restored == wanted, f"restored indices {restored} differ from the manifest")
        streams = fresh.data_streams()
        require(
            streams == sorted(expected["manifest"]["data_streams"]),
            f"restored data streams {streams} differ from the manifest",
        )
        return f"{len(selection)} explicitly named resources restored ({len(restored)} dataobs indices, {len(streams)} data streams)"

    if not rec.run("every manifest resource is restored into the new cluster through the guarded path", restore):
        return
    rec.run(
        "marker data is identical in the new cluster",
        lambda: _equal(
            documents_digest(fresh.documents(MARKER_INDEX, expected["marker_tenant"])),
            expected["digest"],
            "marker digest",
        ),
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
        p.add_argument(
            "--work-dir", required=True, type=Path, help="platform work dir holding the run's generated secrets"
        )
        p.add_argument("--manifest", required=True, type=Path, help="backup manifest written by backup-restore")
        p.add_argument("--snapshots-dir", type=Path, help="host path of the snapshot repository (backup-restore only)")
    args = parser.parse_args(argv)
    from scripts.operations.snapshot_common import build_client

    password = args.password_file.read_text().strip()
    secrets = collect_run_secrets(args.work_dir)
    rec = Recorder([password, *(v.decode(errors="ignore") for v in secrets)])
    es = Es(args.es_url, password, args.ca_file)
    product = Product(build_client(args.es_url, ca_file=args.ca_file, password_file=args.password_file), secrets)
    if args.command == "backup-restore":
        if args.snapshots_dir is None:
            parser.error("--snapshots-dir is required for backup-restore")
        state = phase_backup_restore(
            es,
            product,
            rec,
            args.run_id,
            manifest_path=args.manifest,
            snapshots_dir=args.snapshots_dir,
            secrets=secrets,
        )
        args.state.write_text(json.dumps(state, sort_keys=True))
    else:
        expected = json.loads(args.state.read_text())
        if not rec.run(
            "backup state from the backup-restore phase is present",
            lambda: require(
                all(k in expected for k in ("digest", "snapshot", "selection", "manifest")), "backup state incomplete"
            )
            or "present",
        ):
            rec.write(args.checks)
            return 0
        phase_restore_drill(es, product, rec, expected)
    rec.write(args.checks)
    for state_name, name, detail in rec.lines:
        print(f"{state_name}: {name}" + (f" ({detail})" if state_name == "fail" else ""), file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

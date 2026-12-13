#!/usr/bin/env python3
"""Create and verify a bounded Elasticsearch snapshot for DataObs aliases.

The snapshot scope is the registered DataObs resources only. Before the snapshot is taken the documents in that scope
are byte-scanned for known secret values and secret patterns, and the registered resource names are checked for
secret-bearing index names. A manifest listing the exact snapshotted indices is written next to the report.
"""

import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from packages.elastic_store.manifest import migrations  # noqa: E402
from scripts.operations.snapshot_common import (  # noqa: E402
    SECRET_BEARING_INDEX_NAME,
    SNAPSHOT_REQUEST_TIMEOUT,
    SecretScan,
    SnapshotError,
    build_client,
    load_secret_values,
    scan_bytes,
    snapshot_resources,
)

DEFAULT_MAX_DOCUMENTS = 200_000


def scan_scope(es: Any, resources: Sequence[str], secrets: Sequence[bytes], max_documents: int) -> SecretScan:
    """Byte-scan every document of the in-scope resources. ``unknown`` when capped by ``max_documents`` or empty."""
    from elasticsearch import helpers

    scan = SecretScan(secret_values=len(secrets))
    remaining = max_documents
    for resource in resources:
        for hit in helpers.scan(
            es,
            index=resource,
            query={"query": {"match_all": {}}},
            size=500,
            ignore_unavailable=True,
            allow_no_indices=True,
            expand_wildcards="all",
        ):
            if remaining <= 0:
                scan.truncated = True
                return scan
            remaining -= 1
            payload = json.dumps({"_id": hit.get("_id"), "_source": hit.get("_source")}, sort_keys=True).encode()
            scan_bytes(hit.get("_index", resource), payload, secrets, scan)
    return scan


def build_manifest(snapshot_info: dict[str, Any], *, repository: str, snapshot: str, terminal: str) -> dict[str, Any]:
    return {
        "schema_version": "1",
        "snapshot": snapshot,
        "repository": repository,
        "terminal_migration": terminal,
        "requested_resources": list(snapshot_resources()),
        "indices": sorted(snapshot_info.get("indices", [])),
        "data_streams": sorted(snapshot_info.get("data_streams", [])),
        "include_global_state": False,
    }


def backup(
    es,
    repository: str,
    snapshot: str,
    *,
    repository_location: str | None = None,
    register_repository: bool = False,
    manifest_path: Path | None = None,
    secrets: Sequence[bytes] = (),
    scan_documents: bool = True,
    max_documents: int = DEFAULT_MAX_DOCUMENTS,
) -> dict:
    terminal = migrations()[-1].migration_id
    if not es.ping():
        raise RuntimeError("Elasticsearch is unavailable")
    status = es.get(index="dataobs-system-migrations-v1", id=terminal)
    if not status.get("found", True):
        raise RuntimeError(f"terminal migration {terminal} is not applied")
    resources = snapshot_resources()
    bearing = [name for name in resources if SECRET_BEARING_INDEX_NAME.search(name)]
    if bearing:
        raise SnapshotError(f"secret-bearing index names are in the backup scope: {', '.join(bearing)}")
    scan = SecretScan(secret_values=len(secrets), truncated=True) if not scan_documents else None
    if scan_documents:
        scan = scan_scope(es, resources, secrets, max_documents)
        if scan.status == "fail":
            return _report(
                "fail", snapshot, repository, terminal, scan, manifest=None, reason="SECRET_BYTES_IN_BACKUP_SCOPE"
            )
    if register_repository:
        if not repository_location:
            raise ValueError("--repository-location is required with --register-repository")
        es.snapshot.create_repository(
            name=repository,
            repository={"type": "fs", "settings": {"location": repository_location}},
        )
    es.snapshot.verify_repository(name=repository)
    response = es.options(request_timeout=SNAPSHOT_REQUEST_TIMEOUT).snapshot.create(
        repository=repository,
        snapshot=snapshot,
        indices=",".join(resources),
        wait_for_completion=True,
        include_global_state=False,
    )
    info = response.get("snapshot", {})
    if info.get("state") != "SUCCESS":
        raise RuntimeError("snapshot did not complete successfully")
    manifest = build_manifest(info, repository=repository, snapshot=snapshot, terminal=terminal)
    encoded = (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode()
    scan_bytes("manifest", encoded, secrets, scan)
    if manifest_path is not None:
        manifest_path.write_bytes(encoded)
    return _report(
        "fail" if scan.status == "fail" else "pass",
        snapshot,
        repository,
        terminal,
        scan,
        manifest=manifest,
        manifest_sha256=hashlib.sha256(encoded).hexdigest(),
    )


def _report(
    status: str,
    snapshot: str,
    repository: str,
    terminal: str,
    scan: SecretScan,
    *,
    manifest: dict | None,
    manifest_sha256: str | None = None,
    reason: str | None = None,
) -> dict:
    report: dict[str, Any] = {
        "schema_version": "1",
        "operation": "backup",
        "snapshot": snapshot,
        "repository": repository,
        "terminal_migration": terminal,
        "status": status,
        "redaction_status": scan.status,
        "redaction_scan": scan.summary(),
        "manifest_sha256": manifest_sha256,
        "manifest_indices": len(manifest["indices"]) if manifest else 0,
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }
    if reason:
        report["failure_reason"] = reason
    return report


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--url", required=True)
    p.add_argument("--repository", required=True)
    p.add_argument("--snapshot", required=True)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--manifest", type=Path, help="write the exact-indices manifest here")
    p.add_argument("--repository-location")
    p.add_argument("--register-repository", action="store_true")
    p.add_argument("--ca-file", type=Path)
    p.add_argument("--password-file", type=Path, help="file holding the elastic user's password (mode 0600)")
    p.add_argument(
        "--secrets-file", type=Path, help="known secret values to scan for, one per line (or DATAOBS_SCAN_SECRETS_FILE)"
    )
    p.add_argument("--max-scan-documents", type=int, default=DEFAULT_MAX_DOCUMENTS)
    p.add_argument(
        "--no-document-scan", action="store_true", help="skip the document scan; redaction_status becomes unknown"
    )
    args = p.parse_args()
    report = backup(
        build_client(args.url, ca_file=args.ca_file, password_file=args.password_file),
        args.repository,
        args.snapshot,
        repository_location=args.repository_location,
        register_repository=args.register_repository,
        manifest_path=args.manifest,
        secrets=load_secret_values(args.secrets_file),
        scan_documents=not args.no_document_scan,
        max_documents=args.max_scan_documents,
    )
    args.output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return 0 if report["status"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())

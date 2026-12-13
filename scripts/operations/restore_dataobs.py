#!/usr/bin/env python3
"""Restore registered DataObs resources from a snapshot, with guards.

Guards (all fail closed, none can be bypassed by a pattern):
- the selection is an explicit list of registered index or data stream names: ``*``, ``?``, ``_all`` and comma
  patterns are rejected, and so is any name that is not a registered DataObs resource or is absent from the snapshot;
- without ``--indices`` the selection is the snapshot's own concrete indices and data streams, which must all be
  registered resources;
- a restore that would replace an existing target is refused unless ``--allow-overwrite <snapshot-id>`` names the
  snapshot being restored. With the flag the existing targets are deleted first and listed in the report.
"""

import argparse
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
    SNAPSHOT_REQUEST_TIMEOUT,
    RestoreRejected,
    build_client,
    load_secret_values,
    scan_bytes,
    validate_restore_selection,
)


def snapshot_selection(info: dict[str, Any]) -> tuple[list[str], set[str]]:
    """The snapshot's explicit restore candidates: data streams plus indices that do not back a data stream."""
    streams = sorted(info.get("data_streams", []))
    plain = sorted(name for name in info.get("indices", []) if not (streams and name.startswith(".ds-")))
    return streams + plain, set(streams)


def restore(
    es,
    repository: str,
    snapshot: str,
    *,
    indices: Sequence[str] | None = None,
    allow_overwrite: str | None = None,
    secrets: Sequence[bytes] = (),
) -> dict:
    terminal = migrations()[-1].migration_id
    listing = es.snapshot.get(repository=repository, snapshot=snapshot).get("snapshots", [])
    if len(listing) != 1 or listing[0].get("state") != "SUCCESS":
        raise RestoreRejected("SNAPSHOT_NOT_USABLE", "snapshot is missing or did not complete successfully")
    candidates, streams = snapshot_selection(listing[0])
    selection = validate_restore_selection(list(indices) if indices is not None else candidates)
    absent = [name for name in selection if name not in candidates]
    if absent:
        raise RestoreRejected("SELECTION_NOT_IN_SNAPSHOT", f"not in snapshot {snapshot}: {', '.join(absent)}")
    if allow_overwrite is not None and allow_overwrite != snapshot:
        raise RestoreRejected("OVERWRITE_FLAG_MISMATCH", "--allow-overwrite must name the snapshot being restored")
    existing = [name for name in selection if es.indices.exists(index=name, expand_wildcards="none")]
    if existing and allow_overwrite is None:
        raise RestoreRejected(
            "DESTRUCTIVE_RESTORE_REFUSED",
            f"{len(existing)} target(s) exist and would be replaced: {', '.join(existing)}; "
            f"pass --allow-overwrite {snapshot} to replace them",
        )
    for name in existing:
        if name in streams:
            es.indices.delete_data_stream(name=name)
        else:
            es.indices.delete(index=name, expand_wildcards="none")
    result = es.options(request_timeout=SNAPSHOT_REQUEST_TIMEOUT).snapshot.restore(
        repository=repository,
        snapshot=snapshot,
        indices=list(selection),
        wait_for_completion=True,
        include_global_state=False,
    )
    failures = result.get("snapshot", {}).get("shards", {}).get("failed", 0)
    if failures:
        raise RuntimeError("snapshot restore reported failed shards")
    if "dataobs-system-migrations-v1" in selection and not es.exists(index="dataobs-system-migrations-v1", id=terminal):
        raise RuntimeError("restored state is migration-incompatible")
    report: dict[str, Any] = {
        "schema_version": "1",
        "operation": "restore",
        "snapshot": snapshot,
        "repository": repository,
        "terminal_migration": terminal,
        "status": "pass",
        "indices": list(selection),
        "overwrite": {"allowed": allow_overwrite is not None, "snapshot": allow_overwrite, "replaced": existing},
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }
    scan = scan_bytes("report", json.dumps(report, sort_keys=True).encode(), secrets)
    report["redaction_status"] = scan.status
    report["redaction_scan"] = scan.summary()
    if scan.status == "fail":
        report["status"] = "fail"
    return report


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--url", required=True)
    p.add_argument("--repository", required=True)
    p.add_argument("--snapshot", required=True)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--indices", nargs="+", help="explicit registered index or data stream names (no patterns)")
    p.add_argument("--allow-overwrite", metavar="SNAPSHOT_ID", help="replace existing targets; must equal --snapshot")
    p.add_argument("--ca-file", type=Path)
    p.add_argument("--password-file", type=Path)
    p.add_argument("--secrets-file", type=Path)
    args = p.parse_args()
    try:
        report = restore(
            build_client(args.url, ca_file=args.ca_file, password_file=args.password_file),
            args.repository,
            args.snapshot,
            indices=args.indices,
            allow_overwrite=args.allow_overwrite,
            secrets=load_secret_values(args.secrets_file),
        )
    except RestoreRejected as rejected:
        print(f"restore rejected: {rejected}", file=sys.stderr)
        return 2
    args.output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return 0 if report["status"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())

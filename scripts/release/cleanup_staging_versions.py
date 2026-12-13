"""Delete only the GHCR staging package versions that this workflow run created.

A version is deleted only when ALL of these hold:
  * its only tag is this run's unique RUN_TAG (no other tags),
  * its digest (version name) is one of the digests this run produced,
  * it was created at or after the run start.

Anything else is skipped with a logged reason. Deleting by digest alone is never done: identical inputs reproduce
identical digests, so a digest can match an older, published version this run does not own.
API errors are reported and never lead to additional deletions; the exit code is 1 if any API call failed.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from datetime import datetime, timezone
from typing import Any, Callable

DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
PACKAGES = ("api", "console", "quality-worker", "pathway-worker", "kafka-observer", "charts/dataobs")

# api(method, path) -> parsed JSON (list for GET, anything for DELETE). Raises ApiError on failure.
Api = Callable[[str, str], Any]


class ApiError(RuntimeError):
    pass


def parse_time(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def qualify(version: dict[str, Any], run_tag: str, digests: set[str], run_start: datetime) -> tuple[bool, str]:
    """Return (deletable, reason)."""
    name = version.get("name")
    tags = ((version.get("metadata") or {}).get("container") or {}).get("tags") or []
    if run_tag not in tags:
        return False, "does not carry this run's tag"
    if set(tags) != {run_tag}:
        return False, f"carries other tags {sorted(set(tags) - {run_tag})}"
    if name not in digests:
        return False, "digest is not one produced by this run"
    created = version.get("created_at")
    if not created:
        return False, "created_at missing"
    try:
        created_at = parse_time(str(created))
    except ValueError:
        return False, f"created_at unparsable: {created!r}"
    if created_at < run_start:
        return False, f"created {created} before run start {run_start.isoformat()}"
    if not isinstance(version.get("id"), int):
        return False, "version id missing"
    return True, "run-owned"


def cleanup(
    api: Api,
    owner: str,
    packages: tuple[str, ...],
    run_tag: str,
    digests: set[str],
    run_start: datetime,
    log: Callable[[str], None] = print,
) -> tuple[list[str], int]:
    """Return (deleted paths, api error count)."""
    deleted: list[str] = []
    errors = 0
    if not run_tag:
        raise ValueError("run tag is required")
    for package in packages:
        name = "dataobs-staging%2F" + package.replace("/", "%2F")
        base = f"/users/{owner}/packages/container/{name}/versions"
        try:
            versions = api("GET", base)
        except ApiError as exc:
            errors += 1
            log(f"::error::cannot list {package} versions, nothing deleted for it: {exc}")
            continue
        for version in versions:
            ok, reason = qualify(version, run_tag, digests, run_start)
            label = f"{package} version {version.get('id')} ({version.get('name')})"
            if not ok:
                log(f"skip {label}: {reason}")
                continue
            try:
                api("DELETE", f"{base}/{version['id']}")
            except ApiError as exc:
                errors += 1
                log(f"::error::delete failed for {label}: {exc}")
                continue
            deleted.append(f"{package}/{version['id']}")
            log(f"deleted {label}")
    return deleted, errors


def gh_api(method: str, path: str) -> Any:
    cmd = ["gh", "api", "-X", method, path]
    if method == "GET":
        cmd.insert(2, "--paginate")
        cmd += ["--jq", ".[]"]
    result = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise ApiError(f"{method} {path}: {(result.stderr or result.stdout).strip()[:300]}")
    if method != "GET":
        return None
    return [json.loads(line) for line in result.stdout.splitlines() if line.strip()]


def digests_from_supply_chain(path: str) -> set[str]:
    try:
        doc = json.loads(open(path).read())
    except (OSError, ValueError):
        return set()
    found = [c.get("digest", "") for c in doc.get("components", [])] + [(doc.get("chart") or {}).get("digest", "")]
    return {d for d in found if isinstance(d, str) and DIGEST_RE.match(d)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--owner", required=True)
    parser.add_argument("--run-tag", required=True)
    parser.add_argument("--run-start", required=True, help="ISO-8601 time the workflow run started")
    parser.add_argument("--supply-chain", required=True, help="supply-chain.json listing this run's digests")
    args = parser.parse_args(argv)
    digests = digests_from_supply_chain(args.supply_chain)
    if not digests:
        print("no run digests available; nothing is owned for certain, deleting nothing")
        return 0
    _, errors = cleanup(gh_api, args.owner.lower(), PACKAGES, args.run_tag, digests, parse_time(args.run_start))
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())

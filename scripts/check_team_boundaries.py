#!/usr/bin/env python3
"""Validate delivery-foundation ownership and deterministic fixtures."""

import re
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = "packages/elastic_store/manifest.py"
OWNERSHIP_DOC = "docs/development/migration-ownership.md"
_MIGRATION_ID = re.compile(r'Migration\(\s*"(\d{4})_([a-z0-9_]+)"')
_OWNERSHIP_ROW = re.compile(r"^\|\s*`?(\d{4}_[a-z0-9_]+)`?\s*\|\s*Team 0\s*\|", re.MULTILINE)


def _migration_ids(source: str) -> list[str]:
    return [f"{num}_{name}" for num, name in _MIGRATION_ID.findall(source)]


def check_migration_manifest(root: Path, base: str, immutability_ok: bool) -> list[str]:
    """Return errors for a manifest change against ``base``; an unchanged manifest returns none.

    A change is allowed only when every rule holds: released migrations are immutable
    (``immutability_ok``), the diff only adds lines, each added ID is registered to Team 0 in
    the ownership doc, and added IDs continue the released sequence with no gaps.
    """

    def git(*args: str) -> str:
        return subprocess.check_output(["git", *args], cwd=root, text=True)

    if not git("diff", "--name-only", f"{base}...HEAD", "--", MANIFEST).strip():
        return []
    errors: list[str] = []
    if not immutability_ok:
        errors.append("migration manifest changed: check_migration_immutability.py failed")
    diff = git("diff", "-U0", f"{base}...HEAD", "--", MANIFEST)
    removed = [line for line in diff.splitlines() if line.startswith("-") and not line.startswith("---")]
    if removed:
        errors.append(f"migration manifest changed: {len(removed)} existing line(s) removed or modified")
    merge_base = git("merge-base", base, "HEAD").strip()
    base_ids = _migration_ids(git("show", f"{merge_base}:{MANIFEST}"))
    head_ids = _migration_ids((root / MANIFEST).read_text())
    if head_ids[: len(base_ids)] != base_ids:
        errors.append("migration manifest changed: existing migration IDs reordered or removed")
        return errors
    added = head_ids[len(base_ids) :]
    if not added:
        errors.append("migration manifest changed without adding a migration")
    expected = int(base_ids[-1][:4]) + 1 if base_ids else 1
    for mid in added:
        if int(mid[:4]) != expected:
            errors.append(f"migration {mid}: expected ID {expected:04d} (strictly increasing, no gaps)")
        expected = int(mid[:4]) + 1
    doc = root / OWNERSHIP_DOC
    registered = set(_OWNERSHIP_ROW.findall(doc.read_text())) if doc.exists() else set()
    for mid in added:
        if mid not in registered:
            errors.append(f"migration {mid}: not registered to Team 0 in {OWNERSHIP_DOC}")
    return errors


def main() -> int:
    required_docs = [
        "docs/development/team-ownership.md",
        "docs/development/shared-contract-rules.md",
        "docs/development/migration-ownership.md",
        "docs/development/certification-evidence-contract.md",
    ]
    required_templates = [
        ".github/pull_request_template.md",
        *[f".github/ISSUE_TEMPLATE/{x}.yml" for x in ("feature", "bug", "contract-change", "certification")],
    ]
    workflows = [
        ".github/workflows/reusable-backend-validation.yml",
        ".github/workflows/reusable-console-validation.yml",
        ".github/workflows/team-delivery-foundation.yml",
    ]
    protected = [
        "packages/elastic_store/manifest.py",
        "packages/elastic_store/migrations/",
        "scripts/check_migration_immutability.py",
        "scripts/certification/",
        "src/security/",
        ".github/workflows/",
        "helm/",
        "deploy/",
        "ui/dataobs-console/src/api/transport.ts",
        "ui/dataobs-console/src/api/generated/",
        "docs/product/capability-ledger.yaml",
    ]
    errors = []
    for p in required_docs + required_templates + workflows:
        if not (ROOT / p).exists():
            errors.append(f"missing {p}")
    ownership = (ROOT / required_docs[0]).read_text()
    for team in range(6):
        if f"Team {team}" not in ownership:
            errors.append(f"Team {team} undocumented")
    codeowners = (ROOT / ".github/CODEOWNERS").read_text()
    for p in protected:
        if p not in codeowners:
            errors.append(f"CODEOWNERS missing {p}")
    data = yaml.safe_load((ROOT / "tests/fixtures/manifest.yaml").read_text())
    keys = {
        "name",
        "owner_team",
        "schema_version",
        "tenant_id",
        "environment",
        "purpose",
        "contains_sensitive_data",
        "used_by",
    }
    for i, item in enumerate(data.get("fixtures", [])):
        if keys - set(item):
            errors.append(f"fixture {i} missing {sorted(keys-set(item))}")
        if item.get("contains_sensitive_data") is not False:
            errors.append(f"fixture {i} must be non-sensitive")
    # Compare migration registry path against the baseline when available.
    base = "origin/main"
    if (
        subprocess.run(
            ["git", "rev-parse", "--verify", base], cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        ).returncode
        == 0
    ):
        immutability = subprocess.run(
            [sys.executable, "scripts/check_migration_immutability.py", "--base-ref", base],
            cwd=ROOT,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        errors.extend(check_migration_manifest(ROOT, base, immutability.returncode == 0))
    if errors:
        print("\n".join("ERROR: " + e for e in errors))
        return 1
    print(f"team boundaries valid; {len(data['fixtures'])} deterministic fixture contracts")
    return 0


if __name__ == "__main__":
    sys.exit(main())

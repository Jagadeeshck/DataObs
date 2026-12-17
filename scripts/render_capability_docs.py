#!/usr/bin/env python3
"""Deterministically render capability documentation."""

from collections import Counter
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs/product"
SITE_OUT = ROOT / "docs-site/generated"
MATRIX = ROOT / "docs/release/supported-platform-matrix.yaml"
MANIFEST = ROOT / "docs/release/beta-1-certification-manifest.yaml"
DIMENSIONS = [
    "unit",
    "integration",
    "real_stack",
    "hosted_ci",
    "browser",
    "accessibility",
    "security",
    "scale",
    "upgrade",
    "release",
]
MARK = "<!-- Generated from the machine-readable capability ledger. Do not edit manually. -->\n"


def esc(x):
    return str(x).replace("|", "\\|").replace("\n", " ")


def surfaces(c):
    i = c["implementation"]
    values = i["code_paths"] + i["api_paths"] + i["ui_routes"] + i["migrations"]
    return "<br>".join(f"`{esc(x)}`" for x in values) or "None"


def validation_cells(c):
    passed = [d for d in DIMENSIONS if c["validation"][d] == "passed"]
    other = [f"{d}: {c['validation'][d]}" for d in DIMENSIONS if c["validation"][d] != "passed"]
    return ", ".join(passed) or "none", "<br>".join(other) or "none"


def capability_table(caps):
    rows = [
        "| Capability | State | Release readiness | Validation passed | Other validation status | Blockers |",
        "|---|---|---|---|---|---|",
    ]
    for c in caps:
        passed, other = validation_cells(c)
        cells = [
            f"`{c['id']}` {c['name']}",
            f"`{c['state']}`",
            f"`{c['release_readiness']}`",
            passed,
            other,
            "; ".join(c["blockers"]) or "None",
        ]
        rows.append("| " + " | ".join(esc(x) for x in cells) + " |")
    return rows


def render_docs_site(d, caps, counts):
    """Write the ledger/release-file driven fragments included by docs-site pages."""
    SITE_OUT.mkdir(parents=True, exist_ok=True)
    readiness = Counter(c["release_readiness"] for c in caps)
    lines = [
        MARK,
        "",
        f"Ledger audited commit: `{d['last_audited_commit']}`. Source: `docs/product/capability-ledger.yaml`.",
        "",
        "| Implementation state | Capabilities |",
        "|---|---|",
    ]
    lines += [f"| `{k}` | {v} |" for k, v in sorted(counts.items())]
    lines += ["", "| Release readiness | Capabilities |", "|---|---|"]
    lines += [f"| `{k}` | {v} |" for k, v in sorted(readiness.items())]
    for domain in sorted({c["domain"] for c in caps}):
        group = [c for c in caps if c["domain"] == domain]
        lines += ["", f"### {domain}", ""] + capability_table(group)
        frag = [MARK, ""] + capability_table(group)
        (SITE_OUT / f"domain-{domain}.md").write_text("\n".join(frag) + "\n")
    for c in caps:
        (SITE_OUT / f"capability-{c['id']}.md").write_text("\n".join([MARK, ""] + capability_table([c])) + "\n")
    (SITE_OUT / "status-by-area.md").write_text("\n".join(lines) + "\n")
    api = [
        MARK,
        "",
        "Source: `implementation.api_paths` in `docs/product/capability-ledger.yaml`. Entries prefixed `planned:` are not implemented endpoints.",
        "",
        "| Capability | State | Release readiness | API paths |",
        "|---|---|---|---|",
    ]
    for c in caps:
        paths = c["implementation"]["api_paths"]
        if paths:
            cells = [
                f"`{c['id']}` {c['name']}",
                f"`{c['state']}`",
                f"`{c['release_readiness']}`",
                "<br>".join(
                    f"planned (not implemented): `{x[len('planned:'):]}`" if x.startswith("planned:") else f"`{x}`"
                    for x in paths
                ),
            ]
            api.append("| " + " | ".join(esc(x) for x in cells) + " |")
    (SITE_OUT / "api-capabilities.md").write_text("\n".join(api) + "\n")
    m = yaml.safe_load(MATRIX.read_text())
    prof = [MARK, "", "Source: `docs/release/supported-platform-matrix.yaml`.", ""]
    unvalidated = m.get("unvalidated") or []
    prof.append(f"Profiles listed as unvalidated: {len(unvalidated)}.")
    for p in m["supported"]:
        prof += ["", f"### Profile `{p['profile']}`", "", "| Field | Value |", "|---|---|"]
        for k in [
            "dataobs_version",
            "kubernetes_version",
            "helm_version",
            "elasticsearch_version",
            "keycloak_version",
            "oidc_profile",
            "installation_topology",
            "ha_profile",
            "capacity_profile",
            "tenant_isolation_profile",
            "supported_images",
            "opt_in_images_not_supported",
            "upgrade_source",
            "rollback_policy",
            "backup_restore_profile",
            "dr_evidence_level",
            "certification_status",
            "limits",
        ]:
            v = p.get(k)
            v = ", ".join(f"`{x}`" for x in v) if isinstance(v, list) else ("none" if v is None else v)
            prof.append(f"| `{k}` | {esc(v)} |")
        r = p.get("release", {})
        prof.append(f"| `release` | tag `{r.get('tag')}`, decision `{r.get('decision')}` |")
    (SITE_OUT / "platform-profile.md").write_text("\n".join(prof) + "\n")
    mf = yaml.safe_load(MANIFEST.read_text())
    cert = [
        MARK,
        "",
        "Source: `docs/release/beta-1-certification-manifest.yaml`. "
        f"Target Elasticsearch `{mf['target_elasticsearch_version']}`, terminal migration `{mf['terminal_migration']}`.",
        "",
        "| Capability | Owning team | Workflow | Mandatory for beta |",
        "|---|---|---|---|",
    ]
    for c in mf["capabilities"]:
        cert.append(
            f"| `{c['capability_id']}` | {esc(c['owning_team'])} | `{c['workflow']}` | {'yes' if c['mandatory_for_beta'] else 'no'} |"
        )
    (SITE_OUT / "certified-capabilities.md").write_text("\n".join(cert) + "\n")


def main():
    d = yaml.safe_load((OUT / "capability-ledger.yaml").read_text())
    caps = sorted(d["capabilities"], key=lambda c: (c["pillar"], c["domain"], c["id"]))
    counts = Counter(c["state"] for c in caps)
    pillars = Counter(c["pillar"] for c in caps)
    lines = (
        [
            MARK,
            "# Capability ledger",
            "",
            f"Audited commit: `{d['last_audited_commit']}` · PR range: {d['audited_pr_range']}",
            "",
            "## State counts",
            "",
        ]
        + [f"- **{k}**: {v}" for k, v in sorted(counts.items())]
        + ["", "## Pillar counts", ""]
        + [f"- **{k}**: {v}" for k, v in sorted(pillars.items())]
        + ["", "## Capabilities", ""]
    )
    for c in caps:
        lines += [
            f"### `{c['id']}` — {c['name']}",
            "",
            c["summary"],
            "",
            f"- **State:** `{c['state']}`",
            f"- **Release readiness:** `{c['release_readiness']}`",
            f"- **Next gate:** {c['next_gate']}",
            "",
        ]
    (OUT / "capability-ledger.md").write_text("\n".join(lines).rstrip() + "\n")
    table = [
        MARK,
        "# Feature matrix",
        "",
        "| Capability | State | Release readiness | Implemented surfaces | Evidence | Open blockers | Next gate |",
        "|---|---|---|---|---|---|---|",
    ]
    for c in caps:
        ev = (
            "<br>".join(f"`{x}`" for x in c["evidence"]["tests"] + c["evidence"]["workflow_jobs"])
            or "No executed evidence retained"
        )
        table.append(
            "| "
            + " | ".join(
                map(
                    esc,
                    [
                        f"`{c['id']}` {c['name']}",
                        c["state"],
                        c["release_readiness"],
                        surfaces(c),
                        ev,
                        "; ".join(c["blockers"]) or "None",
                        c["next_gate"],
                    ],
                )
            )
            + " |"
        )
    (OUT / "feature-matrix.md").write_text("\n".join(table) + "\n")
    sections = [
        ("unit tests", "unit"),
        ("integration tests", "integration"),
        ("real-stack environments", "real_stack"),
        ("hosted CI", "hosted_ci"),
        ("browser/accessibility", "browser"),
        ("security", "security"),
        ("scale", "scale"),
        ("upgrade", "upgrade"),
        ("release", "release"),
    ]
    idx = [
        MARK,
        "# Evidence index",
        "",
        "An entry marked `defined_not_run` is a definition, not executed evidence. No hosted run is inferred from local execution.",
        "",
    ]
    for title, dim in sections:
        idx += [
            f"## {title}",
            "",
            "| Capability IDs | Path/job | Execution status | Version | Latest known run | Limitations |",
            "|---|---|---|---|---|---|",
        ]
        for c in caps:
            paths = c["evidence"]["tests"] + c["evidence"]["workflow_jobs"] or ["—"]
            idx.append(
                f"| `{c['id']}` | {', '.join(f'`{p}`' for p in paths)} | `{c['validation'][dim]}` | not recorded | none retained | {esc('; '.join(c['blockers']) or 'None')} |"
            )
        idx.append("")
    (OUT / "evidence-index.md").write_text("\n".join(idx).rstrip() + "\n")
    (ROOT / "capability-state-counts.json").write_text(
        __import__("json").dumps(dict(sorted(counts.items())), indent=2) + "\n"
    )
    render_docs_site(d, caps, counts)
    print(f"rendered 3 capability documents from {len(caps)} capabilities")


if __name__ == "__main__":
    main()

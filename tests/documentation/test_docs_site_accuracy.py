"""Accuracy checks for the MkDocs site in docs-site/ (see mkdocs.yml)."""

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
SITE = ROOT / "docs-site"
PAGES = sorted(p for p in SITE.rglob("*.md") if "generated" not in p.parts and "includes" not in p.parts)
BLOB = "https://github.com/Jagadeeshck/DataObs/blob/main/"
RELEASE = tuple(map(int, str(yaml.safe_load((ROOT / "helm/dataobs/Chart.yaml").read_text())["version"]).split(".")))
BANNED = ["production-ready", "fully supported", "enterprise-grade", "datadog", "dynatrace", "new relic", "splunk"]


def front_matter(text):
    if text.startswith("---\n"):
        end = text.index("\n---\n", 4)
        return yaml.safe_load(text[4:end]) or {}, text[end + 5 :]
    return {}, text


def test_generated_site_fragments_match_renderer():
    files = sorted((SITE / "generated").glob("*.md"))
    assert files, "docs-site/generated is empty"
    before = {f.name: f.read_bytes() for f in files}
    subprocess.run([sys.executable, "scripts/render_capability_docs.py"], cwd=ROOT, check=True, capture_output=True)
    after = {f.name: f.read_bytes() for f in sorted((SITE / "generated").glob("*.md"))}
    assert before == after
    mark = "<!-- Generated from the machine-readable capability ledger. Do not edit manually. -->"
    assert all(v.decode().startswith(mark) for v in after.values())


def test_pages_do_not_make_banned_claims():
    problems = []
    for page in PAGES:
        fm, body = front_matter(page.read_text())
        for n, line in enumerate(body.splitlines(), 1):
            if line.startswith("--8<--"):
                continue
            low = line.lower()
            for word in BANNED:
                if word in low:
                    problems.append(f"{page.relative_to(ROOT)}:{n} banned phrase {word!r}")
            # Pages may describe the release in this commit (the chart version) but no later DataObs release.
            for found in re.findall(r"\bv?(1\.0\.\d+)\b", low):
                if tuple(map(int, found.split("."))) > RELEASE:
                    problems.append(f"{page.relative_to(ROOT)}:{n} DataObs {found} is newer than this release")
            if re.search(r"\bcertified\b", low) and "<!-- claim:" not in line:
                problems.append(f"{page.relative_to(ROOT)}:{n} 'certified' needs a <!-- claim: ... --> marker")
    assert not problems, "\n".join(problems)


def test_ledger_front_matter_ids_exist():
    ledger = yaml.safe_load((ROOT / "docs/product/capability-ledger.yaml").read_text())
    ids = {c["id"] for c in ledger["capabilities"]}
    for page in PAGES:
        fm, _ = front_matter(page.read_text())
        for cid in fm.get("ledger", []) or []:
            assert cid in ids, f"{page}: unknown capability id {cid}"


def test_state_vocabulary_matches_definitions():
    definitions = (ROOT / "docs/product/capability-status-definitions.md").read_text()
    ledger = yaml.safe_load((ROOT / "docs/product/capability-ledger.yaml").read_text())
    states = {c["state"] for c in ledger["capabilities"]}
    page = (SITE / "concepts/evidence-states.md").read_text()
    for state in states | {"validated", "scaffold", "deprecated"}:
        assert f"**{state}**" in definitions
        assert f"`{state}`" in page


def test_repo_links_resolve_and_routes_and_api_paths_exist():
    routes = (ROOT / "ui/dataobs-console/src/app/routes.ts").read_text()
    route_paths = set(re.findall(r'path:\s*"([^"]+)"', routes))
    openapi = set(json.loads((ROOT / "openapi.json").read_text())["paths"])
    for page in PAGES:
        text = page.read_text()
        for target in re.findall(re.escape(BLOB) + r"([^)\s#`\"]+)", text):
            assert (ROOT / target).exists(), f"{page.relative_to(ROOT)}: missing repo file {target}"
        if "moved" in front_matter(text)[0].get("claims_reviewed", ""):
            continue
        for route in re.findall(r"`(/(?:login|auth/callback|administration/[a-z-]+))`", text):
            assert route in route_paths, f"{page.relative_to(ROOT)}: unknown Console route {route}"
        for api in re.findall(r"`(?:GET |POST |PUT |PATCH |DELETE )?(/api/v1/[A-Za-z0-9_/{}.-]+)", text):
            api = api.split("?")[0]
            assert api in openapi, f"{page.relative_to(ROOT)}: path not in openapi.json: {api}"


def test_version_facts_match_release_files():
    matrix = yaml.safe_load((ROOT / "docs/release/supported-platform-matrix.yaml").read_text())
    compat = yaml.safe_load((ROOT / "docs/release/compatibility-matrix.yaml").read_text())
    manifest = yaml.safe_load((ROOT / "docs/release/beta-1-certification-manifest.yaml").read_text())
    profile = matrix["supported"][0]
    es = str(profile["elasticsearch_version"])
    assert str(manifest["target_elasticsearch_version"]) == es
    chart = yaml.safe_load((ROOT / "helm/dataobs/Chart.yaml").read_text())
    release = str(chart["version"])
    # The release version comes from the chart; the certified profile may lag it until that release's own
    # hosted certification is recorded (the profile is updated in a follow-up docs change, never ahead of evidence).
    assert str(compat["dataobs_version"]) == release == str(chart["appVersion"])
    assert tuple(map(int, str(profile["dataobs_version"]).split("."))) <= tuple(map(int, release.split(".")))
    migrations_manifest = (ROOT / "packages/elastic_store/manifest.py").read_text()
    terminal = str(manifest["terminal_migration"])
    assert f'"{terminal}"' in migrations_manifest
    versions = (SITE / "includes/versions.md").read_text()
    assert f"| DataObs release | `{release}` |" in versions
    assert (
        f"DataObs `{profile['dataobs_version']}`" in versions and f"`{es}`" in versions and f"`{terminal}`" in versions
    )
    # Non-historical pages must not name another Elasticsearch version.
    for page in PAGES:
        fm, body = front_matter(page.read_text())
        if fm.get("claims_reviewed") == "moved":
            continue
        for found in re.findall(r"Elasticsearch(?: / Kibana)?(?: and Kibana)?\s+`?(\d+\.\d+\.\d+)", body):
            assert found == es, f"{page.relative_to(ROOT)}: Elasticsearch {found} != {es}"
        for found in re.findall(r"\b(\d{4}_[a-z0-9_]+)\b", body):
            assert found in {"0001_product_foundation", terminal}, f"{page.relative_to(ROOT)}: migration {found}"


def test_status_pages_use_generated_includes_only():
    page = (SITE / "status/status-by-area.md").read_text()
    assert '--8<-- "docs-site/generated/status-by-area.md"' in page
    profile = (SITE / "operator/prerequisites-and-profile.md").read_text()
    assert '--8<-- "docs-site/generated/platform-profile.md"' in profile


def _ledger_ids():
    ledger = yaml.safe_load((ROOT / "docs/product/capability-ledger.yaml").read_text())
    return [c["id"] for c in ledger["capabilities"]]


def test_per_capability_fragments_exist_for_every_ledger_id():
    names = {f.name for f in (SITE / "generated").glob("capability-*.md")}
    assert names == {f"capability-{cid}.md" for cid in _ledger_ids()}


def test_pages_embed_the_generated_fragment_for_each_ledger_id_they_declare():
    problems = []
    for page in PAGES:
        fm, body = front_matter(page.read_text())
        for cid in fm.get("ledger", []) or []:
            if f'--8<-- "docs-site/generated/capability-{cid}.md"' not in body:
                problems.append(f"{page.relative_to(ROOT)}: declares {cid} without embedding its status table")
    assert not problems, "\n".join(problems)


def test_user_guide_pages_have_status_routes_and_evidence_gaps():
    routes = set(re.findall(r'path:\s*"([^"]+)"', (ROOT / "ui/dataobs-console/src/app/routes.ts").read_text()))
    pages = [p for p in (SITE / "user-guide").glob("*.md") if p.name != "index.md"]
    assert len(pages) == 15
    problems = []
    for page in pages:
        fm, body = front_matter(page.read_text())
        if not fm.get("ledger"):
            problems.append(f"{page.name}: no ledger ids in front matter")
        if "## Evidence gaps" not in body or "## Evidence status" not in body:
            problems.append(f"{page.name}: missing Evidence status or Evidence gaps section")
        for route in re.findall(r"`(/[a-z][A-Za-z0-9/:_-]*|/)`", body):
            if route.startswith("/api/"):
                continue
            if route not in routes:
                problems.append(f"{page.name}: route {route} is not in routes.ts")
    assert not problems, "\n".join(problems)


def test_operator_pages_do_not_call_connectors_supported_and_wiki_is_removed():
    assert not (ROOT / "docs/wiki").exists()
    daily = (SITE / "operator/daily-operations.md").read_text()
    assert "No capability-ledger entry exists for ServiceNow" in daily
    ledger_text = (ROOT / "docs/product/capability-ledger.yaml").read_text().lower()
    assert "servicenow" not in ledger_text
    for page in sorted((SITE / "user-guide").glob("*.md")):
        for n, line in enumerate(page.read_text().splitlines(), 1):
            if re.search(r"\b(is|are) (fully )?supported\b", line, re.I):
                assert "not" in line.lower(), f"{page.name}:{n} possible supported claim"


def test_workflow_has_no_deploy_or_pages():
    wf = (ROOT / ".github/workflows/docs-site.yml").read_text()
    body = "\n".join(line for line in wf.splitlines() if not line.lstrip().startswith("#"))
    assert "deploy-pages" not in body and "pages: write" not in body and "gh-pages" not in body
    assert "mkdocs build --strict" in body


def test_mkdocs_build_strict(tmp_path):
    pytest.importorskip("mkdocs")
    out = tmp_path / "site"
    result = subprocess.run(
        [sys.executable, "-m", "mkdocs", "build", "--strict", "-d", str(out)], cwd=ROOT, capture_output=True, text=True
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert (out / "index.html").exists()
    shutil.rmtree(out, ignore_errors=True)


def test_openapi_is_not_copied_and_hook_points_at_root_file():
    assert not list(SITE.rglob("openapi.json"))
    hook = (SITE / "hooks/openapi_source.py").read_text()
    assert 'ROOT / "openapi.json"' in hook and "parents[2]" in hook
    assert "swagger-ui" in (ROOT / "mkdocs.yml").read_text()


def test_built_site_serves_byte_identical_openapi(tmp_path):
    pytest.importorskip("mkdocs")
    subprocess.run(
        [sys.executable, "-m", "mkdocs", "build", "--strict", "-q", "-d", str(tmp_path / "site")],
        cwd=ROOT,
        check=True,
        capture_output=True,
    )
    assert (tmp_path / "site/api/openapi.json").read_bytes() == (ROOT / "openapi.json").read_bytes()


def test_wiki_landing_links_resolve():
    text = (ROOT / "docs/wiki-landing/Home.md").read_text()
    targets = re.findall(re.escape(BLOB) + r"([^)\s#]+)", text)
    assert targets
    for target in targets:
        assert (ROOT / target).exists(), f"missing {target}"
    assert "http" not in text.replace(BLOB, "")


def test_ledger_api_paths_exist_in_openapi_unless_planned():
    openapi = set(json.loads((ROOT / "openapi.json").read_text())["paths"])
    ledger = yaml.safe_load((ROOT / "docs/product/capability-ledger.yaml").read_text())
    for c in ledger["capabilities"]:
        for path in c["implementation"]["api_paths"]:
            if path.startswith("planned:"):
                continue
            assert path in openapi, f"{c['id']}: ledger api path not in openapi.json: {path}"
    assert '--8<-- "docs-site/generated/api-capabilities.md"' in (SITE / "api/status.md").read_text()


def test_api_guide_cited_paths_exist_in_openapi():
    openapi = set(json.loads((ROOT / "openapi.json").read_text())["paths"])
    cited = 0
    for page in sorted((SITE / "api").glob("*.md")):
        for m in re.findall(
            r"`(?:GET |POST |PUT |PATCH |DELETE )?(/(?:api/v1|auth)/[A-Za-z0-9_/{}.-]*)", page.read_text()
        ):
            cited += 1
            assert m.rstrip("/") in openapi or m in openapi, f"{page.name}: path not in openapi.json: {m}"
    assert cited

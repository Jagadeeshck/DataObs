"""Production images must run as a numeric non-root user so Kubernetes runAsNonRoot can verify them."""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github/workflows/team-0-first-supported-platform-release-v1.yml"
NUMERIC_USER = re.compile(r"^(\d+)(?::(\d+))?$")


def _matrix() -> list[dict]:
    return yaml.safe_load(WORKFLOW.read_text())["jobs"]["build-scan"]["strategy"]["matrix"]["include"]


def _production_dockerfiles() -> list[Path]:
    return [ROOT / entry["dockerfile"] for entry in _matrix()]


def _final_user(dockerfile: Path) -> str | None:
    final_stage = re.split(r"(?im)^FROM\s", dockerfile.read_text())[-1]
    users = re.findall(r"(?im)^USER\s+(\S+)\s*$", final_stage)
    return users[-1] if users else None


def test_every_production_image_is_built_by_the_platform_workflow():
    assert len(_production_dockerfiles()) == 5
    assert all(path.is_file() for path in _production_dockerfiles())


def test_every_production_dockerfile_final_user_is_numeric_and_not_root():
    for dockerfile in _production_dockerfiles():
        user = _final_user(dockerfile)
        match = NUMERIC_USER.match(user or "")
        assert match, f"{dockerfile.name}: final USER {user!r} is not numeric; runAsNonRoot cannot verify it"
        assert int(match.group(1)) != 0 and match.group(2) != "0", f"{dockerfile.name}: final USER is root"


def test_named_dataobs_user_is_created_with_the_numeric_id_it_runs_as():
    for dockerfile in _production_dockerfiles():
        text = dockerfile.read_text()
        if "useradd" not in text:
            continue
        uid = NUMERIC_USER.match(_final_user(dockerfile) or "").group(1)
        assert re.search(rf"useradd [^\n]*--uid {uid}\b", text), f"{dockerfile.name}: useradd does not use uid {uid}"


def test_production_chart_keeps_run_as_non_root():
    values = yaml.safe_load((ROOT / "helm/dataobs/values-production.yaml").read_text())["global"]
    assert values["podSecurityContext"]["runAsNonRoot"] is True
    assert values["securityContext"]["runAsNonRoot"] is True


def _python_entries() -> list[dict]:
    return [entry for entry in _matrix() if entry["entry_module"]]


def test_monitor_runtime_is_not_a_supported_platform_component():
    assert "monitor-runtime" not in {entry["component"] for entry in _matrix()}
    assert "monitor-runtime" not in WORKFLOW.read_text()
    assert "monitor-runtime" not in (ROOT / ".github/workflows/release.yml").read_text()


def test_scanner_worker_is_not_a_supported_platform_component():
    assert "scanner-worker" not in {entry["component"] for entry in _matrix()}
    assert "scanner-worker" not in WORKFLOW.read_text()
    assert "scanner-worker" not in (ROOT / ".github/workflows/release.yml").read_text()
    for values in ("values.yaml", "values-production.yaml"):
        chart_values = yaml.safe_load((ROOT / "helm/dataobs" / values).read_text())
        assert chart_values["scannerWorker"]["enabled"] is False, values
    limitations = (ROOT / "docs/release/known-limitations.md").read_text()
    assert "scanner-worker is not part of the v1.0.0 supported platform" in limitations


def test_every_python_image_smoke_imports_its_entrypoint_as_uid_10001_during_the_build():
    assert {e["component"] for e in _python_entries()} == {
        "api",
        "quality-worker",
        "pathway-worker",
        "kafka-observer",
    }
    for entry in _python_entries():
        text = (ROOT / entry["dockerfile"]).read_text()
        final_stage = re.split(r"(?im)^FROM\s", text)[-1]
        user_at = final_stage.rindex("USER 10001")
        assert f'RUN python -c "import {entry["entry_module"]}"' in final_stage[user_at:], entry["component"]


def test_console_smoke_checks_bundle_and_config_as_the_unprivileged_user():
    final_stage = re.split(r"(?im)^FROM\s", (ROOT / "ui/dataobs-console/Dockerfile").read_text())[-1]
    assert final_stage.rindex("RUN test -s /usr/share/nginx/html/index.html") > final_stage.rindex("USER 101")


def test_platform_workflow_smoke_runs_each_loaded_image_as_the_runtime_user_before_scanning():
    steps = yaml.safe_load(WORKFLOW.read_text())["jobs"]["build-scan"]["steps"]
    names = [step.get("name", "") for step in steps]
    smoke = next(i for i, name in enumerate(names) if name.startswith("Smoke-test"))
    assert names.index("Generate SBOM before any registry authentication") > smoke > 0
    script = steps[smoke]["run"]
    assert "--user 10001:10001" in script and "-c 'import ${{ matrix.entry_module }}'" in script
    assert "/usr/share/nginx/html/index.html" in script and '"$(id -u)" != 0' in script


def _copy_sources(dockerfile: Path) -> list[str]:
    sources: list[str] = []
    for line in dockerfile.read_text().splitlines():
        if line.startswith("COPY ") and "--from" not in line:
            sources.extend(line.split()[1:-1])
    return sources


def test_each_image_copies_every_top_level_package_its_entrypoint_imports(tmp_path: Path):
    """Defects 9-11: a package missing from a Dockerfile COPY list crashed the pod, not the build."""
    for entry in _python_entries():
        image_root = tmp_path / entry["component"]
        image_root.mkdir()
        for source in _copy_sources(ROOT / entry["dockerfile"]):
            origin = ROOT / source
            if origin.is_dir():
                shutil.copytree(origin, image_root / source, ignore=shutil.ignore_patterns("__pycache__"))
        result = subprocess.run(
            [sys.executable, "-c", f"import {entry['entry_module']}"],
            cwd=image_root,
            capture_output=True,
            text=True,
            timeout=120,
        )
        assert result.returncode == 0, f"{entry['component']}: {result.stderr[-400:]}"

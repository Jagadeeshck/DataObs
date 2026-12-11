"""Production images must run as a numeric non-root user so Kubernetes runAsNonRoot can verify them."""

from __future__ import annotations

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github/workflows/team-0-first-supported-platform-release-v1.yml"
NUMERIC_USER = re.compile(r"^(\d+)(?::(\d+))?$")


def _production_dockerfiles() -> list[Path]:
    matrix = yaml.safe_load(WORKFLOW.read_text())["jobs"]["build-scan"]["strategy"]["matrix"]["include"]
    return [ROOT / entry["dockerfile"] for entry in matrix]


def _final_user(dockerfile: Path) -> str | None:
    final_stage = re.split(r"(?im)^FROM\s", dockerfile.read_text())[-1]
    users = re.findall(r"(?im)^USER\s+(\S+)\s*$", final_stage)
    return users[-1] if users else None


def test_every_production_image_is_built_by_the_platform_workflow():
    assert len(_production_dockerfiles()) == 7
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

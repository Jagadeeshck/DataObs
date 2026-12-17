"""DataObs product version must agree across chart, images, API, Console and the compatibility matrix."""

from __future__ import annotations

import json
from pathlib import Path

import yaml

from src.api.app import create_app

ROOT = Path(__file__).resolve().parents[2]
IMAGE_KEYS = (
    "api",
    "console",
    "qualityWorker",
    "pathwayWorker",
    "kafkaObserver",
    "scannerWorker",
    "monitorRuntime",
    "migrationJob",
)


def _yaml(path: str) -> dict:
    return yaml.safe_load((ROOT / path).read_text())


def _chart_version() -> str:
    return str(_yaml("helm/dataobs/Chart.yaml")["version"])


def test_chart_version_matches_app_version_and_console_and_api() -> None:
    chart = _yaml("helm/dataobs/Chart.yaml")
    version = str(chart["version"])
    assert str(chart["appVersion"]) == version
    assert json.loads((ROOT / "ui/dataobs-console/package.json").read_text())["version"] == version
    assert create_app().openapi()["info"]["version"] == version
    assert json.loads((ROOT / "openapi.json").read_text())["info"]["version"] == version


def test_compatibility_matrix_and_image_tags_match_chart() -> None:
    version = _chart_version()
    assert str(_yaml("docs/release/compatibility-matrix.yaml")["dataobs_version"]) == version
    for values in ("values.yaml", "values-production.yaml"):
        doc = _yaml(f"helm/dataobs/{values}")
        for key in IMAGE_KEYS:
            assert str(doc[key]["image"]["tag"]) == version, f"{values}: {key}"


def test_platform_workflow_candidate_default_is_rc_of_chart_version() -> None:
    wf = _yaml(".github/workflows/team-0-first-supported-platform-release-v1.yml")
    triggers = wf.get("on") or wf.get(True)
    default = str(triggers["workflow_dispatch"]["inputs"]["candidate_version"]["default"])
    assert default.rsplit("-rc.", 1)[0] == _chart_version()

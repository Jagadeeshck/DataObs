"""Every pod the chart creates can pull from a private registry.

Regression for v1.0.1 platform run 50019987684: the migration Job (a pre-install/pre-upgrade hook) had no
imagePullSecrets, so with private GHCR packages it pulled anonymously, failed, and blocked every install and upgrade.
"""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[2]
TEMPLATES = ROOT / "helm/dataobs/templates"
PULL = "imagePullSecrets: {{ toYaml .Values.global.imagePullSecrets | nindent 8 }}"


def pod_templates():
    return sorted(p for p in TEMPLATES.rglob("*.yaml") if re.search(r"^\s+containers:", p.read_text(), re.M))


@pytest.mark.parametrize("path", pod_templates(), ids=lambda p: p.name)
def test_every_pod_template_uses_global_pull_secrets(path):
    assert PULL in path.read_text(), f"{path.relative_to(ROOT)} must set imagePullSecrets from global"


def test_migration_job_is_covered():
    assert TEMPLATES / "migration-job.yaml" in pod_templates()


def test_chart_assertions_render_check_covers_pull_secrets():
    """The rendered check runs in CI (terraform-helm job) via scripts/deployment/chart_assertions.sh."""
    text = (ROOT / "scripts/deployment/chart_assertions.sh").read_text()
    assert "global.imagePullSecrets[0].name=chart-assert-pull" in text and '"Job"' in text

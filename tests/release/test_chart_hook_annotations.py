"""Chart hook annotations parse to the intended values.

Regression for v1.0.3 upgrade certification run 53120147947: migration-job.yaml wrote
`{"helm.sh/hook": pre-install,pre-upgrade, ...}` as an unquoted scalar in a YAML flow mapping. The comma ended the
scalar, so the hook was pre-install only (plus a stray `pre-upgrade: null` key) and the migration Job never ran on
`helm upgrade`.
"""

import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).parents[2]
CHART = ROOT / "helm/dataobs"
pytestmark = pytest.mark.skipif(shutil.which("helm") is None, reason="helm binary required (present in CI)")


def render(*extra: str, values: tuple[str, ...]) -> list[dict]:
    cmd = ["helm", "template", "dataobs", str(CHART), "--kube-version", "1.30.0", *extra]
    for v in values:
        cmd += ["-f", v]
    out = subprocess.run(cmd, check=True, capture_output=True, text=True, cwd=ROOT).stdout
    return [d for d in yaml.safe_load_all(out) if d]


@pytest.fixture(scope="module")
def production_values(tmp_path_factory):
    digest = tmp_path_factory.mktemp("v") / "digests.yaml"
    subprocess.run(
        [sys.executable, "scripts/deployment/write_structural_digest_values.py", "--output", str(digest)],
        check=True,
        cwd=ROOT,
    )
    return (str(CHART / "values-production.yaml"), str(digest))


def renders(production_values):
    dev = (str(CHART / "values-development.yaml"),)
    return {
        "dev-install": render(values=dev),
        "dev-upgrade": render("--is-upgrade", values=dev),
        "prod-install": render(values=production_values),
        "prod-upgrade": render("--is-upgrade", values=production_values),
    }


def test_migration_job_runs_on_install_and_upgrade(production_values):
    for name, docs in renders(production_values).items():
        jobs = [
            d
            for d in docs
            if d["kind"] == "Job" and d["metadata"]["labels"].get("app.kubernetes.io/component") == "migration"
        ]
        assert len(jobs) == 1, name
        ann = jobs[0]["metadata"]["annotations"]
        assert ann == {
            "helm.sh/hook": "pre-install,pre-upgrade",
            "helm.sh/hook-weight": "-10",
            "helm.sh/hook-delete-policy": "before-hook-creation",
        }, name


def test_no_rendered_annotation_or_label_has_null_value(production_values):
    """A null value in annotations/labels is the signature of an unquoted comma splitting a flow-map scalar."""
    bad = []
    for name, docs in renders(production_values).items():
        for d in docs:
            meta_maps = [d.get("metadata", {})]
            tmpl = d.get("spec", {}).get("template", {}) if isinstance(d.get("spec"), dict) else {}
            meta_maps.append(tmpl.get("metadata", {}))
            for meta in meta_maps:
                for field in ("annotations", "labels"):
                    for k, v in (meta.get(field) or {}).items():
                        if v is None:
                            bad.append(f"{name}: {d['kind']}/{d['metadata'].get('name')} {field}.{k}")
    assert not bad, bad

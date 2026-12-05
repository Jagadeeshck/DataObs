"""Dispatch request shape of the Beta 1 integrated certification orchestrator."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
SHA = "d1cad175e5d6b2cb662530f781ba4ea13f64a271"
MANIFEST = ROOT / "docs/release/beta-1-certification-manifest.yaml"


def _load():
    spec = importlib.util.spec_from_file_location(
        "dispatch_beta", ROOT / "scripts/release/dispatch_beta_certification.py"
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _mandatory() -> list[str]:
    m = yaml.safe_load(MANIFEST.read_text())
    return sorted({e["workflow"] for e in m["capabilities"] if e["mandatory_for_beta"]})


def _declared(workflow: str) -> set[str]:
    doc = yaml.safe_load((ROOT / ".github/workflows" / workflow).read_text())
    dispatch = (doc.get(True) or doc.get("on"))["workflow_dispatch"] or {}
    return set(dispatch.get("inputs") or {})


@pytest.mark.parametrize("workflow", _mandatory())
def test_dispatch_inputs_are_declared_by_child(workflow: str) -> None:
    mod = _load()
    args = mod.dispatch_args("o/r", workflow, "main", ROOT / ".github/workflows" / workflow, SHA)
    sent = {a.split("=", 1)[0][len("inputs[") : -1] for a in args if a.startswith("inputs[")}
    assert sent <= _declared(workflow), f"{workflow} would get undeclared inputs {sent - _declared(workflow)}"
    assert "ref=main" in args


def test_inputs_sent_when_child_declares_target_sha(tmp_path: Path) -> None:
    wf = tmp_path / "c.yml"
    wf.write_text(
        "on:\n  workflow_dispatch:\n    inputs:\n      target_sha: {required: true, type: string}\njobs: {}\n"
    )
    args = _load().dispatch_args("o/r", "c.yml", "main", wf, SHA)
    assert f"inputs[target_sha]={SHA}" in args


@pytest.mark.parametrize("ref,expected", [("refs/heads/main", "main"), ("main", "main"), ("release/x", "release/x")])
def test_release_ref_is_normalized_to_branch_name(ref: str, expected: str) -> None:
    assert _load().branch_name(ref) == expected


def test_non_branch_ref_is_rejected() -> None:
    with pytest.raises(SystemExit):
        _load().branch_name("refs/tags/v1")

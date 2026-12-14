"""supportability-contracts.json must come from a real support-bundle run, never a constant pass."""

import json
import re
import subprocess
from pathlib import Path

import pytest

from scripts.operations import collect_support_bundle
from scripts.operations import generate_supportability_evidence as gen

ROOT = Path(__file__).resolve().parents[2]


def _sha() -> str:
    return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()


def test_generated_contracts_document_is_derived_from_the_real_collector(tmp_path):
    gen.generate(tmp_path, _sha())
    doc = json.loads((tmp_path / "supportability-contracts.json").read_text())
    assert doc["state"] == "pass" and doc["sha"] == _sha() and doc["failures"] == []
    bundle = doc["bundle"]
    assert bundle["redaction_verified"] is True and bundle["canary_present"] is False
    assert set(bundle["members"]) == gen.EXPECTED_MEMBERS
    assert {"authorization", "token", "password", "api_key", "private_key"} <= set(bundle["planted_keys_reported"])
    gen.verify(tmp_path, _sha())


def test_generator_has_no_hard_coded_pass_for_the_contracts_document():
    source = (ROOT / "scripts/operations/generate_supportability_evidence.py").read_text()
    assert not re.search(r"json\.dumps\(\{\"state\": \"pass\", \"sha\"", source)
    assert "bundle_evidence(" in source


def test_generation_fails_and_records_fail_when_the_collector_stops_redacting(tmp_path, monkeypatch):
    monkeypatch.setattr(collect_support_bundle, "redact", lambda value, path="$", depth=0, findings=None: value)
    with pytest.raises(ValueError, match="supportability evidence failed"):
        gen.generate(tmp_path, _sha())
    doc = json.loads((tmp_path / "supportability-contracts.json").read_text())
    assert doc["state"] == "fail"
    assert any("canary" in p or "redaction" in p for p in doc["failures"])


def test_generation_fails_when_a_contract_is_invalid(tmp_path, monkeypatch):
    def broken() -> None:
        raise AssertionError("known issue duplicated")

    monkeypatch.setattr(gen, "validate_contracts", broken)
    with pytest.raises(ValueError, match="supportability evidence failed"):
        gen.generate(tmp_path, _sha())
    assert json.loads((tmp_path / "supportability-contracts.json").read_text())["state"] == "fail"


def test_generation_fails_when_the_leak_scan_is_blind(tmp_path, monkeypatch):
    monkeypatch.setattr(gen, "scan_leaks", lambda *_a, **_k: [])
    with pytest.raises(ValueError, match="leak scan is blind"):
        gen.generate(tmp_path, _sha())

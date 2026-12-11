import json
from pathlib import Path

from scripts.security.build_dependency_report import build_report

SHA = "a" * 40


def runner(pip=None, pnpm=None, pip_code=0, pnpm_code=0):
    def run(command, cwd):
        if command[0] == "pip-audit":
            return pip_code, json.dumps(pip) if pip is not None else "boom"
        return pnpm_code, json.dumps(pnpm) if pnpm is not None else "boom"

    return run


CLEAN_PIP = {"dependencies": [{"name": "x", "version": "1", "vulns": []}]}
CLEAN_PNPM = {"metadata": {"vulnerabilities": {"low": 2, "high": 0, "critical": 0}}}


def test_clean_audits_pass():
    assert build_report(SHA, "o/r", runner(CLEAN_PIP, CLEAN_PNPM), Path("."))["status"] == "pass"


def test_pip_vulnerability_fails():
    pip = {"dependencies": [{"name": "bad", "version": "1", "vulns": [{"id": "PYSEC-1"}]}]}
    report = build_report(SHA, "o/r", runner(pip, CLEAN_PNPM, pip_code=1), Path("."))
    assert report["status"] == "fail" and report["results"][0]["vulnerable_packages"] == ["bad"]


def test_pnpm_high_fails_but_low_does_not():
    pnpm = {"metadata": {"vulnerabilities": {"high": 1, "critical": 0}}}
    assert build_report(SHA, "o/r", runner(CLEAN_PIP, pnpm, pnpm_code=1), Path("."))["status"] == "fail"


def test_unparsable_tool_output_is_error_never_pass():
    assert build_report(SHA, "o/r", runner(None, CLEAN_PNPM), Path("."))["status"] == "error"
    assert build_report(SHA, "o/r", runner(CLEAN_PIP, None), Path("."))["status"] == "error"

from __future__ import annotations

from pathlib import Path

from scripts.certification.console_envelope_results import derive

WIDTHS = ("320", "375", "768", "1024", "1440")


def _junit(path: Path, names: list[str], *, skipped: bool = False, failed: bool = False) -> None:
    cases = "".join(f'<testcase name="{n}" classname="chromium firefox webkit"/>' for n in names)
    if skipped:
        cases += '<testcase name="s"><skipped/></testcase>'
    if failed:
        cases += '<testcase name="f"><failure/></testcase>'
    count = len(names) + int(skipped) + int(failed)
    path.write_text(
        f'<testsuites><testsuite name="x" tests="{count}" failures="{int(failed)}" errors="0" '
        f'skipped="{int(skipped)}">{cases}</testsuite></testsuites>'
    )


def _populate(run: Path) -> None:
    (run / "status").mkdir(parents=True)
    for name in ("typecheck", "lint", "format", "build", "bundle"):
        (run / "status" / f"{name}.exit").write_text("0\n")
    for gate in ("team-boundaries", "generated-artifacts", "docs-links", "capability-ledger", "migration-immutability"):
        (run / "status" / f"policy-{gate}.exit").write_text("0\n")
    (run / "production-assets.txt").write_text("1 dist/index.html\n")
    _junit(run / "console-junit.xml", ["unit"])
    _junit(run / "playwright.xml", [f"shared release shell is accessible at {w}px" for w in WIDTHS])


def test_all_pass(tmp_path: Path) -> None:
    _populate(tmp_path)
    assert set(derive(tmp_path).values()) == {"pass"}


def test_empty_run_is_never_pass(tmp_path: Path) -> None:
    assert "pass" not in derive(tmp_path).values()


def test_missing_playwright_is_not_run(tmp_path: Path) -> None:
    _populate(tmp_path)
    (tmp_path / "playwright.xml").unlink()
    results = derive(tmp_path)
    assert results["browser"] == results["accessibility"] == "not_run"
    assert results["typecheck"] == "pass"


def test_failures_and_skips_are_not_pass(tmp_path: Path) -> None:
    _populate(tmp_path)
    (tmp_path / "status" / "typecheck.exit").write_text("2\n")
    _junit(tmp_path / "playwright.xml", [f"shared release shell is accessible at {w}px" for w in WIDTHS], failed=True)
    _junit(tmp_path / "console-junit.xml", ["unit"], skipped=True)
    results = derive(tmp_path)
    assert results["typecheck"] == results["browser"] == results["accessibility"] == results["unit"] == "fail"


def test_missing_width_fails_accessibility(tmp_path: Path) -> None:
    _populate(tmp_path)
    _junit(tmp_path / "playwright.xml", ["shared release shell is accessible at 320px"])
    assert derive(tmp_path)["accessibility"] == "fail"


def test_missing_policy_gate_is_not_pass(tmp_path: Path) -> None:
    _populate(tmp_path)
    (tmp_path / "status" / "policy-docs-links.exit").unlink()
    assert derive(tmp_path)["policy"] == "not_run"

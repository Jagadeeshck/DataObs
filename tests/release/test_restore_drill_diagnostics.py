"""The restore drill must capture the restore namespace on failure before restore_cleanup deletes it."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "scripts/platform_certification/restore_drill.sh"
WORKFLOW = Path(__file__).resolve().parents[2] / ".github/workflows/team-0-first-supported-platform-release-v1.yml"


def _function(name: str) -> str:
    match = re.search(rf"^{name}\(\) \{{\n.*?^\}}\n", SCRIPT.read_text(), re.S | re.M)
    assert match, name
    return match.group(0)


def test_diagnostics_capture_runs_before_namespace_deletion() -> None:
    cleanup = _function("restore_cleanup")
    assert cleanup.index("restore_diagnostics") < cleanup.index("delete namespace")
    body = _function("restore_diagnostics")
    for needle in (
        "get pods,jobs,deploy -o wide",
        "get events",
        "describe pod -l app.kubernetes.io/component=api",
        "--all-containers --tail=200",
        "/proxy/readyz",
        "restore_redact",
        "^fail",
    ):
        assert needle in body, needle


def test_diagnostics_directory_is_uploaded_by_the_workflow() -> None:
    assert "dataobs-platform/diagnostics" in WORKFLOW.read_text()
    assert 'PHASE_DIAG="$PLATFORM_WORK_DIR/diagnostics"' in (SCRIPT.parent / "common.sh").read_text()


def test_restore_redact_removes_secret_values() -> None:
    script = _function("restore_redact") + "\nprintf 'a pw-secret-1 b tok-abc-2 c plain\\n' | restore_redact\n"
    env = {
        "ES2_PASSWORD": "pw-secret-1",
        "RESTORE_REDACT_VALUES": "tok-abc-2\n",
        "PATH": "/usr/bin:/bin:/usr/local/bin",
    }
    out = subprocess.run(["bash", "-c", script], env=env, capture_output=True, text=True, check=True).stdout
    assert "pw-secret-1" not in out and "tok-abc-2" not in out and "plain" in out

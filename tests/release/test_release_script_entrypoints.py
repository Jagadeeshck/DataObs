"""Release scripts invoked as ``python scripts/release/<name>.py`` must import from a clean cwd."""

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("script", ["verify_supported_platform.py", "build_supported_platform.py"])
def test_script_runs_from_clean_cwd_without_pythonpath(script, tmp_path):
    env = {"PATH": "/usr/bin:/bin"}
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts/release" / script), "--help"],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert "usage" in result.stdout.lower()

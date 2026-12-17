"""Every image stage that ships to users applies Debian/Alpine security updates at build time.

Regression for v1.0.0: kafka-observer and pathway-worker skipped `apt-get upgrade` and shipped OpenSSL packages with
published fixes (HIGH CVE-2026-107494, CVE-2026-124709).
"""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[2]
DEBIAN = [
    "Dockerfile.api",
    "Dockerfile.quality",
    "Dockerfile.pathway-worker",
    "Dockerfile.kafka-observer",
    "Dockerfile.scanner",
    "Dockerfile.monitor-runtime",
]


def final_stage(text: str) -> str:
    return re.split(r"^FROM ", text, flags=re.M)[-1]


@pytest.mark.parametrize("name", DEBIAN)
def test_debian_runtime_stage_applies_security_updates(name):
    stage = final_stage((ROOT / name).read_text())
    assert re.search(r"apt-get update && apt-get upgrade -y", stage), f"{name}: final stage must run apt-get upgrade"
    assert stage.index("apt-get upgrade") < stage.index("USER "), f"{name}: upgrade must run before dropping root"


def test_console_runtime_stage_applies_security_updates():
    stage = final_stage((ROOT / "ui/dataobs-console/Dockerfile").read_text())
    assert "apk upgrade --no-cache" in stage


NOT_SHIPPED = {"Dockerfile.poc"}  # legacy pre-product POC image; built by no workflow


def test_every_release_dockerfile_is_covered():
    shipped = {p.name for p in ROOT.glob("Dockerfile.*")} - NOT_SHIPPED
    assert shipped <= set(DEBIAN), f"new Dockerfile without an OS-update check: {sorted(shipped - set(DEBIAN))}"

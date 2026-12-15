"""Authoritative release metadata derived from executable repository state."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from packages.elastic_store.manifest import migrations  # noqa: E402

ELASTICSEARCH_VERSION = "9.5.7"
REPOSITORY = "Jagadeeshck/DataObs"


def terminal_migration() -> str:
    """Return the terminal executable migration; never cache this in generated data."""
    registry = migrations()
    if not registry:
        raise RuntimeError("migration registry is empty")
    return registry[-1].migration_id


if __name__ == "__main__":
    print(terminal_migration())

"""Role dispatcher: `python app.py <seed|ingest|enrich|batch|generator|pgfault|decoy> [args]`."""

from __future__ import annotations

import importlib
import sys

ROLES = {"seed", "ingest", "enrich", "batch", "generator", "pgfault", "decoy"}

if __name__ == "__main__":
    if len(sys.argv) < 2 or sys.argv[1] not in ROLES:
        sys.exit(f"usage: app.py <{'|'.join(sorted(ROLES))}>")
    module = importlib.import_module(sys.argv[1])
    if sys.argv[1] == "batch":
        sys.exit(module.main(sys.argv[2:]))
    module.main()

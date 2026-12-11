"""Exact, scripted 9.5.x -> 9.6.0 switch of ACTIVE pins only.

Scope: tracked files outside historical evidence/docs. Replaces the exact tokens
`9.5.5` (server/stack) and `elasticsearch[async]==9.5.0` / `9.5.0` client pin.
Skips: evidence/, certification/, docs/ (except docs/release/compatibility-matrix.yaml handled
separately), .kiro/, .agents/, README*, RELEASE.md, migrations, lockfiles, services/ comments,
and pure comment lines in tests.
"""

import pathlib
import re
import subprocess

SKIP = (
    "evidence/",
    "certification/",
    "docs/",
    ".kiro/",
    ".agents/",
    "README",
    "RELEASE.md",
    "ui/",
    "services/",
    "kibana/",
)
files = subprocess.check_output(["git", "grep", "-lE", r"9\.5\.[05]"], text=True).split()
changed = []
for f in files:
    if f.startswith(SKIP) or "migration" in f.lower() and f.startswith("packages/"):
        continue
    p = pathlib.Path(f)
    out = []
    for line in p.read_text().splitlines(keepends=True):
        is_comment = f.startswith("tests/") and line.lstrip().startswith("#")
        if not is_comment:
            line = line.replace("9.5.5", "9.6.0")
            line = re.sub(r"(elasticsearch(?:\[async\])?==)9\.5\.0", r"\g<1>9.6.0", line)
        out.append(line)
    new = "".join(out)
    if new != p.read_text():
        p.write_text(new)
        changed.append(f)
print(len(changed))
print("\n".join(changed))

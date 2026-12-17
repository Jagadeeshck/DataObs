"""MkDocs hook: publish the repository-root openapi.json as api/openapi.json without keeping a copy in docs-site/."""

import json
from pathlib import Path

from mkdocs.structure.files import File

ROOT = Path(__file__).resolve().parents[2]
OPENAPI = ROOT / "openapi.json"


def on_files(files, config):
    if not OPENAPI.is_file():
        raise FileNotFoundError(f"openapi.json not found at {OPENAPI}")
    document = json.loads(OPENAPI.read_text(encoding="utf-8"))
    if not isinstance(document.get("paths"), dict):
        raise ValueError("openapi.json has no 'paths' object")
    generated = File.generated(config, "api/openapi.json", abs_src_path=str(OPENAPI))
    files.append(generated)
    return files

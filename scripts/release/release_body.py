#!/usr/bin/env python3
"""Decide GitHub release kind and body for a release tag (consumed by release.yml).
GA tag ``vX.Y.Z``: prerelease=false and the body is ``docs/release/vX.Y.Z-release-notes.md``. Fails closed when the notes
are missing or still contain DRAFT. Pre-release tags (``-rc.N``, ``-beta.N``, any ``-suffix``): prerelease=true and the
notes file is used when present, otherwise a short generic body.
The notes may end with a section whose heading starts with ``## For the v`` (text applied by the owner to another release,
for example the v0.1.0 warning). That section is not part of this release body.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SEMVER = re.compile(r"^v(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(-[0-9A-Za-z.-]+)?(\+[0-9A-Za-z.-]+)?$")
SEPARATE_SECTION = re.compile(r"^## For the v\S+ GitHub release body", re.M)
GENERIC_PRERELEASE_BODY = (
    "## Pre-release\n"
    "DataObs pre-release for evaluation. It is not a general-availability release. Pin every component to the tag, the "
    "immutable `sha-<commit>` tag, or the digest recorded in `dataobs-release-manifest.json`.\n"
)


# An unfilled template slot such as "[ADVISORY LINK: the owner inserts ...]" must never reach a published release.
PLACEHOLDER = re.compile(r"\[[A-Z][A-Z0-9 _-]{2,}:[^\]\n]*\]|\bTODO\b|\bTBD\b")


class ReleaseBodyError(ValueError):
    """Raised when a release body cannot be produced safely."""


def release_body(tag: str, root: Path = ROOT) -> tuple[bool, str]:
    """Return (prerelease, body) for ``tag``."""
    match = SEMVER.fullmatch(tag)
    if not match:
        raise ReleaseBodyError(f"{tag!r} is not a semantic version tag")
    prerelease = match.group(4) is not None
    notes = root / "docs" / "release" / f"{tag}-release-notes.md"
    if not notes.is_file():
        if not prerelease:
            raise ReleaseBodyError(f"GA tag {tag} requires {notes.relative_to(root)}")
        return True, GENERIC_PRERELEASE_BODY
    text = notes.read_text(encoding="utf-8")
    if "DRAFT" in text:
        raise ReleaseBodyError(f"{notes.relative_to(root)} still contains DRAFT")
    placeholder = PLACEHOLDER.search(text)
    if placeholder:
        raise ReleaseBodyError(f"{notes.relative_to(root)} still contains a placeholder: {placeholder.group(0)[:80]}")
    section = SEPARATE_SECTION.search(text)
    body = (text[: section.start()] if section else text).rstrip() + "\n"
    if not body.strip():
        raise ReleaseBodyError(f"{notes.relative_to(root)} has no release body")
    return prerelease, body


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tag", required=True)
    parser.add_argument("--body-file", type=Path, required=True)
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args()
    try:
        prerelease, body = release_body(args.tag, args.root)
    except ReleaseBodyError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    args.body_file.write_text(body, encoding="utf-8")
    print(f"prerelease={'true' if prerelease else 'false'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Check the live FastAPI registry against the authoritative v1 route policy.

Every operation of the application, including those of routers added with ``include_router``, must be either an
explicitly reviewed public route or have exactly one policy classification and an authentication dependency.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any, Iterable, Iterator

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from src.api.app import create_app
from src.config.settings import load_settings
from src.security.route_policy import (
    DEVELOPMENT_DOCS_ROUTES,
    EXPLICIT_ROUTES,
    PUBLIC_ROUTES,
    RULES,
    matching_rule,
    permission_for_route,
)

_SKIPPED_METHODS = {"HEAD", "OPTIONS"}


def _has_auth_dependency(route: Any) -> bool:
    dependant = getattr(route, "dependant", None)
    return any(getattr(item.call, "__name__", "") == "require_auth" for item in getattr(dependant, "dependencies", ()))


def iter_routes(routes: Iterable[Any]) -> Iterator[Any]:
    """Yield every concrete route, recursing into routers added with ``include_router``.

    FastAPI keeps included routers as ``_IncludedRouter`` objects whose routes are only visible through their
    effective route contexts (full prefixed path plus router-level dependencies).
    """
    for route in routes:
        contexts = getattr(route, "effective_route_contexts", None)
        if callable(contexts):
            for context in contexts():
                yield getattr(context, "starlette_route", None) or context
        else:
            yield route


def policy_match_count(method: str, path: str) -> int:
    """Number of classifications for an operation: one explicit entry, or the matching regex rules."""
    if (method, path) in EXPLICIT_ROUTES:
        return 1
    return sum(1 for rule in RULES if method in rule.methods and rule.pattern.fullmatch(path))


def build_report(runtime_env: str = "development") -> dict[str, Any]:
    base = load_settings()
    settings = replace(base, runtime=replace(base.runtime, env=runtime_env), store_backend="memory")  # type: ignore[arg-type]
    docs_allowed = runtime_env in {"development", "test"}
    rows: list[dict[str, Any]] = []
    errors: list[str] = []
    for route in iter_routes(create_app(settings=settings).routes):
        path = getattr(route, "path", "")
        for method in sorted((getattr(route, "methods", None) or set()) - _SKIPPED_METHODS):
            key = (method, path)
            protected = _has_auth_dependency(route)
            public = key in PUBLIC_ROUTES or (docs_allowed and key in DEVELOPMENT_DOCS_ROUTES)
            row: dict[str, Any] = {"method": method, "path": path, "public": public, "protected": protected}
            if public:
                row["policy"] = "public"
                if protected:
                    errors.append(f"allowlisted public route unexpectedly requires authentication: {method} {path}")
            else:
                count = policy_match_count(method, path)
                if count == 0:
                    errors.append(f"uncovered route: {method} {path}")
                    row["policy"] = "missing"
                elif count > 1:
                    errors.append(f"ambiguous route policy ({count} rules): {method} {path}")
                    row["policy"] = "ambiguous"
                else:
                    rule = matching_rule(method, path)
                    permission = permission_for_route(method, path)
                    row.update(
                        policy=rule.name if rule else "missing", permission=permission.value if permission else None
                    )
                if not protected:
                    errors.append(f"protected route has no authentication dependency: {method} {path}")
            rows.append(row)
    return {
        "schema_version": "1.0",
        "runtime_env": runtime_env,
        "status": "pass" if not errors else "fail",
        "route_count": len(rows),
        "routes": sorted(rows, key=lambda row: (row["path"], row["method"])),
        "errors": sorted(set(errors)),
    }


# Compatibility name used by the focused security suite.
inspect_routes = build_report


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    report = build_report("development")
    # poc and production serve no interactive docs and authenticate /openapi.json: check that mode too.
    production = build_report("production")
    report["production"] = production
    report["errors"] = sorted(set(report["errors"]) | {f"[production] {e}" for e in production["errors"]})
    report["status"] = "pass" if not report["errors"] else "fail"
    rendered = json.dumps(report, indent=2, sort_keys=True) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered, encoding="utf-8")
    print(rendered, end="")
    return 0 if report["status"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())

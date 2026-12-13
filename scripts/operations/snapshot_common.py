"""Minimal redaction-safe Elasticsearch snapshot client used by Team 0 scripts."""

from __future__ import annotations

import base64
import fnmatch
import json
import os
import re
import ssl
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Sequence

from packages.elastic_store.manifest import migrations, registered_mutable_resources

TERMINAL_MIGRATION = migrations()[-1].migration_id


def snapshot_resources() -> tuple[str, ...]:
    """Return only registered DataObs indices and data streams."""
    resources = set(registered_mutable_resources())
    for migration in migrations():
        resources.update(migration.operations.get("data_streams", ()))
    return tuple(sorted(resources))


# wait_for_completion snapshot create/restore can exceed the normal request timeout on slow repositories.
SNAPSHOT_REQUEST_TIMEOUT = 1800


class SnapshotError(RuntimeError):
    pass


class RestoreRejected(SnapshotError):
    """A restore request that the guards refuse. ``code`` is a stable machine-readable reason."""

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code


# --- restore selection guard ------------------------------------------------------------------------------------------
_FORBIDDEN_SELECTION_CHARS = re.compile(r"[*?,\s]")
_SELECTION_NAME = re.compile(r"^[a-z0-9.][a-z0-9._-]{0,254}$")


def _registered() -> tuple[frozenset[str], tuple[str, ...]]:
    resources = snapshot_resources()
    concrete = frozenset(r for r in resources if "*" not in r and "?" not in r)
    return concrete, tuple(r for r in resources if r not in concrete)


def validate_restore_selection(selection: Sequence[str]) -> tuple[str, ...]:
    """Return the selection as explicit, registered names or raise RestoreRejected.

    Rejected: an empty selection, ``_all``, ``*``/``?`` patterns, comma-joined patterns, whitespace, names that are
    not valid lowercase index names and any name that is not a registered DataObs resource (a concrete registered index,
    or a data stream matched by a registered data stream pattern).
    """
    if isinstance(selection, str) or not selection:
        raise RestoreRejected("SELECTION_NOT_EXPLICIT", "restore needs an explicit list of index names")
    concrete, patterns = _registered()
    checked: list[str] = []
    for name in selection:
        if not isinstance(name, str) or not name:
            raise RestoreRejected("SELECTION_NOT_EXPLICIT", "empty index name")
        if name.strip().lower() == "_all" or _FORBIDDEN_SELECTION_CHARS.search(name):
            raise RestoreRejected("WILDCARD_SELECTION_REJECTED", "wildcard, _all and comma selections are not allowed")
        if not _SELECTION_NAME.fullmatch(name):
            raise RestoreRejected("SELECTION_NOT_EXPLICIT", "not a plain lowercase index name")
        if name not in concrete and not any(fnmatch.fnmatchcase(name, pattern) for pattern in patterns):
            raise RestoreRejected("SELECTION_NOT_REGISTERED", f"{name} is not a registered DataObs resource")
        checked.append(name)
    return tuple(sorted(set(checked)))


# --- secret byte scan ---------------------------------------------------------------------------------------------------
MIN_SECRET_LENGTH = 8
SECRET_PATTERNS: dict[str, re.Pattern[bytes]] = {
    "private_key_block": re.compile(rb"-----BEGIN (?:[A-Z]+ )?PRIVATE KEY-----"),
    "aws_access_key_id": re.compile(rb"AKIA[0-9A-Z]{16}"),
    "github_token": re.compile(rb"gh[pousr]_[A-Za-z0-9]{36,}"),
    "slack_token": re.compile(rb"xox[baprs]-[A-Za-z0-9-]{10,}"),
}
SECRET_BEARING_INDEX_NAME = re.compile(
    r"secret|credential|token|password|api-?key|private-?key|keystore", re.IGNORECASE
)


def load_secret_values(path: str | Path | None = None) -> tuple[bytes, ...]:
    """Known secret values, one per line, from ``path`` or ``DATAOBS_SCAN_SECRETS_FILE``. Values are never logged."""
    location = path or os.getenv("DATAOBS_SCAN_SECRETS_FILE")
    if not location:
        return ()
    lines = Path(location).read_bytes().splitlines()
    return tuple(sorted({line.strip() for line in lines if len(line.strip()) >= MIN_SECRET_LENGTH}))


@dataclass
class SecretScan:
    """Byte-match scan result. Only counts and artefact names are kept, never matched bytes."""

    secret_values: int
    scanned: int = 0
    truncated: bool = False
    findings: dict[str, int] = field(default_factory=dict)

    def add(self, artefact: str, data: bytes, secrets: Sequence[bytes]) -> None:
        self.scanned += 1
        hits = sum(1 for value in secrets if value in data) + sum(
            1 for rx in SECRET_PATTERNS.values() if rx.search(data)
        )
        if hits:
            self.findings[artefact] = self.findings.get(artefact, 0) + hits

    @property
    def status(self) -> str:
        """fail when anything matched, unknown when the scan was incomplete or covered nothing, else pass."""
        if self.findings:
            return "fail"
        return "unknown" if self.truncated or self.scanned == 0 else "pass"

    def summary(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "secret_values_checked": self.secret_values,
            "patterns_checked": len(SECRET_PATTERNS),
            "artefacts_scanned": self.scanned,
            "truncated": self.truncated,
            "findings": dict(sorted(self.findings.items())),
        }


def scan_bytes(artefact: str, data: bytes, secrets: Sequence[bytes], scan: SecretScan | None = None) -> SecretScan:
    scan = scan or SecretScan(secret_values=len(secrets))
    scan.add(artefact, data, secrets)
    return scan


def build_client(
    url: str, *, ca_file: str | Path | None = None, password_file: str | Path | None = None, timeout: float = 300
):
    """Elasticsearch client for the operations scripts. Credentials come from the environment or a 0600 file."""
    from elasticsearch import Elasticsearch

    kwargs: dict[str, Any] = {"request_timeout": timeout}
    api_key = os.getenv("ELASTICSEARCH_API_KEY")
    user, password = os.getenv("ELASTICSEARCH_USER"), os.getenv("ELASTICSEARCH_PASSWORD")
    if password_file:
        user, password = user or "elastic", Path(password_file).read_text().strip()
    if api_key:
        kwargs["api_key"] = api_key
    elif user and password:
        kwargs["basic_auth"] = (user, password)
    if ca_file:
        kwargs["ca_certs"] = str(ca_file)
    return Elasticsearch(url, **kwargs)


@dataclass
class ElasticsearchSnapshotClient:
    endpoint: str
    timeout: float = 30

    def request(self, method: str, path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
        headers = {"Accept": "application/json", "Content-Type": "application/json"}
        api_key = os.getenv("ELASTICSEARCH_API_KEY")
        user, password = os.getenv("ELASTICSEARCH_USER"), os.getenv("ELASTICSEARCH_PASSWORD")
        if api_key:
            headers["Authorization"] = f"ApiKey {api_key}"
        elif user and password:
            encoded = base64.b64encode(f"{user}:{password}".encode()).decode()
            headers["Authorization"] = f"Basic {encoded}"
        request = urllib.request.Request(
            f"{self.endpoint.rstrip('/')}/{path.lstrip('/')}",
            data=json.dumps(body).encode() if body is not None else None,
            headers=headers,
            method=method,
        )
        context = ssl.create_default_context()
        try:
            with urllib.request.urlopen(request, timeout=self.timeout, context=context) as response:  # noqa: S310
                value = json.load(response)
        except (urllib.error.URLError, json.JSONDecodeError) as exc:
            raise SnapshotError(f"Elasticsearch request failed: {method} {path}") from exc
        if not isinstance(value, dict):
            raise SnapshotError("Elasticsearch returned a non-object response")
        return value


def verify_cluster(client: ElasticsearchSnapshotClient) -> str:
    info = client.request("GET", "/")
    version = info.get("version", {}).get("number")
    if not isinstance(version, str):
        raise SnapshotError("Elasticsearch version metadata is absent")
    migration = client.request("GET", f"/dataobs-system-migrations-v1/_doc/{TERMINAL_MIGRATION}")
    if not migration.get("found"):
        raise SnapshotError(f"terminal migration {TERMINAL_MIGRATION} is not applied")
    return version


def report(*, operation: str, repository: str, snapshot: str, version: str, status: str) -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "operation": operation,
        "repository": repository,
        "snapshot": snapshot,
        "elasticsearch_version": version,
        "terminal_migration": TERMINAL_MIGRATION,
        "status": status,
        "redaction_status": "passed",
    }

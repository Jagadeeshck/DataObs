"""Shared host lock so concurrent local CI runs never contend for Docker ports/containers.

The lock is the directory /tmp/dataobs-local-ci.lock (mkdir is atomic). ``owner`` records who holds it.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import os
import shutil
import sys
import time
from pathlib import Path
from typing import Iterator

LOCK_DIR = Path("/tmp/dataobs-local-ci.lock")
RETRY_SECONDS = 120


class LockTimeout(RuntimeError):
    pass


def owner_text(path: Path = LOCK_DIR) -> str:
    try:
        return (path / "owner").read_text().strip() or "unknown owner"
    except OSError:
        return "unknown owner (no owner file)"


def owner_record() -> str:
    session = os.environ.get("DATAOBS_SESSION_ID") or os.environ.get("KIRO_SESSION_ID") or f"pid-{os.getpid()}"
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return f"session={session} workflow=local_ci.py pid={os.getpid()} started={stamp}"


def acquire(timeout: float, path: Path = LOCK_DIR, retry: float = RETRY_SECONDS, log=print) -> None:
    deadline = time.monotonic() + timeout
    while True:
        try:
            path.mkdir()
            break
        except FileExistsError:
            current = owner_text(path)
            if time.monotonic() >= deadline:
                raise LockTimeout(f"{path} is held by: {current}; gave up after {timeout:.0f}s") from None
            log(
                f"waiting for {path} held by: {current}; retry in {min(retry, max(0, deadline - time.monotonic())):.0f}s"
            )
            time.sleep(min(retry, max(0.0, deadline - time.monotonic())))
    (path / "owner").write_text(owner_record() + "\n")


def release(path: Path = LOCK_DIR) -> None:
    # Only remove a lock this process created.
    if f"pid={os.getpid()} " in owner_text(path):
        shutil.rmtree(path, ignore_errors=True)


@contextlib.contextmanager
def held(timeout: float, path: Path = LOCK_DIR, retry: float = RETRY_SECONDS, log=print) -> Iterator[None]:
    acquire(timeout, path, retry, log)
    try:
        yield
    finally:
        release(path)


if __name__ == "__main__":
    sys.exit(0)

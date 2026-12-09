#!/usr/bin/env bash
# Run a command, record its real exit code under $CONSOLE_EVIDENCE_DIR/status/<name>.exit, and propagate it.
# Usage: record_step_result.sh <name> <command> [args...]
set -u
name="$1"
shift
: "${CONSOLE_EVIDENCE_DIR:?CONSOLE_EVIDENCE_DIR must be set}"
mkdir -p "$CONSOLE_EVIDENCE_DIR/status"
"$@"
rc=$?
printf '%s\n' "$rc" >"$CONSOLE_EVIDENCE_DIR/status/$name.exit"
exit "$rc"

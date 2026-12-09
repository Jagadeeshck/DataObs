#!/usr/bin/env bash
# Live PostgreSQL provider probe. Writes postgresql-integration.txt only when the probe really succeeded.
# Usage: postgresql_provider_probe.sh <evidence-dir>   (PGPASSWORD must be set)
set -euo pipefail
dir="$1"
for _ in {1..30}; do pg_isready -h localhost -U dataobs -d dataobs && break; sleep 2; done
psql -h localhost -U dataobs -d dataobs -v ON_ERROR_STOP=1 \
  -c 'create table quality_probe(value bigint); insert into quality_probe values (7);' \
  -c 'select count(*), sum(value) from quality_probe;' | tee "$dir/postgresql.log"
grep -q '1 |   7' "$dir/postgresql.log"
echo PASS >"$dir/postgresql-integration.txt"

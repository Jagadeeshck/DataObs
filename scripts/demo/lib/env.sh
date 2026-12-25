#!/usr/bin/env bash
# Shared helpers for scripts/demo/run.sh: per-run credentials, profile sizing, waits.
RUN_DIR="${DEMO_RUN_DIR:-${ROOT}/scripts/demo/run-output}"
ENV_FILE="${RUN_DIR}/demo.env"
COMPOSE_FILE="${ROOT}/docker-compose.demo-pipeline.yml"

gen_env() {
  # New random credentials every run; file is mode 600 and git-ignored (scripts/demo/.gitignore).
  [ -d "${RUN_DIR}" ] || mkdir -p "${RUN_DIR}"
  local sizing="ES_JAVA_OPTS=-Xms512m -Xmx512m
TOPIC_PARTITIONS=3
ORDERS_PER_SECOND=2"
  if [ "$1" = "full" ]; then
    sizing="ES_JAVA_OPTS=-Xms1g -Xmx1g
TOPIC_PARTITIONS=6
ORDERS_PER_SECOND=20"
  fi
  # Ingest profile (default normal, rates unchanged). reduced lowers the order rate and the OpenLineage event rate
  # (ingest batch every 30s instead of 5s, enrich run every 300s instead of 60s) so the API stays responsive.
  # It exists because of finding F-API-INGEST and never replaces it: results.json and the report flag it.
  local ingest="${DEMO_INGEST_PROFILE:-normal}"
  if [ "${ingest}" = "reduced" ]; then
    sizing="${sizing/ORDERS_PER_SECOND=*/ORDERS_PER_SECOND=0.5}
INGEST_INTERVAL_S=30
ENRICH_RUN_SECONDS=300"
  fi
  sizing="${sizing}
DEMO_INGEST_PROFILE=${ingest}"
  local content
  content="ELASTIC_PASSWORD=$(openssl rand -hex 24)
PG_PASSWORD=$(openssl rand -hex 24)
DATAOBS_API_TOKEN=$(openssl rand -hex 24)
${sizing}"
  umask 077
  printf '%s\n' "${content}" >"${ENV_FILE}"
}

load_env() {
  # Export the generated variables without `source`, because values may contain spaces (ES_JAVA_OPTS).
  local line
  while IFS= read -r line; do
    [ -n "${line}" ] && export "${line%%=*}=${line#*=}"
  done <"${ENV_FILE}"
  export DATAOBS_API_URL="http://127.0.0.1:8080" ELASTICSEARCH_URL="http://127.0.0.1:9200" DECOY_API_URL="http://127.0.0.1:8081"
  export STAGING_API_URL="http://127.0.0.1:8082"
}

compose() {
  docker compose -p dataobs-demo -f "${COMPOSE_FILE}" --env-file "${ENV_FILE}" "$@"
}

wait_url() { # url deadline_seconds [curl args...]
  local url="$1" deadline="$2"; shift 2
  local end=$((SECONDS + deadline))
  until curl -fsS "$@" "${url}" >/dev/null 2>&1; do
    [ "${SECONDS}" -ge "${end}" ] && { echo "timed out waiting for ${url}" >&2; return 1; }
    sleep 3
  done
}

preflight() { # profile allow_heavy
  command -v docker >/dev/null || { echo "docker is required" >&2; return 1; }
  local running
  running="$(docker ps --format '{{.Names}}' | grep -E '^dataobs-' | grep -v '^dataobs-demo-' || true)"
  [ -z "${running}" ] || { echo "another dataobs-* compose project is running; stop it first:" >&2; echo "${running}" >&2; return 1; }
  local mem_gb
  mem_gb=$(( $(docker info --format '{{.MemTotal}}') / 1024 / 1024 / 1024 ))
  if [ "${mem_gb}" -lt 6 ]; then
    echo "Docker has ${mem_gb} GB; the demo needs at least 6 GB" >&2
    return 1
  fi
  if [ "$1" = "full" ] && [ "$2" != "yes" ] && [ -z "${GITHUB_ACTIONS:-}" ]; then
    echo "--profile full is heavy; pass --i-know-this-is-heavy to run it locally" >&2
    return 1
  fi
}

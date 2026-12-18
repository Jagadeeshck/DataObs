#!/usr/bin/env bash
# DataObs end-to-end demo harness.
#   scripts/demo/run.sh <config|up|seed|verify|down|status|logs|all> [--profile reduced|full] [--ingest-profile normal|reduced]
#     [--i-know-this-is-heavy] [--dry-run]   (--ingest-profile defaults to $DEMO_INGEST_PROFILE, else normal)
# `all` always ends with `down -v` (trap). `config` and `--dry-run` start no containers.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "${ROOT}"
# shellcheck source=lib/env.sh
. "${ROOT}/scripts/demo/lib/env.sh"

CMD="${1:-}"; [ $# -gt 0 ] && shift
PROFILE=reduced; HEAVY=no; DRY=no; INGEST_PROFILE="${DEMO_INGEST_PROFILE:-normal}"
while [ $# -gt 0 ]; do
  case "$1" in
    --profile) PROFILE="$2"; shift 2 ;;
    --ingest-profile) INGEST_PROFILE="$2"; shift 2 ;;
    --i-know-this-is-heavy) HEAVY=yes; shift ;;
    --dry-run) DRY=yes; shift ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done
case "${PROFILE}" in reduced|full) ;; *) echo "profile must be reduced or full" >&2; exit 2 ;; esac
case "${INGEST_PROFILE}" in normal|reduced) ;; *) echo "ingest profile must be normal or reduced" >&2; exit 2 ;; esac
export DEMO_INGEST_PROFILE="${INGEST_PROFILE}"
COMPOSE_PROFILE=core; [ "${PROFILE}" = full ] && COMPOSE_PROFILE=full
PY="${PYTHON:-python3}"

cmd_config() { gen_env "${PROFILE}"; compose --profile "${COMPOSE_PROFILE}" config -q && echo "compose model valid (${PROFILE})"; }

cmd_up() {
  preflight "${PROFILE}" "${HEAVY}"
  gen_env "${PROFILE}"
  compose --profile "${COMPOSE_PROFILE}" build
  compose --profile "${COMPOSE_PROFILE}" up -d
  load_env
  wait_url "${DATAOBS_API_URL}/health" 300
  wait_url "${ELASTICSEARCH_URL}/_cluster/health" 300 -u "elastic:${ELASTIC_PASSWORD}"
}

cmd_verify() {
  load_env
  mkdir -p "${RUN_DIR}/screenshots" "${RUN_DIR}/logs" 2>/dev/null || true
  export DEMO_SCREENSHOT_DIR="${RUN_DIR}/screenshots" DEMO_BASE_URL="http://127.0.0.1:3000"
  if [ "${DRY}" = no ]; then
    sleep "${WARMUP_SECONDS:-120}" # let the pipeline run so baseline signals exist before any fault
    (cd ui/dataobs-console && pnpm exec playwright test -c playwright.demo.config.ts) || echo "playwright failed; see screenshots dir" >&2
  fi
  "${PY}" -m scripts.demo.orchestrate --profile "${PROFILE}" --out "${RUN_DIR}/results.json" --console-dir "${RUN_DIR}/screenshots" --env-file "${ENV_FILE}" \
    $([ "${DRY}" = yes ] && echo --dry-run)
}

cmd_down() { [ -f "${ENV_FILE}" ] || gen_env "${PROFILE}"; compose --profile full --profile faults --profile jobs down -v --remove-orphans; }

case "${CMD}" in
  config) cmd_config ;;
  up) cmd_up ;;
  seed) load_env; compose run --rm seed ;;
  verify) cmd_verify ;;
  down) cmd_down ;;
  status) load_env; compose ps ;;
  logs) load_env; compose --profile full --profile faults --profile jobs logs --tail=200 "$@" ;;
  all)
    if [ "${DRY}" = yes ]; then cmd_config && gen_env "${PROFILE}" && cmd_verify; exit $?; fi
    trap 'cmd_down || true' EXIT INT TERM
    cmd_up
    cmd_verify
    ;;
  *) sed -n 2,4p "${BASH_SOURCE[0]}"; exit 2 ;;
esac

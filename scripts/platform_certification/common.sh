#!/usr/bin/env bash
# Shared helpers for platform certification scripts. Source, do not execute.
PLATFORM_WORK_DIR="${PLATFORM_WORK_DIR:-${RUNNER_TEMP:-/tmp}/dataobs-platform}"
KIND_CLUSTER="${KIND_CLUSTER:-dataobs-platform}"
KIND_NETWORK="${KIND_NETWORK:-${KIND_EXPERIMENTAL_DOCKER_NETWORK:-kind}}"
PLATFORM_NAMESPACE="${PLATFORM_NAMESPACE:-dataobs}"
PLATFORM_RELEASE="${PLATFORM_RELEASE:-dataobs}"
mkdir -p "$PLATFORM_WORK_DIR"
chmod 700 "$PLATFORM_WORK_DIR"
# Mask a generated secret in GitHub Actions logs; harmless elsewhere.
mask() { printf '::add-mask::%s\n' "$1"; }
random_secret() { openssl rand -base64 33 | tr -d '/+=\n' | cut -c1-32; }
# curl from inside the kind docker network using the run CA (works on Linux runners and Docker Desktop alike).
tls_curl() {
  docker run --rm --network "$KIND_NETWORK" --entrypoint curl -v "$PLATFORM_WORK_DIR/tls/ca.crt:/tls/ca.crt:ro" \
    "${ES_IMAGE:-docker.elastic.co/elasticsearch/elasticsearch:9.5.7@sha256:8aa3b18f6a26880f4c2fa1ffb37a48213e201b0b6a1a47412c66b1f5d533de91}" --cacert /tls/ca.crt "$@"
}
# Static address inside the kind docker network (offset from the network base), so certificates can carry an IP SAN.
kind_address() {
  python3 - "$(docker network inspect "$KIND_NETWORK" -f '{{range .IPAM.Config}}{{println .Subnet}}{{end}}')" "$1" <<'PY'
import ipaddress, sys
nets = [ipaddress.ip_network(line) for line in sys.argv[1].split() if ":" not in line]
print(nets[0].network_address + int(sys.argv[2]))
PY
}

# --- phase recording -------------------------------------------------------
PHASE_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
PHASE_OUT="${PHASE_OUT:-$PLATFORM_WORK_DIR/phases}"
KCTL=(kubectl --context "kind-${KIND_CLUSTER}")
phase_begin() { # phase
  PHASE_NAME="$1"; PHASE_STARTED="$(date -u +%Y-%m-%dT%H:%M:%SZ)"; PHASE_CHECKS="$PLATFORM_WORK_DIR/checks-$1.tsv"
  PHASE_DIAG="$PLATFORM_WORK_DIR/diagnostics"; mkdir -p "$PHASE_OUT" "$PHASE_DIAG"; : >"$PHASE_CHECKS"
  PHASE_DETAILS="$PLATFORM_WORK_DIR/details-$1.json"; echo '{}' >"$PHASE_DETAILS"
}
# run_check <name> <command...>: records pass/fail. A failing check never aborts recording of later checks.
run_check() {
  local name="$1"; shift; local out
  if out="$("$@" 2>&1)"; then printf 'pass\t%s\t\n' "$name" >>"$PHASE_CHECKS"
  else printf 'fail\t%s\t%s\n' "$name" "$(printf '%s' "$out" | tail -n 3 | tr '\n\t' '  ')" >>"$PHASE_CHECKS"; return 1; fi
}
phase_diagnostics() {
  { echo "=== pods ==="; "${KCTL[@]}" -n "$PLATFORM_NAMESPACE" get pods,jobs,deploy -o wide
    echo "=== events ==="; "${KCTL[@]}" -n "$PLATFORM_NAMESPACE" get events --sort-by=.lastTimestamp
    for pod in $("${KCTL[@]}" -n "$PLATFORM_NAMESPACE" get pods -o name); do echo "=== logs $pod ==="; "${KCTL[@]}" -n "$PLATFORM_NAMESPACE" logs "$pod" --all-containers --tail=200; done
  } >"$PHASE_DIAG/${PHASE_NAME}.txt" 2>&1 || true
}
# phase_end: writes phase-<name>.json (fails closed on any fail/skip/zero checks) and exits non-zero unless it passed.
phase_end() {
  local rc=0
  phase_diagnostics
  python3 "$PHASE_ROOT/scripts/platform_certification/phases.py" write --phase "$PHASE_NAME" --checks "$PHASE_CHECKS" \
    --started-at "$PHASE_STARTED" --details "$PHASE_DETAILS" --target-sha "${TARGET_SHA:?TARGET_SHA required}" \
    --run-id "${GITHUB_RUN_ID:-0}" --run-attempt "${GITHUB_RUN_ATTEMPT:-0}" --output "$PHASE_OUT/phase-${PHASE_NAME}.json" || rc=$?
  return "$rc"
}
helm_values_args() { printf -- '-f\n%s\n-f\n%s\n' "$PHASE_ROOT/helm/dataobs/values-production.yaml" "$PLATFORM_WORK_DIR/overlay.yaml"; }
pod_gone() { # namespace pod: succeeds once the pod no longer exists (covers the graceful termination window)
  "${KCTL[@]}" -n "$1" get pod "$2" >/dev/null 2>&1 || return 0
  "${KCTL[@]}" -n "$1" wait --for=delete "pod/$2" --timeout=90s
}

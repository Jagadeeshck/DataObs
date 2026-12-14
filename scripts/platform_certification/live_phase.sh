#!/usr/bin/env bash
# Run one live-deployment certification phase: oidc | token-claims | hosted-tls | tenant | network-policy | audit-redaction | audit-coverage | support-bundle | telemetry-leak | iam-governance | route-authz | privileged-access | browser | backup-restore | restore-drill.
# Requires the install phase to have completed (stack up). Each phase writes phase-<name>.json; a failed check never aborts recording.
# Linux runners only: the kind docker network addresses of Elasticsearch and Keycloak must be routable from the host.
set -uo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
: "${SUPPLY_CHAIN:?path to supply-chain.json}"; : "${TARGET_SHA:?}"
phase="${1:?phase name}"
phase_begin "$phase"
cd "$PHASE_ROOT"
ctx="kind-${KIND_CLUSTER}"; ns="$PLATFORM_NAMESPACE"
API_PORT=18088; CONSOLE_PORT=18081
forwards=()
cleanup() { for pid in "${forwards[@]:-}"; do [[ -n "$pid" ]] && kill "$pid" 2>/dev/null || true; done; }
trap cleanup EXIT
forward() { # service local-port remote-port: started in this shell so cleanup can stop it
  "${KCTL[@]}" -n "$ns" port-forward "svc/${PLATFORM_RELEASE}-dataobs-$1" "$2:$3" >/dev/null 2>&1 &
  forwards+=("$!")
}
wait_http() { # url
  for _ in $(seq 1 30); do curl -fsS "$1" >/dev/null 2>&1 && return 0; sleep 1; done
  return 1
}
live_py() { # module args...: failures inside are recorded as checks; a crash is itself a recorded failure
  python3 -m "$@" || printf 'fail\t%s crashed\t\n' "$1" >>"$PHASE_CHECKS"
}
api_image="$(python3 -c 'import json,sys; print([c["image"] for c in json.load(open(sys.argv[1]))["components"] if c["component"]=="api"][0])' "$SUPPLY_CHAIN")"
common_args=(--work-dir "$PLATFORM_WORK_DIR" --checks "$PHASE_CHECKS" --kube-context "$ctx" --namespace "$ns" --release "$PLATFORM_RELEASE")
case "$phase" in
  oidc|token-claims|tenant|hosted-tls|audit-redaction|audit-coverage|support-bundle|telemetry-leak|iam-governance|route-authz|privileged-access)
    forward api "$API_PORT" 8080
    if run_check "API reachable through port-forward" wait_http "http://127.0.0.1:${API_PORT}/api/v1/auth/config"; then
      live_py scripts.platform_certification.live_checks "$phase" "${common_args[@]}" --api-url "http://127.0.0.1:${API_PORT}" --run-id "${GITHUB_RUN_ID:-0}"
    fi ;;
  network-policy)
    live_py scripts.platform_certification.live_checks network-policy "${common_args[@]}" --image "$api_image" --run-id "${GITHUB_RUN_ID:-0}" ;;
  browser)
    users_env="$PLATFORM_WORK_DIR/keycloak-users.env"
    password="$(grep '^PASSWORD_TENANT_A=' "$users_env" | cut -d= -f2-)"; mask "$password"
    spki="$(openssl x509 -in "$PLATFORM_WORK_DIR/tls/keycloak.crt" -pubkey -noout | openssl pkey -pubin -outform der | openssl dgst -sha256 -binary | base64)"
    forward console "$CONSOLE_PORT" 8080; forward api "$API_PORT" 8080
    if run_check "console reachable through port-forward" wait_http "http://127.0.0.1:${CONSOLE_PORT}/healthz" \
       && run_check "API reachable through port-forward" wait_http "http://127.0.0.1:${API_PORT}/api/v1/auth/config"; then
      (cd ui/dataobs-console && rm -rf test-results playwright-report \
        && PLAYWRIGHT_LIVE=1 PLAYWRIGHT_BASE_URL="http://127.0.0.1:${CONSOLE_PORT}" PLAYWRIGHT_LIVE_USER=tenant-a-admin \
           PLAYWRIGHT_LIVE_PASSWORD="$password" PLAYWRIGHT_KEYCLOAK_SPKI_SHA256="$spki" \
           pnpm exec playwright test -c playwright.certification.config.ts >"$PLATFORM_WORK_DIR/diagnostics/playwright.log" 2>&1) || printf 'fail\tplaywright exited non-zero\t\n' >>"$PHASE_CHECKS"
      if [[ -f ui/dataobs-console/test-results/junit.xml ]]; then
        python3 scripts/platform_certification/junit_checks.py ui/dataobs-console/test-results/junit.xml --checks "$PHASE_CHECKS"
        mkdir -p "$PHASE_OUT/browser"; cp ui/dataobs-console/test-results/junit.xml "$PHASE_OUT/browser/junit.xml"
        cp -R ui/dataobs-console/playwright-report "$PHASE_OUT/browser/" 2>/dev/null || true
      else
        printf 'fail\tplaywright wrote no JUnit report\t\n' >>"$PHASE_CHECKS"
      fi
    fi ;;
  backup-restore)
    live_py scripts.platform_certification.dr backup-restore --es-url "https://$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["address"])' "$PLATFORM_WORK_DIR/elasticsearch.json"):9200" \
      --password-file "$PLATFORM_WORK_DIR/es-password" --ca-file "$PLATFORM_WORK_DIR/tls/ca.crt" --checks "$PHASE_CHECKS" --state "$PLATFORM_WORK_DIR/dr-state.json" --run-id "${GITHUB_RUN_ID:-0}" \
      --work-dir "$PLATFORM_WORK_DIR" --manifest "$PLATFORM_WORK_DIR/backup-manifest.json" --snapshots-dir "$PLATFORM_WORK_DIR/snapshots" ;;
  restore-drill)
    # shellcheck source=restore_drill.sh
    source "$(dirname "${BASH_SOURCE[0]}")/restore_drill.sh" ;;
  *) echo "unknown phase $phase" >&2; exit 2 ;;
esac
python3 - "$PHASE_DETAILS" "$phase" "$TARGET_SHA" <<'PY'
import json, sys
scope = {
    "oidc": "Authorization Code + PKCE against Keycloak, token validation and tamper denials",
    "token-claims": "validly signed Keycloak tokens with one defect each (expired, wrong issuer, wrong audience, ID token, refresh token) refused with specific reason codes; a normal token is accepted before and after",
    "audit-coverage": "durable audit events with tenant, environment, outcome and request id for every audited IAM, tenant and release mutation the API exposes; remediation preview, approval request, self-approval refusal, second-principal approval and refused execution (no executor configured) emit durable remediation_action/approval_event events with tenant and request id; credential and recovery have no API mutation surface",
    "iam-governance": "last platform administrator cannot be deleted, disabled, demoted or rescoped (DELETE and PATCH, fixtures written to Elasticsearch); unknown roles are rejected on create and PATCH",
    "route-authz": "every OpenAPI operation of the running API: no token is refused 401, a token with no role is refused 403 permission_denied, and a token holding the route's permission is never refused as permission_policy_missing or permission_denied (permitted probes send malformed JSON bodies so nothing is created or changed)",
    "support-bundle": "support bundle built by the product collector from the running API's platform sections: allowlist, bounds, checksums, redaction report, leak scan and a planted-value negative control",
    "telemetry-leak": "API spans exported through the chart's OpenTelemetry collector into Elasticsearch, scanned for run tokens, passwords and credential shapes, with a planted-canary negative control",
    "hosted-tls": "Elasticsearch and Keycloak TLS, CA and fingerprint pinning on every workload; ingress TLS is verified from rendered objects (no ingress controller in this topology)",
    "tenant": "adversarial cross-tenant, selector, environment and escalation cases through the API",
    "network-policy": "in-cluster allow and deny probes under Calico with an unselected control pod",
    "audit-redaction": "durable audit emission and secret scan of audit events, pod logs and API responses",
    "privileged-access": "privileged-access lifecycle (SEC-PRIV-001/002) through the API with Keycloak OTP step-up users: request, independent approval, strong-auth activation, elevated use, scope and tenant denials, revoke, expiry, break-glass review/close, fail-closed audit; independence: none",
    "browser": "Playwright Chromium journey behind Keycloak login with axe (serious/critical)",
    "backup-restore": "product backup with manifest and secret scan, wildcard and destructive restore rejection, guarded restore and explicit overwrite on the running Elasticsearch",
    "restore-drill": "bounded: dataobs-* indices restored into a new single-node Elasticsearch and a fresh DataObs install; not a multi-node or data-stream recovery",
}
details = json.load(open(sys.argv[1]))
details.update({"scope": details.get("scope") or scope[sys.argv[2]], "target_sha": sys.argv[3], "infrastructure_class": "ephemeral-ci"})
json.dump(details, open(sys.argv[1], "w"))
PY
phase_end

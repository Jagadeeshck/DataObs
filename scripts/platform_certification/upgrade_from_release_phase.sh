#!/usr/bin/env bash
# Phase "upgrade-from-release": install the RELEASED predecessor (chart and images by their pinned digests), seed data,
# upgrade in place to the candidate (repo chart at TARGET_SHA, staged digests), verify retention, migrations, health,
# cross-tenant denial, then roll back to the predecessor, verify again and re-upgrade so the stack ends on the candidate.
# When the candidate adds migrations (forward-only path) the rollback and re-upgrade stages are recorded as not_applicable.
# HOSTED ONLY: needs read access to the private release packages (REGISTRY_USERNAME/REGISTRY_PASSWORD) and cosign; it is
# run by .github/workflows/team-0-upgrade-certification-v1.yml. Requires bootstrap_kind.sh, start_elasticsearch.sh and
# start_keycloak.sh to have run. Inputs: SUPPLY_CHAIN (candidate supply-chain.json), TARGET_SHA, SOURCE_FILE.
# The check names below are a contract with scripts/release/build_upgrade_certification.py; change both together.
set -uo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
: "${SUPPLY_CHAIN:?path to the candidate supply-chain.json}"; : "${TARGET_SHA:?}"
SOURCE_FILE="${SOURCE_FILE:-$PHASE_ROOT/docs/release/upgrade-sources/v1.0.2.json}"
SIGNING_REPOSITORY="${SIGNING_REPOSITORY:-${GITHUB_REPOSITORY:-Jagadeeshck/DataObs}}"
phase_begin upgrade-from-release
ns="$PLATFORM_NAMESPACE"; ctx="kind-${KIND_CLUSTER}"; rel="$PLATFORM_RELEASE"
API_PORT=18088
checks_py="$PHASE_ROOT/scripts/platform_certification/upgrade_checks.py"
src_py="$PHASE_ROOT/scripts/release/upgrade_source.py"
cd "$PHASE_ROOT"
src_version="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["version"])' "$SOURCE_FILE")"
chart_digest="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["chart"]["digest"])' "$SOURCE_FILE")"
chart_repo="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["chart"]["repository"])' "$SOURCE_FILE")"
source_chain="$PLATFORM_WORK_DIR/source-supply-chain.json"
python3 - "$SOURCE_FILE" "$source_chain" <<'PY' || exit 1
import json, sys
sys.path.insert(0, ".")
from scripts.release import upgrade_source
json.dump(upgrade_source.to_supply_chain(upgrade_source.load(sys.argv[1])), open(sys.argv[2], "w"))
PY
es_ip="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["address"])' "$PLATFORM_WORK_DIR/elasticsearch.json")"
kc_ip="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["address"])' "$PLATFORM_WORK_DIR/keycloak.json")"

revision() { helm --kube-context "$ctx" -n "$ns" list -o json | python3 -c 'import json,sys; print(json.load(sys.stdin)[0]["revision"])'; }
pods_json() { "${KCTL[@]}" -n "$ns" get pods -l "app.kubernetes.io/instance=${rel}" -o json; }
digests_equal() { pods_json | python3 "$checks_py" digests --expected "$1"; } # supply-chain-shaped file
workload_selector='app.kubernetes.io/component in (api,console,quality-worker,pathway-worker,kafka-observer)'
component_pods() { # component...: names of pods of those components
  local c; for c in "$@"; do "${KCTL[@]}" -n "$ns" get pods -l "app.kubernetes.io/component=${c}" -o name; done | sort
}
all_gone() { # pod...: every named pod is gone; an empty set means nothing was observed, never a pass
  local p; [[ $# -gt 0 ]] || return 1
  for p in "$@"; do pod_gone "$ns" "${p#pod/}" || return 1; done
}
deployments_available() { # prefix
  local c
  for c in api console quality-worker pathway-worker kafka-observer; do
    run_check "deployment ${c} available $1" "${KCTL[@]}" -n "$ns" wait --for=condition=available deployment -l "app.kubernetes.io/component=${c}" --timeout=300s
  done
}
# Run an upgrade_checks.py subcommand against the API through a short-lived port-forward (restarted per call because the
# pods are replaced by every helm operation). A crash is itself a recorded failure.
with_api() { # subcommand args...
  "${KCTL[@]}" -n "$ns" port-forward "svc/${rel}-dataobs-api" "${API_PORT}:8080" >/dev/null 2>&1 &
  local pf=$! ready=1
  for _ in $(seq 1 30); do curl -fsS "http://127.0.0.1:${API_PORT}/livez" >/dev/null 2>&1 && { ready=0; break; }; sleep 1; done
  if [[ "$ready" -eq 0 ]]; then
    python3 "$checks_py" "$@" --work-dir "$PLATFORM_WORK_DIR" --checks "$PHASE_CHECKS" --api-url "http://127.0.0.1:${API_PORT}" --run-id "${GITHUB_RUN_ID:-0}" \
      || printf 'fail\tupgrade_checks %s crashed\t\n' "$1" >>"$PHASE_CHECKS"
  else
    printf 'fail\tAPI reachable through port-forward for %s\t\n' "$1" >>"$PHASE_CHECKS"
  fi
  kill "$pf" 2>/dev/null || true; wait "$pf" 2>/dev/null || true
}

# --- registry access, tag resolution and signatures of the released source ---------------------------------------
if [[ -n "${REGISTRY_PASSWORD:-}" ]]; then
  mask "$REGISTRY_PASSWORD"
  printf '%s' "$REGISTRY_PASSWORD" | helm registry login ghcr.io --username "${REGISTRY_USERNAME:?}" --password-stdin >/dev/null 2>&1
  printf '%s' "$REGISTRY_PASSWORD" | docker login ghcr.io --username "${REGISTRY_USERNAME:?}" --password-stdin >/dev/null 2>&1
  "${KCTL[@]}" -n "$ns" create secret docker-registry dataobs-registry --docker-server=ghcr.io \
    --docker-username="$REGISTRY_USERNAME" --docker-password="$REGISTRY_PASSWORD" --dry-run=client -o yaml | "${KCTL[@]}" apply -f - >/dev/null
  # The v1.0.0 chart's migration hook Job sets no imagePullSecrets (fixed in v1.0.1; only a v1.0.0 source needs this), so with private packages it pulls
  # anonymously and fails. Documented operator workaround (docs/release/known-limitations.md): the namespace's default
  # ServiceAccount, which that Job uses, carries the pull secret.
  run_check "predecessor pull-secret workaround applied to the default ServiceAccount" "${KCTL[@]}" -n "$ns" patch serviceaccount default --type merge \
    -p '{"imagePullSecrets":[{"name":"dataobs-registry"}]}'
else
  printf 'fail\tREGISTRY_PASSWORD is required to read the private release packages\t\n' >>"$PHASE_CHECKS"
fi
run_check "source chart tag resolves to the pinned digest" python3 "$src_py" verify-registry --source "$SOURCE_FILE" --repository "$SIGNING_REPOSITORY" --only chart
for component in api console quality-worker pathway-worker kafka-observer; do
  run_check "source image ${component} tag resolves to the pinned digest" python3 "$src_py" verify-registry --source "$SOURCE_FILE" --repository "$SIGNING_REPOSITORY" --only "$component"
done
run_check "source image signatures verify" python3 "$src_py" verify-registry --source "$SOURCE_FILE" --repository "$SIGNING_REPOSITORY" --signatures

# --- install the released predecessor ---------------------------------------------------------------------------
pull_dir="$PLATFORM_WORK_DIR/source-chart"; rm -rf "$pull_dir"; mkdir -p "$pull_dir"
pulled_digest=""
pull_source_chart() {
  local out; out="$(helm pull "oci://${chart_repo}" --version "$src_version" --destination "$pull_dir" --untar 2>&1)" || { printf '%s\n' "$out" >&2; return 1; }
  pulled_digest="$(printf '%s\n' "$out" | sed -n 's/^Digest: //p' | head -n 1)"
  printf '%s\n' "$pulled_digest" >"$PLATFORM_WORK_DIR/source-chart.digest"
}
run_check "source chart pulled from the registry" pull_source_chart
pulled_digest="$(cat "$PLATFORM_WORK_DIR/source-chart.digest" 2>/dev/null || true)"
run_check "source chart package digest equals the pinned digest" test "$pulled_digest" = "$chart_digest"
chart_meta() { python3 - "$pull_dir/dataobs/Chart.yaml" "$SOURCE_FILE" <<'PY'
import json, sys, yaml
c = yaml.safe_load(open(sys.argv[1]))
pin = json.load(open(sys.argv[2]))["chart"]
assert str(c["version"]) == pin["package_version"] and str(c["appVersion"]) == pin["package_app_version"], c
PY
}
run_check "source chart version and appVersion equal the pinned package metadata" chart_meta
run_check "source overlay renders from the pinned release digests" python3 "$PHASE_ROOT/scripts/platform_certification/render.py" overlay \
  --supply-chain "$source_chain" --elasticsearch-ip "$es_ip" --keycloak-ip "$kc_ip" --tag "$src_version" --output "$PLATFORM_WORK_DIR/overlay-source.yaml"
run_check "overlay renders from the candidate staged digests" python3 "$PHASE_ROOT/scripts/platform_certification/render.py" overlay \
  --supply-chain "$SUPPLY_CHAIN" --elasticsearch-ip "$es_ip" --keycloak-ip "$kc_ip" --output "$PLATFORM_WORK_DIR/overlay.yaml"
run_check "source release differs from the candidate in at least one image" python3 "$checks_py" changed --source "$source_chain" --candidate "$SUPPLY_CHAIN"
changed="$(python3 "$checks_py" changed --source "$source_chain" --candidate "$SUPPLY_CHAIN" 2>/dev/null | tr '\n' ' ')"

# The migration hook Job is named <fullname>-migration-<helm revision> (helm/dataobs/templates/migration-job.yaml, fullname
# = <release>-dataobs). A check bound only to the component label is satisfied by an older revision's completed Job, which
# hid a hook that never ran on upgrade (v1.0.3). So: the Job of exactly this revision must exist, run the api image digest of
# the supply chain for that stage, and be complete.
migration_job_name() { printf '%s-dataobs-migration-%s' "$rel" "$1"; }
migration_job_image_is() { # job-name supply-chain-file
  local image; image="$("${KCTL[@]}" -n "$ns" get "job/$1" -o jsonpath='{.spec.template.spec.containers[0].image}')" || return 1
  python3 - "$image" "$2" <<'PY'
import json, sys
image, chain = sys.argv[1], json.load(open(sys.argv[2]))
digest = {c["component"]: c["digest"] for c in chain["components"]}["api"]
sys.exit(0 if digest and image.endswith("@" + digest) else 1)
PY
}
migration_job_succeeded() { # revision supply-chain-file
  local job; job="$(migration_job_name "$1")"
  "${KCTL[@]}" -n "$ns" get "job/${job}" >/dev/null || { echo "migration job ${job} does not exist" >&2; return 1; }
  migration_job_image_is "$job" "$2" || { echo "migration job ${job} does not run the expected api image digest" >&2; return 1; }
  "${KCTL[@]}" -n "$ns" wait --for=condition=complete "job/${job}" --timeout=120s
}
run_check "released chart installs and reaches ready" helm upgrade --install "$rel" "$pull_dir/dataobs" \
  --kube-context "$ctx" -n "$ns" -f "$pull_dir/dataobs/values-production.yaml" -f "$PLATFORM_WORK_DIR/overlay-source.yaml" --wait --timeout 12m
rev_source="$(revision)"
run_check "source migration job complete" migration_job_succeeded "$rev_source" "$source_chain"
deployments_available "on the released version"
run_check "source api readyz via service proxy" "${KCTL[@]}" -n "$ns" get --raw "/api/v1/namespaces/${ns}/services/http:${rel}-dataobs-api:8080/proxy/readyz"
run_check "running image digests equal the pinned source digests" digests_equal "$source_chain"

with_api seed
# shellcheck disable=SC2086
old_pods="$(component_pods $changed)"

# --- in-place upgrade to the candidate --------------------------------------------------------------------------
upgrade_to_candidate() { # revision-label
  helm upgrade "$rel" "$PHASE_ROOT/helm/dataobs" --kube-context "$ctx" -n "$ns" \
    -f "$PHASE_ROOT/helm/dataobs/values-production.yaml" -f "$PLATFORM_WORK_DIR/overlay.yaml" \
    --set-string "telemetry.releaseSha=${TARGET_SHA}" --wait --timeout 12m
}
run_check "helm upgrade from the released version to the candidate rolls out" upgrade_to_candidate
rev_after="$(revision)"
run_check "helm revision advanced by one after the upgrade" test "$rev_after" -eq "$((rev_source + 1))"
run_check "migration job for the new revision succeeded" migration_job_succeeded "$rev_after" "$SUPPLY_CHAIN"
deployments_available "after the upgrade"
# shellcheck disable=SC2086
run_check "pods of changed images replaced" all_gone $old_pods
run_check "running image digests equal the candidate staged digests" digests_equal "$SUPPLY_CHAIN"
run_check "api readyz via service proxy after the upgrade" "${KCTL[@]}" -n "$ns" get --raw "/api/v1/namespaces/${ns}/services/http:${rel}-dataobs-api:8080/proxy/readyz"
with_api verify --label after-upgrade

# --- forward-only path: the candidate registry has migrations the released version never applied. The released version does
# not know those stored ids and reports /readyz not ready, so a rollback cannot pass and is blocked by the migrations.
# The rollback and re-upgrade stages are recorded as explicitly not_applicable (never pass, never silently skipped); the
# upgrade, migration-state, checksum-immutability, terminal and readiness checks above stay strict.
forward_only=0
python3 "$checks_py" forward-only --work-dir "$PLATFORM_WORK_DIR" && forward_only=1
if [[ "$forward_only" -eq 1 ]]; then
  python3 "$checks_py" not-applicable --checks "$PHASE_CHECKS"
  rev_rollback=""; rev_final=""
else
# --- rollback to the released revision (Kubernetes resources only; Elasticsearch migrations are not reversed) ----
run_check "helm rollback to the released revision succeeds" helm rollback "$rel" "$rev_source" --kube-context "$ctx" -n "$ns" --wait --timeout 12m
rev_rollback="$(revision)"
run_check "helm revision advanced by one after rollback" test "$rev_rollback" -eq "$((rev_after + 1))"
deployments_available "after rollback"
run_check "running image digests equal the pinned source digests after rollback" digests_equal "$source_chain"
with_api verify --label after-rollback

# --- re-upgrade so the stack ends on the candidate for the live auth and tenant phases --------------------------
run_check "helm re-upgrade to the candidate rolls out" upgrade_to_candidate
rev_final="$(revision)"
run_check "helm revision advanced by one after the re-upgrade" test "$rev_final" -eq "$((rev_rollback + 1))"
run_check "migration job for the re-upgrade revision succeeded" migration_job_succeeded "$rev_final" "$SUPPLY_CHAIN"
deployments_available "after the re-upgrade"
run_check "running image digests equal the candidate staged digests after the re-upgrade" digests_equal "$SUPPLY_CHAIN"
with_api verify --label after-reupgrade
fi
python3 - "$PHASE_DETAILS" "$SOURCE_FILE" "$SUPPLY_CHAIN" "$source_chain" "$PLATFORM_WORK_DIR" "$TARGET_SHA" "$rev_source" "$rev_after" "$rev_rollback" "$rev_final" "$pulled_digest" <<'PY'
import json, sys
details, source_file, candidate_file, source_chain, work, sha, r0, r1, r2, r3, pulled = sys.argv[1:12]
source = json.load(open(source_file))
seed = json.load(open(f"{work}/upgrade-seed.json")) if __import__("os").path.exists(f"{work}/upgrade-seed.json") else {}
def after(label):
    try:
        return json.load(open(f"{work}/upgrade-verify-{label}.json"))
    except OSError:
        return {}
digests = lambda f: {c["component"]: c["digest"] for c in json.load(open(f))["components"]}
json.dump({
    "source_version": source["version"], "target_version": str(__import__("yaml").safe_load(open("helm/dataobs/Chart.yaml"))["version"]), "target_sha": sha,
    "source_digests": digests(source_chain), "candidate_digests": digests(candidate_file),
    "chart_digest_source": pulled,
    "revision_before": int(r0), "revision_after": int(r1),
    "revision_after_rollback": int(r2) if r2 else None, "revision_after_reupgrade": int(r3) if r3 else None,
    "terminal_migration_before": seed.get("terminal_migration"),
    "migrations_applied_by_upgrade": after("after-upgrade").get("migrations_applied_by_upgrade"),
    "terminal_migration_after": after("after-upgrade").get("terminal_migration_after"),
    "terminal_migration_after_rollback": after("after-rollback").get("terminal_migration_after") if r2 else None,
    "terminal_migration_after_reupgrade": after("after-reupgrade").get("terminal_migration_after") if r3 else None,
    "scope": "in-place helm upgrade of the released version to the candidate on Kind with external Elasticsearch and Keycloak; "
             + ("forward-only path (additive migrations): rollback and re-upgrade recorded as not_applicable, rollback blocked by the migrations" if not r2 else "rollback of Kubernetes resources only (Elasticsearch migrations are not reversed), re-upgrade")
             + "; hosted ephemeral CI, not a production-scale or multi-version claim",
}, open(details, "w"))
PY
phase_end

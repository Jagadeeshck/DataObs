#!/usr/bin/env bash
# Local proof (throwaway registry:2, no heavy stack) that the staged chart carries final X.Y.Z metadata, that a
# run-scoped tag resolves to the pushed digest, and that an earlier run's digest stays pullable after a later run
# moves the shared X.Y.Z tag. Usage: scripts/release/local_chart_registry_proof.sh [candidate-version] [port]
set -Eeuo pipefail
cd "$(dirname "$0")/../.."
candidate="${1:-1.0.2-rc.1}"
port="${2:-5055}"
reg="localhost:${port}/dataobs-staging/charts"
work="$(mktemp -d)"
trap 'docker rm -f dataobs-chart-proof >/dev/null 2>&1 || true; rm -rf "$work"' EXIT
docker run -d --rm -p "127.0.0.1:${port}:5000" --name dataobs-chart-proof registry:2 >/dev/null
for _ in $(seq 1 30); do curl -fs "http://localhost:${port}/v2/" >/dev/null && break; sleep 1; done
version="$(python -m scripts.platform_certification.supply_chain final-version --candidate-version "$candidate")"
push_run() { # $1 = run tag, $2 = extra chart description to make the package differ between runs
  rm -rf "$work/src" && mkdir -p "$work/src" "$work/pkg" && cp -R helm/dataobs "$work/src/dataobs"
  printf '# run %s\n' "$2" >> "$work/src/dataobs/values.yaml"
  helm package "$work/src/dataobs" --version "$version" --app-version "$version" --destination "$work/pkg" >/dev/null
  out="$(helm push "$work/pkg/dataobs-${version}.tgz" "oci://${reg}" --plain-http 2>&1)"
  digest="$(python -c 'import sys; from scripts.platform_certification.supply_chain import parse_digest as p; print(p(sys.stdin.read()))' <<<"$out")"
  docker buildx imagetools create --prefer-index=false --tag "${reg}/dataobs:$1" "${reg}/dataobs@${digest}" >/dev/null
  tag_digest="$(docker buildx imagetools inspect "${reg}/dataobs:$1" --format '{{json .Manifest.Digest}}' | tr -d '"')"
  [ "$tag_digest" = "$digest" ] || { echo "run tag digest differs" >&2; exit 1; }
  echo "$digest"
}
d1="$(push_run run-1-1 first)" || exit 1
d2="$(push_run run-2-1 second)" || exit 1
test "$d1" != "$d2"
x_digest="$(docker buildx imagetools inspect "${reg}/dataobs:${version}" --format '{{json .Manifest.Digest}}' | tr -d '"')"
echo "run-1-1 digest:        $d1"
echo "run-2-1 digest:        $d2"
echo "tag ${version} digest:       $x_digest (moved to the latest run)"
test "$x_digest" = "$d2"
for d in "$d1" "$d2"; do
  rm -rf "$work/pulled" && mkdir -p "$work/pulled"
  helm pull "oci://${reg}/dataobs@${d}" --destination "$work/pulled" --plain-http >/dev/null
  python -m scripts.platform_certification.supply_chain check-chart --package "$work/pulled"/*.tgz --candidate-version "$candidate"
  echo "pulled by digest $d"; tar -xzOf "$work/pulled"/*.tgz dataobs/Chart.yaml | grep -E '^(version|appVersion):'
done
echo "OK: final metadata ${version}; run tags and earlier digest resolve"

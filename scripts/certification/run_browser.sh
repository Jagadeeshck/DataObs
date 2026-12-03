#!/usr/bin/env bash
set -Eeuo pipefail
base_url="${PLAYWRIGHT_BASE_URL:-http://127.0.0.1:18080}"
# Console liveness (nginx) + API reachability through the Console /api proxy.
# The API has no /api/health route; /api/v1/auth/config is an unauthenticated
# endpoint that proves the Console->API proxy path is serving.
curl --connect-timeout 5 --max-time 15 -fsS "$base_url/healthz" >/dev/null
curl --connect-timeout 5 --max-time 15 -fsS "$base_url/api/v1/auth/config" >/dev/null
export PLAYWRIGHT_BASE_URL="$base_url"
# Invoke the Playwright CLI directly. The package script "playwright" is already
# "playwright test", so "pnpm playwright test" ran "playwright test test" and the
# extra "test" became a file filter that matched nothing ("No tests found").
(cd ui/dataobs-console && pnpm exec playwright test --config=playwright.certification.config.ts)

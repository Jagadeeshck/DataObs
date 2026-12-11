# PR 5: live security, tenant, browser and DR certification phases
Team owner: Team 0. Branch `team-0/platform-security-tenant-browser`, stacked on `team-0/platform-kind-es-oidc` (PR 4, head `2a50299`). Merge PR 3 and PR 4 first.

## What changes
Eight new phases run against the live Kind deployment in the `install-and-certify` job. Each writes `phase-<name>.json` through the existing `phases.py` (pass only when at least one check executed and none failed or skipped). Each phase step has `if: always()`, so a failure in one phase never prevents the others from running and being recorded. The final enforcement step now requires all eleven phase files (`install upgrade oidc hosted-tls tenant network-policy audit-redaction browser backup-restore restore-drill k8s`).

| Phase | What it does against the live stack |
| --- | --- |
| `oidc` | Authorization Code + PKCE login through the Keycloak login form for all four realm users. Checks token claims (iss, aud, groups, dataobs_access, exp), wrong or missing `code_verifier`, code replay, PKCE `plain`, unregistered redirect URI, disabled password grant. API denial cases: no token, garbage, flipped signature, modified claims with the original signature, `alg: none`, oversized header. |
| `hosted-tls` | Elasticsearch answers only over TLS verified against the run CA, is untrusted by the system store, refuses anonymous and plain HTTP. Served certificate fingerprint equals the pinned cluster secret. Every api/worker/migration workload (6; monitor-runtime is opt-in and not deployed) carries the CA path and no `ELASTICSEARCH_SSL_ASSERT_FINGERPRINT` (exactly one trust mode), an https URL, and no disabled verification. `/readyz` proves the API reaches Elasticsearch through the pin. Keycloak TLS. Ingress TLS is checked from `helm template` output only (no ingress controller exists in this topology; recorded in the phase scope). |
| `tenant` | Adversarial matrix through the API, adapted from `tests/security/test_oidc_rbac_tenant.py`: every ordered tenant pair on three routes (18 cases) must return 403 `tenant_access_denied` without naming another tenant; malformed selectors (`*`, path traversal, lists, CRLF, 200 chars, SQL-ish); environment header and query selector; viewer write denied; tenant admin cannot grant `platform_admin` or write into another tenant; tenant principals cannot provision tenants. |
| `network-policy` | Short-lived probe pods built from the staged API image (unprivileged, no service account token). Allow: identity provider CIDR, Elasticsearch CIDR, API service. Deny: an address outside the allow list. Control: an unselected pod reaches that same address, so the denial is attributed to the policy under Calico. |
| `audit-redaction` | Performs a role-binding create, an allowed read and a cross-tenant denial with unique request ids, then queries `logs-dataobs.security-event-default` for the event. Scans audit events, all pod logs and API responses for password values, issued tokens, JWT-shaped strings and unredacted bearer credentials. |
| `browser` | Playwright (Chromium, `PLAYWRIGHT_LIVE=1`) against the deployed Console: redirect to Keycloak with S256, login, authenticated `/api/v1/auth/me` 200, no token in URL or `localStorage`, axe serious/critical = 0, and a browser-session cross-tenant request returns 403. JUnit is converted to checks; a skipped testcase is recorded as `skip` and fails the phase. |
| `backup-restore` | Registers an fs snapshot repository, writes 25 marker documents next to the migration ledger, snapshots `dataobs-*` (no failed shards), deletes the marker index, restores it, compares a SHA-256 digest of the documents. |
| `restore-drill` | Starts a new Elasticsearch 9.5.5 (TLS + auth, empty), restores the snapshot into it, verifies marker digest and migration ledger ids, reinstalls DataObs from the staged digests into namespace `dataobs-restore` against it, requires the migration job and `/readyz` migration status ready. Cleans up in an EXIT trap. |

Files (all Team 0 paths except the Console test files):
- `scripts/platform_certification/`: `live_checks.py`, `dr.py`, `junit_checks.py`, `live_phase.sh`, `restore_drill.sh`; `start_elasticsearch.sh` gains `path.repo=/snapshots` and a bind mount.
- `.github/workflows/team-0-first-supported-platform-release-v1.yml`: Node/pnpm/Chromium setup, `CONSOLE_ORIGIN=http://127.0.0.1:18081` for the Keycloak step (loopback redirect for the port-forwarded Console), eight phase steps, extended enforcement list.
- `ui/dataobs-console/playwright.certification.config.ts` and new `e2e-live/live-oidc-journey.live.ts`. The live journey sits outside the default `e2e/` tree and is not named `*.spec.ts`/`*.test.ts`, so Vitest and the default Playwright config never collect it, and with `PLAYWRIGHT_LIVE` unset the certification config does not either, so existing mocked runs are unchanged and no test is skipped. Live mode is Chromium only, `retries: 0`, and trusts only the run Keycloak certificate by SPKI pin (`ignoreHTTPSErrors` is not used).
- `tests/release/test_platform_live_checks.py`.
- `docs/security/security-controls.yaml` is NOT touched. Narrowing SEC-DR-001 to the bounded drill is FEAT-008.

## Honest limits
- Not run locally end to end: these phases need the hosted stack (Linux runner where kind docker network addresses are routable). Harness logic is covered by tests against a fake provider/API and a fake Elasticsearch, including negative cases (leaky API, unsigned tokens accepted, altered restore, partial snapshot, unclean target, missing ledger record, skipped JUnit testcase).
- Playwright was not executed locally (`pnpm install` did not complete in this environment).
- DR scope is bounded: single node, `dataobs-*` concrete indices, fs repository, same Elasticsearch version. Data streams, multi-node and cross-version recovery are not exercised.
- Runner fit: the drill runs a second Elasticsearch (1 GB heap) and a second DataObs install next to the first.
- Nothing here marks any platform supported or any control PASS. `supported-platform.json` is produced in PR 6.

## Chart defect fix: Console CSP blocked the browser from reaching the OIDC issuer (needs Team 0 helm review)
`console-nginx.conf` served `connect-src 'self'`, but `oidc-client-ts` calls the issuer discovery and token endpoints from the browser, so sign-in could not complete under the shipped CSP. Fix (additive, default off, approved by the parent session): new `console.oidcConnect.enabled` (default `false`). When true and `external.oidc.issuer` is set, `connect-src` becomes `'self' <scheme>://<host[:port]>` for the parsed issuer origin only (path dropped). The chart fails the render if the issuer is not `https`, has no host, or the host contains whitespace, `;`, `,`, `'`, `*` or `"`. No wildcard and no other CSP relaxation. Deviation to review: gated on an explicit flag, not on "issuer is set", because the shipped defaults already set `external.oidc.issuer`; gating on it would change every default render. Proof: `helm template` (structural digest values) for `values.yaml`, `values-production.yaml`, `values-development.yaml`, `values-minimal.yaml` is byte-identical before and after (`cmp` clean, including `checksum/config`). The platform overlay enables the flag for the console only. Render tests: default `'self'`, exact origin with the flag, rejection of http, `;` injection and scheme-less issuers, overlay wiring. Shared-path impact: `helm/dataobs/` only.

## Open finding SEC-AUDIT-001 (not fixed here, by decision)
`src/api/app.py` appends security events only to the in-memory `app.state.security_audit_events`; `app.state.audit_repository` (Elasticsearch) is constructed but never called. The `audit-redaction` check "a security-relevant API action emits a durable audit event" stays strict and is expected to FAIL on this SHA until audit persistence lands. A separate workflow is fixing it; `src/api` is not edited in this PR. This phase failing means the hosted run will not be all-green until that fix is merged and this branch is rebased on it.

## Tests and results (local)
See the commit message for the exact commands and counts.

## Hosted verification (needs `release-candidate` approval; not run)
`gh workflow run team-0-first-supported-platform-release-v1.yml --ref team-0/platform-security-tenant-browser -f target_sha=<branch head sha> -f candidate_version=1.0.0-rc.1`

## Review and merge order
Team 0 reviews `.github/workflows/`, `scripts/platform_certification/`. Team 5 should glance at the Console Playwright config/spec. Merge after PR 4; PR 6 depends on this PR.

## Defects 8 and 12 (local trial attempt 2)
`live_checks.py` previously required the fingerprint env next to the CA, which is the combination the Elasticsearch client rejects. It now requires the CA and the absence of the fingerprint env on every workload, and expects 6 workloads (monitor-runtime removed from the checked components). The cluster-secret fingerprint comparison (`served certificate matches the pinned fingerprint secret`) is unchanged. Chart and client changes are in #411 and #412.

## Security fix: restore drill leaked generated secrets into uploaded evidence (defect 13; Team 0 review required)
`restore_drill.sh` `reinstall()` ran inside `run_check`, which captures `2>&1`, and called `mask` for the cursor, signing and encryption secrets (and the registry password). The `::add-mask::<value>` lines were captured and, on a failing check, written into the uploaded `phase-restore-drill.json` detail. Those secrets are now generated and masked at top level before `run_check`, like `ES2_PASSWORD`. Defence in depth (workflow-command stripping and secret redaction in `phases.py`, `validate_phase` rejection) and the static test over every phase script are in #412. Other phase scripts were checked: `start_keycloak.sh`, `install_phase.sh` and `live_phase.sh` mask at top level; `start_elasticsearch.sh` had the same capture bug (fixed in #412).

## Defect 14/15/16 follow-ups
- Defect 14: the oidc phase first checks that an anonymous `GET /api/v1/auth/me` returns 401 and does not name `platform_admin`. It runs before discovery/login, so an identity-provider failure cannot hide it.
- Defect 15: `workload_env` requires api, quality-worker, pathway-worker, kafka-observer and migration by component (not a count) and also checks opt-in scanner-worker/monitor-runtime when enabled.
- Defect 16: `ingress_tls` renders with `--kube-version 1.30.0` (`HELM_KUBE_VERSION`); a source-scan test requires the flag on every helm template/lint call in `scripts/platform_certification/` and `chart_assertions.sh`.

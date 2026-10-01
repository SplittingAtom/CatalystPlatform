# Catalyst Agents — RUN LEDGER

Agent id for Hadron: `claude-fable-agents`. Branch: `feat/catalyst-agents` (from main @ 63ac5b9). Spec: `fc2ee8af-a1ea-4429-96ba-f05f17c51fc7` (Hadron project WS).

## Status
- **Phase:** 4 (Extensions) — Gate 1 PASSED (gate1.md); Gate 2 PASSED (gate2.md); Gate 3 PASSED 2026-10-01 (docs/agents/evidence/gate3.md; Hadron log on 5afdf9e0)
- **Active ticket:** `acdd983d` memory files (claiming 2026-10-01)
- **NEXT ACTION:** acdd983d — memory files (D11). Record: `memory_files` table (518a13c8) + repo `list_memory_files/get_memory_file/upsert_memory_file`; compute routes `GET/PUT /agents/memory?workspace_ref=` (MEMORY.md index ≤200 lines → 422 with a clear error, typed topic files `topics/<slug>.md`), `remember` driver tool (Pi extension `catalyst-memory.ts`: registerTool remember(type,title,body) → appends to the topic file + index line; gated by D9 as a non-read-only tool so ask-on-write prompts; the tool writes via the adapter `POST /memory` → compute persists the record and re-materializes); materializer: `memory` payload → `/home/workspace/.pi/memory/{MEMORY.md,topics/*}` (manifest-driven); Pi context: AGENTS.md template references `.pi/memory/MEMORY.md` (or the adapter appends it to the system prompt per session); UI: /agents/memory editor (index + topics) + rail link. ac-1 remember prompts (ask-on-write) and persists on allow; ac-2 UI edit visible to the agent on the next wake; ac-3 index cap enforced with a clear error.

## Phase 4 tickets
| id | title | status |
|---|---|---|
| 6c6717c5 | skills | in_review |
| 570fa7aa | MCP connections | in_review |
| acdd983d | memory files | ready |
| 8ab9f985 | headless parity | ready |

## Phase 3 tickets
| id | title | status |
|---|---|---|
| aec79f83 | Agents section skeleton | in_review |
| 0c3c9b67 | assistant-ui Thread + approvals | in_review |
| 6a7a0021 | artifact panel | in_review |
| 5afdf9e0 | agent editor + Settings page | in_review |

## Phase 1 tickets
| id | title | status |
|---|---|---|
| e6cf22fd | image + Container | in_review |
| 751b402f | Agent Runtime type | in_review |
| 1b39b744 | Pi RPC driver | in_review |
| cc1ee5af | protocol + BFF proxy | in_review |

## Phase 2 tickets
| id | title | status |
|---|---|---|
| 518a13c8 | schema | in_review |
| 6ab42b01 | session record | in_review |
| 2d1c96e0 | agent definitions | in_review |
| cd20ee52 | settings | in_review |
| 7c0c73f9 | approval pipeline | in_review |
| 45224610 | wake-time materializer | in_review |
| 45224610 | materializer | ready |

## Decisions taken unattended
- 2026-10-01 cd20ee52: Workspace admin = Forgejo org owner (super-admin bypass); the effective default model applies to unpinned sessions and to definitions without a model; the live Pi process follows a model change via set_model per turn (prompt changes only apply at spawn — pins are immutable anyway).
- 2026-10-01 2d1c96e0 review: definition reads gated on membership; missing pinned version fails closed (409).
- 2026-10-01 2d1c96e0: 'contributor+' for publish/workspace agents = Forgejo org membership (Owners team or any org member); claude@ added to foundry-demo team `agents-members` (write) for E2E. Definition body is appended to Pi's system prompt (--append-system-prompt) rather than replacing it, so Pi's tool instructions stay intact; tools allow/deny + approval mode are enforced by the approval extension (7c0c73f9), not the CLI.
- 2026-10-01 518a13c8: tenant column is `workspace_ref` (Foundry org slug, the platform's identifier) not a workspace_id UUID; gallery/catalog/platform rows carry no tenant. Fresh-install init chain has 3 pre-existing failures (06/16/18) → ticket e88f40c9.
- 2026-10-01 6ab42b01: forks happen in the record (copy ancestry) and the pod rebuilds the child's Pi session from the record on first turn — no pod /fork call; approvals/turn events are record-only (not model context).
- 2026-10-01 1b39b744: Pi RPC mode is single-active-session per process (prompt/switch_session), so "one Pi process hosts many sessions" cannot interleave turns concurrently. Driver runs ONE `pi --mode rpc` subprocess PER ACTIVE SESSION inside the one per-user pod (lazily spawned, idle-reaped, bounded by FOUNDRY_PI_MAX_PROCESSES); sessions resume via `--session <id>` from the PV. Satisfies ac-3 (true interleaving, no cross-talk) within the per-(user, workspace) pod topology (D1/D2). Flagged on the ticket.
- 2026-10-01 751b402f: agents idle on RUNS not CPU (long turns are network-bound; CPU-idle would hibernate mid-turn). Development keeps the CPU reaper.
- 2026-10-01 751b402f: persistent agents accept `workspace_ref` instead of a Project (D2 pod per (user, workspace)); Applications/Models unchanged. Deterministic pod name `agent--<ws>--<principal>`; `POST /agents/ensure` is the find-or-create primitive the session routes will use.
- 2026-10-01: `tests/unit/test_auth_cache.py` (8 tests) fails only when run after other files (asyncio event-loop ordering) — pre-existing, passes alone; not touched.
- 2026-10-01 e6cf22fd: Container is a seeded builtin row (API cannot set supported_types); migration needs `SET search_path TO compute, public;`.
- 2026-10-01 e6cf22fd: adapter shipped as single-file COPY lines (Kaniko has no context; seed inliner rewrites them). Keep every COPY single-file.
- 2026-10-01 e6cf22fd: Pi config rendered at boot into ephemeral `/opt/pi/agent` with `$VAR` credential refs; sessions on PV at `/home/workspace/.pi/sessions`; `defaultProjectTrust: always` (RPC can't prompt; skills/memory are trust-gated project resources).
- 2026-10-01 e6cf22fd: Pi pinned 0.99.2; GET /compute/runtimes* through catalyst-api returns 200 with an EMPTY body (proxy quirk) — read the DB or hit compute in-cluster for status.

- 2026-10-01 7c0c73f9: approval TTL is enforced twice on purpose — the pod's dialog timeout (policy `ttl_ms`) and the compute sweep (60 s cadence); whichever settles the row first emits the single `agent.tool.expired`. Precedence across settings levels for approval_mode is stricter-wins (`strictest_mode`), not finest-wins, so a workspace `ask-all` cannot be relaxed by a user.

- 2026-10-01 45224610: the pod's `materialized` flag is boot-scoped; compute pushes on wake OR when `POST /sessions` reports `materialized:false`, scoped to the pod owner. Removal is manifest-driven so hand-made files under `.pi/agents/` survive. System env is injected by the provisioner (reserved registry); the materializer only reports which names are present.

- 2026-10-01 aec79f83: browse paths use the read-only `GET /agents/lookup` (compute + BFF); `/agents/ensure` ({runtime, created}) only from an explicit action. The pod's `catalyst_token` cookie is how Playwright signs in to Foundry (login JWT from catalyst-api, then `/bff/auth/session`). Local Mac disk hit 100% (two local `next build`s + uv/npm caches) and killed a deploy mid-ssh with an EMPTY output file — always re-run the whole deploy script after such a failure; `.next` dirs and `uv cache clean` / `npm cache clean` are the safe reclaims.

- 2026-10-01 6a7a0021: artifacts = Pi tool `create_artifact` (extension `catalyst-artifacts.ts`, plain JSON-schema params — Pi's jiti aliases `typebox` but a dependency-free schema keeps `node --test` runnable locally); the adapter lifts `details.artifact` into an `artifact` protocol event (body travels once); compute validates (kind/title/size recomputed, 2 MB), stores to MinIO bucket `agents-artifacts` (own retention, default 10 y) under `<session>/<message>.<ext>`, records by reference (bounded inline fallback), serves bodies as `text/plain + nosniff` only. Viewer = `<iframe sandbox="allow-scripts allow-forms" srcdoc>` where the srcdoc is ALWAYS our wrapper document with the CSP meta first and content-supplied CSP/refresh/base/doctype stripped (a regex splice into the artifact's own `<head>` was bypassable). Residual risk accepted: CSP cannot block in-frame self-navigation (`location=`), the sandbox blocks popups/top-navigation.

- 2026-10-01 6c6717c5: skills = text-only bundles (SKILL.md + scripts/ + resources/) packed to tar.gz in MinIO `agents-skills`; the PV gets only skills the owner enabled or a visible agent declares; each session's spec names its skills and the adapter spawns Pi with `--no-skills` + `--skill /home/workspace/.pi/skills/<slug>` per bundle (Pi scans a dir for SKILL.md roots; `--skill` is repeatable), so `skills_mode: exclusive` is just a shorter list; a session needing a skill not yet on the PV re-materializes (reason `skills`). Workspace skills carry runnable code: new versions/deprecation only by author, workspace admin or super-admin; catalog slugs cannot be shadowed. `enabled_skills` holds version row ids — the UI treats a family as enabled when any version id is listed (list carries `family_ids`). Catalog seed: `docker/compute-runtimes/catalyst-agent-pi/catalog-skills/lake-recipes` (scripts/lake_hello.sh prints LAKE-SKILL-OK), seeded idempotently at compute startup and completed on a later start if the upload failed.
- 2026-10-01 6c6717c5 (found by the skills E2E, all fixed): (1) `agent_user_settings.enabled_skills`/`enabled_connections` are `uuid[]` — psycopg2 adapts a Python list to `text[]` (INSERT failed) and has no uuid-array typecaster (RETURNING came back as the string `{…}`), so the repository casts `%s::uuid[]` on write and `::text[] AS …` on read; (2) Pi's built-in tools (read/grep/find/ls/bash/write/edit/powershell) carry NO MCP annotations, so ask-on-write prompted for every `read` — `BUILTIN_HINTS` in catalyst-policy.ts rates them (agent image v18); (3) Playwright `isVisible({timeout})` does not wait — use `waitFor`/`expect(...).toBeVisible`; a controlled checkbox needs the optimistic flip or `setChecked` fails.
- 2026-10-01 570fa7aa design (D7): token env name is `CATALYST_MCP_TOKEN_<id8>` (CATALYST_ prefix is already platform-reserved and adapter-allow-listed; spec's `MCP_TOKEN_<id>` semantics kept). Pi reads `mcp.json` from the agent dir (`/opt/pi/agent`, ephemeral — never the PV) with `headers: {Authorization: "Bearer ${CATALYST_MCP_TOKEN_x}"}` resolved from env; a supplied Authorization header disables Pi's own OAuth; `exposure: hidden` + `toolExposure` give readOnlyHint-only default exposure and "disabled until re-consent". Tokens reach the pod via a per-instance Secret (`ws-<slug>-mcp-tokens`, envFrom) written on create and on every resume. Control-plane OAuth is split-phase (start → browser → `/agents/connections/callback` page → BFF with bearer → compute) using the mcp SDK's discovery/registration/PKCE utils (the SDK's OAuthClientProvider needs one in-process flow, so the flow is hand-driven). Migration adds `mcp_connections.exposed_tools TEXT[]`, `consented_snapshot JSONB`, and `mcp_oauth_clients` / `mcp_oauth_states`. Workspace NetworkPolicy is ingress-only, so pods reach any https MCP host. E2E target: a test OAuth+API-key MCP server deployed at `mcp-test.<domain>` (tests/e2e/mcp-test-server), with an admin switch to mutate a tool description (ac-3).
- 2026-10-01 570fa7aa review (security-reviewer, no CRITICAL; all HIGH + most MEDIUM fixed in 1 commit): per-session token env filter (a session's Pi process only gets the `CATALYST_MCP_TOKEN_*` its mcp.json references), wake-time re-probe compares the pin and flips to needs_reconsent (rug-pull), every probe/token request re-runs the SSRF filter, PRM `resource` must match the registered URL (audience) and a PRM-less server must be its own issuer, `iss` required when advertised, only `sha256(state)` stored, scope = the 401 hint only, token Secret deleted on hibernate and best-effort on revoke, transient recheck errors keep status, overlays rewritten in place. Residuals (documented, not blocking): the pod's own shell can read the tokens it was given (pod = trust boundary, D1); DNS rebinding between validation and connect is not pinned (same posture as core/scheduler/executors); refresh races across compute replicas are not serialized; a workspace registration's tools snapshot is shared by members (per-connection consent still governs exposure); a revoked token stays in a RUNNING pod's env until its next wake; upstream RFC 7009 revocation is not called; `mcp_servers: []` is not a pin (truthiness). CIMD document path must be in the auth middleware's PUBLIC_ENDPOINTS.
- 2026-10-01 570fa7aa gotcha: compute's `COMPUTE_ENV_WRAPPING_KEY` was wired (secretKeyRef on `catalyst-compute-secrets`) but the Secret `catalyst-compute-secrets` did not exist on this cluster (the ref is `optional: true`, so compute started anyway) and every sealed credential path answered 503 "secret storage is disabled". Provisioned live: `kubectl create secret generic catalyst-compute-secrets --from-literal=COMPUTE_ENV_WRAPPING_KEY=$(openssl rand -base64 32)` + `rollout restart deployment/compute` (digest-pinned, so a restart is safe). Fresh installs: the Helm chart's `compute.envVars.wrappingKey` must be set (same key protects env-var secrets and MCP credentials); rotating it invalidates every stored MCP credential (reconnect).
- 2026-10-01 cluster gotcha (acdd983d run): the in-cluster registry had LOST blob data for many layers while their links survived (an earlier `registry garbage-collect --delete-untagged` on a 100 % PVC); `docker push` skipped those layers (HEAD said present), nodes with the layers cached kept pulling fine, and a node without them (compute1 after `docker system prune`) failed every pull with `short read: expected N bytes but got 0`. Fix = rebuild + push every image (all layers re-uploaded) and pin the new digests; `tests/e2e`-free check: `/tmp/layers.py <repo> <digest>` on compute1 lists BAD layers. Never GC the registry without re-pushing every live image afterwards.

## Blocked items
(none)

## Evidence log
- 570fa7aa: commits fe8a275…53809a8; api@3d3ba76b / bff@46991e09 / app@43d84a3f / agent image v20; migration catalyst_agents_mcp.sql live; Playwright 3/3 (OAuth + API-key connects with per-pod token isolation, encrypted-only credentials, upstream change → re-consent) — docs/agents/evidence/mcp.md (+ screenshots). Security review: no CRITICAL, HIGH/MEDIUM fixed (2448384); residuals documented. Cluster fixes: catalyst-compute-secrets created (wrapping key), CIMD path public.
- 6c6717c5: commits 355c616…445b251; api@fe313a29 / app@deca7dd1 / agent image v18; Playwright 3/3 (enabled script runs in pod, disabled skill pruned on wake, exclusive agent registers only its own) — docs/agents/evidence/skills.md (+ screenshots). Three defects found by the E2E: uuid[] settings casts, built-in tool hints in the policy, optimistic toggle.
- Gate 3: docs/agents/evidence/gate3.md — items 2 and 6 live in gate3.spec.ts (fork from history, PV delete + rebuild, ask floor in auto, remember, 45 s TTL expiry, events), items 3 and 7 from editor.md / artifacts.md. Fork action added to the thread (0b46965).
- 5afdf9e0: commits 75e9589/a7e2299/810729b (+dcc35c1 spec); Playwright 3/3 with two test members — docs/agents/evidence/editor.md (+ screenshots). Gotchas: catalyst-api login limiter (5/min per IP) breaks back-to-back multi-account runs; settings user level comes wrapped in {level, workspace_ref, settings}.
- 6a7a0021: commits ab8a474/c3a2bba/85ad49b; agent image v14; Playwright 3/3 (sandbox probe, reopen from record/MinIO, highlighted code + copy/download) — docs/agents/evidence/artifacts.md (+ screenshots). Security review drove the CSP-first wrapper, dual validation, bounded inline fallback, own retention.
- 0c3c9b67: commits 70ae45a/b9be18b/390f686; Playwright 6/6 (thread ac-1..3 + skeleton regression) against the shipped build — docs/agents/evidence/thread.md (+ screenshots). Review fixes: typed transport drops, abortable record resume, poll-failure tolerance, open-turn flag, strict approval answers.
- aec79f83: commits 5df4e31/12f41fd/d107162/3176e1d; Playwright ac-1..3 PASS against the shipped build — docs/agents/evidence/skeleton.md (+ screenshots). Found+fixed: search returns message hits (not sessions), rail must dedupe families, lookup vs ensure.
- Gate 2: docs/agents/evidence/gate2.md — item 1 live (10 users g2u01–10, 2 workspaces, 10 pods, 57 s concurrent, cross-tenant 403/404 + SQL 0 rows); items 2/3/6 from record.md, definitions.md, approvals.md. Test users + stopped pods kept for Gate 3.
- 45224610: commits a82f489/857fbbe; agent image v12; live ac-1..3 via BFF — docs/agents/evidence/materializer.md (PVC-delete rebuild, reserved-env 422s, idempotent re-wake).
- 7c0c73f9: commits 24e9f57/ff043cd/ae0c6fd; live ac-1..4 via BFF — docs/agents/evidence/approvals.md. Found+fixed: platform MCP tools lacked annotations (every tool prompted), `agent.tool.*` published under the generic runtime prefix, SSE cut during silent approval waits (15 s keepalives), TTL sweep expired rows without an event.
- cd20ee52: commit 08fe510; live ac-1..3 via BFF — docs/agents/evidence/settings.md (test settings levels reset to null afterwards).
- 2d1c96e0: commits e2b81b4/c827095; live ac-1..3 via BFF — docs/agents/evidence/definitions.md. Test fixtures kept for later gates: Forgejo team foundry-demo/agents-members (claude), GBAC group agents-e2e (workspaces:contributor, claude); claude's pod 3dc2bf53.
- 6ab42b01: commits d0e1ef3/81fa2f6/77bf368; live ac-1..3 via BFF — docs/agents/evidence/record.md. Found+fixed: resume wedged on a deleted PVC (now recreated idempotently).
- 518a13c8: commit 4681ab1; fresh postgres:15-alpine on compute1 + live apply; integration test 4 pass (cross-tenant probe 0); GIN tsv index.
- cc1ee5af: commits 62c6d50/59757d2/ac334f5; api@7ba905df, bff@40183c75, agent v4; Gate 1 PASS through the BFF — docs/agents/evidence/gate1.md. Known phase-1 quirk: a pod-side 409 during a turn surfaces as an `error` event (status 409) inside the 200 SSE stream.
- 1b39b744: commits 3ffe3b1/091fd87/10d6e75/+ids; image v3 (Kaniko, gzip-inlined seed); live ac-1..3 on pod 0f7830f4 against catalyst/code — see Hadron ticket verification; evidence file scratchpad verify-driver.out.
- 751b402f: commits a014680 + 5bed8a9; api@sha256:ff2b0fdc deployed; live pod 0f7830f4 (`agent--foundry-demo--admin-splittingatom-com--41859be7`, ns catalyst-ws-4255d26561) — ensure idempotent, no Ingress, 1-min idle hibernate (PVC kept) → agent.runtime.hibernated, /agents/{id}/chat woke it in 21s → agent.runtime.woke{wake_ms:20849}. Pod kept for driver testing (idle reset to 30).
- e6cf22fd: Kaniko build v1 → `workspace-catalyst-agent-pi@sha256:3e55e49f…` (v1 active); compute1 `docker inspect`/`history` clean; live pod `ws-3ee4a47057` /healthz ok pi 0.99.2, in-cluster svc reachable from api pod, no Ingress, external 404; no plaintext key in /opt/pi/agent. Smoke instance deleted.
- e6cf22fd: commit bfe268e; adapter tests 37 pass / 96% cov (`.venv/bin/python -m pytest docker/compute-runtimes/catalyst-agent-pi/adapter/tests --rootdir=docker/compute-runtimes/catalyst-agent-pi/adapter -c /dev/null -o asyncio_mode=auto`); root `tests/unit/test_catalyst_agent_pi_image.py` 8 pass; migration applied live → row fdd4c924 `{agent}`.

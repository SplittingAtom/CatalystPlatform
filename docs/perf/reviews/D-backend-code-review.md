# Backend Code Review — `services/compute` & `services/workspaces` (Workstream D)

_Cycle 0 baseline. Read-only. Findings severity-ranked with file:line, failure scenario, fix._

Files: `services/compute/{runtimes,metrics_proxy,native,agents,env_routes,main}.py`, `services/workspaces/app/{main,auth,forgejo,sync,cache,config,events,identity_db}.py`, `services/workspaces/app/routes/*.py`, plus `core/compute/{reconciler,repository,forgejo_authz}.py`.

**Positives:** metrics proxy has **no raw PromQL passthrough** — fixed dict vocabulary, `_validate_query_name`, server-side label injection (`metrics_proxy.py:99-107,152-215`). Commit/deploy `shlex.quote` all user input (`runtimes.py:114-119,319-331`). No file >800 lines (largest `runtimes.py` @572).

## Critical

### C1. `?all=true` grants any authenticated user a super-admin view of every Runtime
`services/compute/runtimes.py:56-58` (consumed by `instances.py:84`, `compute_admin.py:111-115`). `_list_runtimes` computes `is_super_admin = all or user.is_super_admin`; per `repository.py:200-202`, `is_super_admin=True` removes the ownership filter and returns **all** workspaces. So `GET /runtimes?all=true` from any authenticated non-admin returns every user's Runtimes (id, slug, name, subdomain, namespace, owner). BFF calls `?all=true` unconditionally. GBAC scoping (`repository.py:207-211`) is bypassed by a query param.
**Fix:** never let a request param promote to super-admin. Add a "shared visibility" repository path unioning owned + group-granted workspaces; reserve the unfiltered branch for `user.is_super_admin` only. _(Also the #2 perf hotspot — unfiltered query grows with total platform Runtimes.)_

## High

### H1. `forgejo_username_for` collides distinct identities → cross-account impersonation
`services/workspaces/app/auth.py:25-37` (dup in `core/compute/forgejo_authz.py:47-58`). Shadow username = `email.split("@")[0]` lowercased, `[^a-z0-9-]`→`-`. `alice.smith@a.com`, `alice-smith@b.com`, `alice_smith@c.com` all map to `alice-smith` — the Sudo identity, `X-WEBAUTH-USER`, env-var principal, PAT owner. **Fix:** persistent collision-checked `catalyst_user_id → forgejo_username` table; never derive Sudo identity from email localpart at request time.

### H2. Forge event SSE broadcasts all tenants' webhook events to every user
`routes/sse.py:9-17` + `events.py:23-52` + `routes/webhooks.py:38`. `receive_forgejo_webhook` publishes the entire payload to one shared Valkey stream; `/events/stream` streams to any authenticated caller with no filtering; `from_start=true` replays 10,000 historical events. **Fix:** filter frames against caller's visible orgs/repos; remove/restrict `from_start`.

### H3. BFF project-scoped Runtime routes perform no project-membership authz
`routes/instances.py:77-132` (list/provision), `:44-58`. `GET/POST/DELETE /projects/{owner}/{repo}/runtimes` only require a valid JWT — never check membership of `owner/repo`. `provision_runtime` provisions "for" an arbitrary project and mints the caller a managed PAT regardless of membership. **Fix:** gate on Sudo-impersonated `GET /repos/{owner}/{repo}` permissions before proxying.

## Medium

### M1. Agent concurrency guard is check-then-act; `MAX_CONCURRENT=1` not enforced
`services/compute/agents.py:141-143` + `repository.py:462-471`. `count_active_agent_runs` then separate `create_agent_run` — no txn/lock/unique constraint. Concurrent invokes read a stale count. **Fix:** conditional insert / advisory lock / `asyncio.Semaphore`. Monthly-token check (`:147-153`) has same TOCTOU.

### M2. Reconciler vs API mutation — TOCTOU auto-hibernate can stop an active Runtime
`core/compute/reconciler.py:212-218`. Reads `status==READY`, then `await _is_idle(...)` (slow metrics call), then `stop_workspace` — a resume/agent-wake in between gets stopped mid-run. Module-global episode state (`:46-50`) is per-process, safe only because `replicas:1`. **Fix:** conditional `stop WHERE status='ready' AND updated_at=:seen`; leader lock before scaling.

### M3. `_runtime_metrics` has no ownership check
`runtimes.py:81-96` (alias `:554-558`, proxied by `instances.py:161-168`, `instances_global.py:110-116`). Returns CPU/memory/limits with no authz. With C1 (enumerate all ids), any user reads any Runtime's usage. **Fix:** route through `_runtime_or_403`.

### M4. Project-tag prefix matching → cross-project deletion/listing
`routes/instances.py:27-28,48-53,77-88` + `settings.py:89-98`. `_project_tag("foo","bar")`→`foo-bar`, membership via `name.startswith(tag)`. `foo-bar` is a prefix of `foo-bar-baz`, so `delete_project`/`delete_workspace` **delete** unrelated project's Runtimes (data loss). **Fix:** exact delimited association or explicit `project_id` on the row.

### M5. Sequential Prometheus fan-out on hot metrics paths
`metrics_proxy.py:242-263` (`cluster_capacity`, 8 awaits), `:266-298` (`workspace_rollup`, ~6), `_prom` `:161-171` opens a **new** `httpx.AsyncClient` per call. Feeds SSE ticks every 7 s per browser + landing page. 4 s per-call timeout → a slow Prom makes capacity take up to ~32 s. **Fix:** `asyncio.gather` independent scalars; share one pooled `httpx.AsyncClient`. _(Confirmed live: `/bff/capacity` measured ~6.95 s.)_

### M6. `/models/*` BFF routes have no auth dependency
`routes/models.py:35-56`. `catalog`/`usage`/`observe_summary`/`observe_logs` omit `Depends(require_user)`, forward whatever `Authorization` is present (incl. none) to the adapter. **Fix:** add `Depends(require_user)` to fail closed.

### M7. PAT sprawl — a new managed PAT minted on every provision
`routes/instances.py:107-112` + `sync.py:105-118`. `mint_managed_pat` every provision, write-scoped, no expiry; cleanup only in nightly reconcile which first `sleep`s 24 h (`main.py:76-85`). **Fix:** reuse unexpired PAT / set expiry / prune-before-mint / reconcile at startup.

## Low
- **L1** malformed runtime id → 500 not 422 (`runtimes.py:86,104,140`; use `runtime_id: UUID`).
- **L2** `raw_max_bytes` defined but never enforced (`config.py:27`, `projects.py:91-95,119-125`).
- **L3** unencoded path interpolation in Forgejo client (`forgejo.py:76,86`); URL-encode segments.
- **L4** `IdentityDB._get_pool` unguarded init race (`identity_db.py:26-30`); add `asyncio.Lock`.
- **L5** webhook accepted unsigned when secret unset (`webhooks.py:26-27`); fail closed.
- **L6** `runs` limit unbounded (`agents.py:212`); clamp.
- **L7** test gaps: no tests for agents choke point, runtime lifecycle/deploy/rollback, reaper race, `?all=true` visibility (C1), project-tag prefix (M4). Add regressions for C1, H3, M1, M4.

## Top backend perf bottleneck candidates to load-test
1. **Metrics proxy Prom fan-out (M5)** — `cluster_capacity` 8 sequential scalars + `workspace_rollup` ~6, fresh unpooled httpx, 7 s SSE ticks/browser. `metrics_proxy.py:242-298`.
2. **`GET /runtimes?all=true` unfiltered (C1)** — returns every workspace row, called on landing + project panel by every user, fetched-then-filtered in Python. `repository.py:182-229`, `instances.py:84-88`.
3. **`tree-meta` N+1 to Forgejo (Sudo)** — up to 100 per-path `list_commits`, semaphore 8, per Project page load; SHA-keyed cache so cold repos pay full cost. `projects.py:27-74`.
4. **Agent invocation path** — DB count + quota SUM + wake-poll loop (`sleep(2)` up to 90 s) + long proxy (up to 1800 s) + boto3 upload; guard doesn't serialize (M1). `agents.py:136-194`.
5. **Reconciler sweep** — per 60 s, per-workspace sequential k8s calls + reaper `_is_idle` metrics call. `reconciler.py:110-257`, `native.py:212-243`.

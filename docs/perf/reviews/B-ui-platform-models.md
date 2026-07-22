# UI / Platform / Models Review (Workstreams B + D-platform)

_Cycle 0 baseline. Read-only review of `apps/workspaces` (UI), `services/models` (gateway adapter), `deploy/catalyst` + `deploy/forgejo` (platform)._

Page keys: **P1**=Landing cluster tiles · **P2**=Workspaces→Projects list · **P3**=Project page provisioning panel · **P4**=Runtime detail / metrics modal (SSE sparklines).

## A) UI — `apps/workspaces`

### Architecture-level
- **Entire app is client-rendered.** `layout.tsx:1` sets `export const dynamic = "force-dynamic"`; every page/component starts `"use client"`. Zero server data fetching — every screen boots to skeletons and fills via `useEffect`. Auth resolved client-side by reading `document.cookie` (`session.ts:12`), so P1 renders, hydrates, then flips to sign-in card (`page.tsx:12-21`) — guaranteed above-the-fold content swap (CLS/LCP hit). Token only in a JS-readable cookie → SSR/RSC data fetch not currently possible without re-plumbing auth.
- **No code-splitting.** No `next/dynamic`/lazy. Every modal (Logs, LakeAccess, EnvInjected, RuntimeMetrics, AppManage, AgentConsole, FileEditor) statically imported into the Project-page bundle (`provisioning-panel.tsx:5-18`) even though most never open.
- **Deps are lean** — only `lucide-react`, `next`, `react` (sparklines hand-rolled SVG, markdown self-rolled). Bundle risk is per-route eager imports, not third-party deps.

### SSE efficiency — P4 (`runtime-metrics-modal.tsx`) — hottest UI spot
- **One fetch stream per metric.** `:69-78` opens `METRICS.length` concurrent `streamMetric()` connections (dev=4, application/agent=7). Each a separate long-lived fetch→/bff→compute→Prometheus.
- **Seed burst:** `:52` fires `Promise.all` of `METRICS.length` `getRuntimeSeries` on every open and window change. App-runtime = 7 series requests + 7 persistent streams at once.
- **Two React state updates per frame per stream** (`:72-74` `setLast` then `setData`) → ~14 renders/tick for a 7-metric modal.
- **Dead code:** `dataRef` (`:39-40`) assigned every render, never read.
- **No reconnect/backoff** in `metrics-stream.ts` — a drop silently freezes the card. Cleanup on unmount correct.
- Server side fine: `metrics.py:41-65` proxies with backpressure, `is_disconnected()`, `X-Accel-Buffering: no`.

### Data-fetching waterfalls / N+1
- **P2 N+1:** `workspaces-list.tsx:164` — every `WorkspaceRow` calls `getProjects(name)` on mount even collapsed.
- **`getAllInstances()` fetched 3×:** P2 (`:39`), P3 open-page (`runtimes/[id]/open/page.tsx:49-50` — fetches all just to `.find(id)`), P4-list (`runtimes/page.tsx:35`). No shared cache.
- **P3 mount fan-out:** `provisioning-panel.tsx:304-311` fires 4 requests, no dedupe.

### Polling fan-out (steady-state cost)
- **Per-instance pollers multiply.** Each ready instance renders `<InstanceSparklines>` (5 s poll, `:243-258`) **and** `<GitBadge>` (own poll). P4-list `<MiniSparks>` every 5 s (`:118-130`) + `<GitBadge>` + list refresh every 8 s (`:39`). 10 ready runtimes ≈ 20+ independent intervals, each `setState(...slice(-24))`. No shared timer, no `visibilitychange` pause (runs in background tabs). P1 `ClusterTiles` polls every 5 s forever (`cluster-tiles.tsx:32`).

### CLS/LCP
- All above-the-fold client-only + skeletoned; theme set pre-paint (`layout.tsx:20-25`, good) but data-driven layout still shifts.

### Security note (UI)
- `markdown.ts` HTML-escapes text but emits `<a href="$2">` from raw link targets; README/file content is user-controlled (Forgejo). `[x](javascript:alert(1))` → clickable `javascript:` link via `dangerouslySetInnerHTML` (`repo-view.tsx:47`, `file-editor.tsx:51`). **Stored-XSS-adjacent; deny non-http(s) schemes.**

### Ranked UI bottleneck list

| # | Bottleneck | Headroom | Pages | Fix |
|---|-----------|----------|-------|-----|
| 1 | P4 metrics modal: 7 seed reqs + 7 concurrent SSE + 2 renders/frame/stream | **Highest** | P4 | Multiplex to **one** SSE stream returning all metrics per frame; batch state into one reducer; add reconnect/backoff; delete `dataRef`. |
| 2 | Per-instance poller multiplication (sparkline+git badge/row, 5 s) | High | P3,P4 | One shared batched poller; pause on `document.hidden`; interval 10–15 s. |
| 3 | Everything CSR + `force-dynamic` + no code-split | High (cold LCP/TTI) | P1–P4 | `next/dynamic` the six modals + FileEditor; move initial fetch to Route Handler/RSC once auth allows; drop blanket `force-dynamic`. |
| 4 | `getAllInstances()` 3× + P2 N+1 `getProjects`/row | Medium | P1/P2,P3,P4 | Client cache (SWR) with dedupe; add `GET /runtimes/{id}`. |
| 5 | Client-only above-the-fold skeleton→data reflow | Medium (CLS) | P1,P4 | Reserve sized boxes for tiles/sparklines. |
| 6 | markdown `javascript:` link | Low perf/Med security | P3 | Whitelist http(s)/relative hrefs. |

## B) Models Gateway — `services/models`

**Critical**
- **Blocking I/O on the model hot path.** `deploy/catalyst/litellm/catalyst_callback.py:29-39` `_post()` uses synchronous `urllib.request.urlopen(req, timeout=3)`, called from `async_log_success_event`/`async_log_failure_event` (`:121,:139`). Runs inside LiteLLM's asyncio loop → **every** completion blocks the event loop up to 3 s. Fix: async client or `run_in_executor`/background queue.

**High**
- **Synchronous DB lookup per model request.** `events.py:58-72` `_attrib()` → `keys_repository.get_by_alias()` runs a Postgres query for every success/failure event, no caching. Cache alias→attribution (immutable per alias).
- **Key-revoke inconsistency (security).** On rotate, if invalidating the old alias fails it is only logged, not raised (`keys.py:132-135`), leaving a second valid key live until 168 h TTL — while `revoke_key` correctly raises (`:156-161`). Make rotate raise/return partial-failure.

**Medium**
- **New `httpx.AsyncClient` per call, no pooling** (`gateway.py:31,50,79,87`); `catalog.list_models` does two sequential round-trips (`catalog.py:54-60`). Reuse one long-lived client; drop redundant `alive()`.
- **Full stream re-scan per admin poll.** `observability.py:129,239` `_read()` pulls up to 5000 (max 50000) and JSON-parses every entry on each `/observe/*` call; frontend polls ~2.5 s. Cache parsed window (short TTL).
- **Non-constant-time token compare** `token != expected` (`keys.py:44`, `callback_api.py:21`). Use `hmac.compare_digest`.

**Low** — quota double-check race (`events.py:183`); redundant index `idx_cvk_alias` (`keys_repository.py:20,35`); models Ingress exposes `/v1` with no ingress-level rate-limit.

## C) Platform — `deploy/catalyst` + `deploy/forgejo`

**High**
- **Traefik `HelmChartConfig` replaces, not merges** (`values.yaml:239-248`) — sets only `allowCrossNamespace` + metrics; comment admits it REPLACES all Traefik values but doesn't reproduce them. Can wipe base config and break all ingress. Reproduce fully or use a targeted patch.
- **Models adapter uses `:latest` + `imagePullPolicy: Always`** (`values.yaml:98-99`, `models-adapter/deployment.yaml:32-33`) — only `Always/latest` in the tree; contradicts digest-pinning convention. Pin to a digest.

**Medium**
- **No securityContext on the two models workloads** (LiteLLM + adapter) — may run as root while prometheus/grafana/ksm set `runAsNonRoot`. Add `runAsNonRoot`+non-root UID+`allowPrivilegeEscalation:false`.
- **LiteLLM migration vs probes/strategy.** Prisma migrations at startup (`deployment.yaml:53-56`), default RollingUpdate + `replicas:1` → old/new pods both touch migrations. Use `strategy: Recreate` (Forgejo does, `helmchart.yaml:30-31`); add a `startupProbe` (liveness `initialDelaySeconds:60` can kill a cold migration).
- **Single replica + no PDBs/anti-affinity anywhere.** Zero PDBs/HPAs/affinity/topologySpread/priorityClassName across `deploy/`. Add PDBs + priorityClassName for prometheus/forgejo/models.
- **Grafana auth-proxy trust.** `grafana.yaml:117-127` enables `GF_AUTH_PROXY` on `X-WEBAUTH-EMAIL` auto-signup→Admin. Traefik strips inbound headers (correct at edge) but Service is ClusterIP with no NetworkPolicy → any in-cluster pod forging `X-WEBAUTH-EMAIL` becomes org Admin. Add a NetworkPolicy.

**Low** — adapter `/healthz` static OK for readiness+liveness (`main.py:63-65`); egress NetworkPolicy `lookup`-time only, kube-system allow unrestricted port; registry-cleanup CronJob pulls `python:3.12-slim` from Docker Hub (rate limits); `podLabelsAllowlist` must stay in sync with `core/compute/names.py runtime_labels()`.

**Verified clean:** `secrets.values.yaml` git-ignored & untracked; no real secrets in `values.yaml`; Forgejo `strip-webauth` on every route; both LiteLLM images tag+digest pinned; Prometheus StatefulSet retains immutable fields for in-place adoption.

# Model Serving — Run Ledger

Single source of truth for the Model Serving build (spec `fb278c86-c283-4f04-b19c-421c82676116`).
Agent: `serving-builder`. Hadron project: WS (`https://hadron.atom.splittingatom.io/api/v1/projects/WS`, X-API-Key auth — key in memory `workspaces-hadron-project`).

## Current state

- **Branch:** `ModelServing` (off `main` @ 15e41c1)
- **Phase:** 1 (Deploy & serve)
- **Tickets DONE:** 1,2,3,4,5,6 (all in_review, live E2E). IN FLIGHT: 7+8 — backend DONE+deployed (pv-files owner-only argv browse via BFF /runtimes/{id}/pv-files; serving from-runtime + from-forge sources; router accepts internal token as platform test credential; BFF /serving-test relay verified keyless). UI (Models tab, wizard, model page) delegated to a subagent in apps/workspaces.
- **Last commit:** 597c089 (pushed). api image digest `sha256:a0308f35…` (serving on :latest restart; api/scheduler-worker/compute pinned to older `sha256:b3d188b5…` — fine, no compute changes since).
- **mlserver image:** Forgejo `catalyst-containers/catalyst-mlserver:latest` = `sha256:ccc68649…` (xgboost 3.2.0 — 3.3.0 needs py3.12; notebook must pin xgboost==3.2.0 for artifact compat). Boot fixes: FQDN artifact URL (SERVING_OWN_URL), metrics/envs dirs under /opt/mlserver + chdir, parallel_workers=0 (uvloop worker crash).
- **E2E proven live:** deploy Healthy 16s · V2 infer correct (0.5019/0.8707) · NetworkPolicy refuses non-router callers · surge promote flip-on-healthy 13s · corrupt-version promote auto-aborts (old keeps serving) · one-click rollback 12s · full history retained · 34 serving.* events on **Valkey DB 1** stream `events:serving` · mid-promote delete leaves zero orphans (runtime stamped on history at provision; namespace tombstones purged via DELETE /volumes/{ns}).
- **E2E model:** `showcase/getting-started/toy-survival` (deployment tombstoned at end of testing — re-deploy from version 2 id `9dfe3131` when the router needs a target).
- **Pull-token contract:** HMAC-SHA256(internal_token, "artifact:{version_id}") hex — services.serving.pull_tokens.
- **Router facts (ticket 4 DONE):** model pod netpol admits pods labeled `app.kubernetes.io/name: catalyst-serving-router` (and prometheus) from the catalyst ns — the Helm router Deployment MUST use that label. runtime_url on the deployment row is the pod service FQDN. serve.foundry cert gap = issue 57922e2a (needs cert-manager Certificate). values.serving.router block exists (enabled: false).

## Planned tickets (filed 2026-08-02, all with spec_id fb278c86…)

| # | Ticket | Hadron ID | Status |
|---|--------|-----------|--------|
| 1 | P1: serving schema + registry API | de830bb9-74ca-4dd8-8214-3074909c93b4 | ✅ in_review (51b3e7a) |
| 2 | P1: upload validation | b047ef1b-c74d-4e3f-a88b-387219e1d44f | ✅ in_review (519557c) |
| 3 | P1: catalyst-mlserver Container + `model` Runtime type | 10e43c8e-4c8b-41ca-a6a0-6a901f038419 | ✅ in_review (767c4c6) |
| 4 | P1: serving router | 33da7ffe-fac6-45bd-9bdd-f382ec6d0eca | ✅ in_review (d6fa845) |
| 5 | P1: keys | 640f814a-780a-4a44-a566-f30bb88d5357 | ✅ in_review (88fb8d4) |
| 6 | P1: deploy orchestration | 3281c63f-3fe3-450b-8055-d9f5a6395465 | ✅ in_review (597c089) |
| 7 | P1: Deploy wizard + Models tab | 2b74f1f7-0c5b-4765-a855-b04932f4db3f | ✅ in_review (fbf002f) |
| 8 | P1: model page | 342bbc50-a199-4827-bee5-2d9bbcb2fb2b | ✅ in_review (fbf002f) |
| 9 | P2: metrics | 561e25dc-70bd-4a13-92ad-ae1815f07d93 | ✅ in_review (277782d) |
| 10 | P2: inference logging | 2e7ce014-d379-47b0-beec-7a4305d6c868 | ✅ in_review (de4d758) |
| 11 | P2: events wiring | 9566720e-1cac-461d-8efd-17a10eb468c3 | ✅ in_review (277782d) |
| 12 | P3: instance-bound serving tokens | 970bc6c6-d6a0-4bb1-94b9-d9c0ba6d7733 | ✅ in_review (c80a425) |
| 13 | P3: hibernate toggle | 37c2de23-1c1f-4f4d-8871-a8df9970235f | 🚫 BLOCKED by design (no generic wake-on-request machinery; notes on ticket) |
| 14 | P3: MCP tool exposure | d03431c4-2c8e-47d8-995d-7024751129c2 | 🚫 BLOCKED (v1.2 workspace MCP module absent; notes on ticket) |

## Gate status

| Gate | Status | Evidence |
|------|--------|----------|
| Gate 1 (tickets 1–8) | ✅ **PASS** 2026-08-02 | unsigned→400+fix · pyfunc→400 listing pkgs · deploy Healthy 16s · keyed 200/no-key 401/wrong-col 400-naming · /v2 passthrough · netpol pod-refused/router-200 · corrupt-promote auto-abort (old kept serving) · public double-gate round-trip · PV picker owner-only(403 non-owner)+from-runtime v10+audit event · test console interactive (Playwright, 0.8707/186ms) · snippets=verified call shapes · suite 2296 green · UI built+deployed |
| Gate 2 (tickets 9–11) | ✅ **PASS** 2026-08-02 | 3 named queries via proxy (member 200 / non-member 403, sparklines in-browser via ONE SSE) · inference_log rows in ~5s w/ payloads/latency/version/key_id/source (test flagged w/ principal) · >32KB truncated at 32768 flag=true · sink scaled to 0 → 5/5 inferences 200 + drop counter +5 · 5th Grafana dashboard provisioned · full event vocabulary on Hub · armed Reaction fired on deploy (agent completed) · BONUS: 200/200 OK hammering during surge promote |
| Gate 3 (tickets 12–14) | ✅ **PASS** 2026-08-02 | resumed runtime holds CATALYST_SERVING_URL(FQDN)/TOKEN · in-cluster keyless call 200 → log source=internal principal=instance:43682c6f32 · reserved write → 422 · rotation proven in DB (old revoked, one active) · tickets 13/14 BLOCKED by design (no generic wake machinery / no v1.2 workspace MCP module — notes on tickets) |
| **Titanic Gate** | ✅ **PASS** 2026-08-02 | see the section below |

## Open issue tickets

| Ticket | Status | Note |
|--------|--------|------|
| 57922e2a serve.foundry cert gap | ✅ done (d6fa845) | cert-manager Certificate serving-router-tls issued + verified |
| 0212e24a perf-offload test broken on main | ✅ done (51b3e7a) | stale fixture from PR #126 |
| a7726afc stale S3 env creds | ✅ done | catalyst-secrets S3 keys rotated to working MinIO credential; `serving` bucket created |

## Key implementation decisions (tickets 2-8 must honor)

- Artifacts: bucket `serving`, key `{ws}/{proj}/{slug}/v{N}/model.tar.gz`. Pods pull via `GET /internal/serving/artifacts/{version_id}` with `X-Internal-Token` (secret `catalyst-serving-secrets`/`SERVING_INTERNAL_TOKEN`) — NO S3 creds in pods.
- Bare boosters are wrapped into a synthetic MLflow tar (MLmodel + booster) at upload; downstream sees one shape.
- Deployment row carries `runtime_url` (in-cluster service URL) so the router never asks compute.
- serving service routes: `/workspaces/{ws}/projects/{proj}/models[...]`; BFF exposes them at `/bff/serving/...` (streaming proxy, internal paths 404).
- Workspace=Forgejo org, project=repo; authz read=repo pull, write=repo push/admin, ws-admin=org Owners (fail-closed, super-admin bypasses).

## Resume protocol

1. Read this file.
2. `curl -s -H "X-API-Key: $HADRON_API_KEY" "$BASE/ignite?agent=serving-builder"` (curl only; python urllib gets "No route to host").
3. Continue the ticket in flight (claim state is in Hadron); verify the current gate row before advancing.

## Environment notes

- Ticket lifecycle: backlog → `POST /tickets/{id}/transition {"status":"ready"}` → claim → complete (needs `summary`; lands in_review).
- Runtime images (catalyst-mlserver) → Forgejo `catalyst-containers`; platform images → in-cluster `localhost:30500`.
- Helm: `helm upgrade --install catalyst deploy/catalyst -n catalyst -f secrets.values.yaml` on compute1.
- PVC mounts over `/home/workspace` — bake under `/opt`.
- `serve.foundry.<domain>` has its OWN cert (serving-router-tls via cert-manager DNS-01) — the wildcard covers single-label hosts only. DNS wildcard *.atom covers multi-label, so no DNS change was needed.

## Session-2 deploy state (2026-08-02)
- api image `sha256:e7ab9645…` pinned on api/scheduler-worker/compute; serving+router on :latest (same content); workspaces-bff APPLIED from k8s manifest (now :latest, env has SERVING_SERVICE_URL/SERVING_ROUTER_URL/SERVING_INTERNAL_TOKEN).
- ⚠️ LESSON: rsync to compute1 MUST use the absolute source path — a cd'd shell once synced services/workspaces over catalyst-src root with --delete (remote tree was rebuilt clean; a broken api:latest was pushed briefly but never rolled out).
- Validation sandbox: k8s Job (catalyst-serving SA), verdicts from pod log; platform image has kubernetes_asyncio ONLY (no sync kubernetes).
- mlserver image now also the validation sandbox (--validate-remote + pyfunc fence). Digest `sha256:e052e2b6…`.

## Phase-1 COMPLETE (2026-08-02)
- workspaces-app digest `sha256:7d579a76…` (digest-pinned! rollout restart is NOT enough for this deployment).
- titanic-lab runtime `8533fe92-559a-4b7c-867d-962376236139` (admin-owned JupyterLab, showcase/getting-started) left RUNNING for the Titanic Gate; toy artifact at models/toy-model.ubj on its PV.
- toy-survival deployment healthy on v2; versions up to v10 (v10 = from-runtime source).
- Next: Phase 2 — ticket 9 (metrics), 10 (inference logging), 11 (events verification).

## Phase-2 COMPLETE (2026-08-02)
- inference_log at **catalyst_serving.logs.inference_log** (lake needs 3-part ids; Titanic step 6 queries THIS name).
- Latest api digest `sha256:dcc9d1a0…` pinned api/scheduler-worker/compute; bff `sha256:c028cf02…`; app `sha256:da3e7956…` (both digest-pinned).
- Deployment now serving v10 (same booster as v2, registered from the runtime PV).
- Next: Phase 3 — ticket 12 (instance serving tokens), 13 (hibernate — check v1.4 wake machinery), 14 (MCP — check v1.2 module exists first).

## Phase-3 state (2026-08-02)
- api digest `sha256:9cabc52f…` (api/scheduler-worker/compute); workspaces-app `sha256:fbddd0d4…`; instance-token migration applied.
- ONLY REMAINING: **Titanic Gate** (final acceptance) + close-out (memories, spec note).
- titanic-lab runtime 8533fe92 running (admin-owned, showcase/getting-started; has serving token env). NOTE: created WITHOUT project clone? verify /home/workspace has the repo before the notebook step.
- Deviation notes for the gate: inference log = catalyst_serving.logs.inference_log; in-cluster base = FQDN.

## 🏁 TITANIC GATE — PASS (2026-08-02)

Every step run through the product on the live deployment.

| # | Step | Result |
|---|------|--------|
| 1 | Analyze & train | JupyterLab Runtime `showcase-getting-started--dev` (8533fe92). `data/titanic.csv` vendored to the Project repo (seaborn-data, commit 43228abc). Notebook `notebooks/titanic-survival.ipynb`: missing-value handling (age→median, embarked→mode), categorical encoding (sex/embarked), stratified split, XGBoost. **accuracy 0.7989 · AUC 0.8116**. Saved MLflow `xgboost` flavor **with `infer_signature`**. Notebook committed via the product (8913e4c). |
| 2 | Deploy from the notebook | Workloads → Models tab → **Deploy Model** → PV source → picked `models/titanic_model.tar.gz` off the running Runtime → validated → api-key mode, key revealed once. **Wizard-open → Healthy: 30 s** (limit 300 s). |
| 3 | Test in the product | Model-page console, signature-generated form (7 typed fields), `proba` on: `[0.9208, 0.0792]` for a 3rd-class male 22 — survival ≈ no. latency 139 ms, request_id + model_version shown. Keyless via the portal proxy. |
| 4 | Integrate | Generated Python sample run from OUTSIDE the cluster with the real key → `[0, 1, 1]` for a 3-record batch (3rd-class male → no; 1st-class female → yes; 2nd-class girl → yes). Wrong column → **400 naming `sexcode`** and listing expected columns. No key → **401**. |
| 5 | Version & roll back | v2 retrained (depth 6 / 500 trees / lr 0.05 → acc 0.7933, AUC 0.8195), registered from the PV, promoted while hammering: **240/240 requests 200 during the flip**. One-click rollback → v1 in ~20 s. History: deploy v1 · promote v2 · rollback v1. |
| 6 | Lakehouse loop | From the notebook Runtime (DuckDB 1.5.5 + instance lake credential) querying `catalyst_serving.logs.inference_log`: **external 85 (v1) + 101 (v2), internal 2 (`instance:43682c6f32`), test 1** — payloads, latency, versions and attribution all correct. |
| 7 | Close-out | 12 buildable planned tickets + **all 5 issue tickets** complete with evidence; 2 phase-3 tickets blocked by design (notes on each). |

### Issues found and fixed during the gate
- `?proba=true` returned class labels for MLflow-xgboost models (MLServer serves the sklearn-wrapper classifier) — fixed, now returns probabilities matching the notebook exactly.
- Inference-log batches lost to Iceberg commit conflicts between the two router replicas — fixed with jittered commit retry; zero drops under sustained load afterwards.

### Demo coordinates
`showcase/getting-started/titanic-survival` · https://serve.foundry.atom.splittingatom.io/showcase/getting-started/titanic-survival · serving v1 (v2 retained) · api-key auth.

## Follow-on: Titanic Flask app deployed as a Workload (2026-08-02)

`apps/titanic-web/` committed to the **showcase/getting-started** repo (Flask +
gunicorn, form → model → survival probability). Deployed as an **Application
Workload** from that repo: runtime `cf72335a-23f7-4f05-a51c-7c3dcbb96e2b`,
subdomain `titanic` → https://titanic.app.foundry.atom.splittingatom.io
(workspace access tier — unauthenticated requests get 401).

It holds **no API key**: it reads `CATALYST_SERVING_URL` / `CATALYST_SERVING_TOKEN`
(the phase-3 instance-bound credentials) and its calls land in the inference log
as `source=internal, principal=instance:b210b1a05d`. Verified in a browser:
7.9% for a 3rd-class 22-year-old man, 99.5% for a 1st-class 30-year-old woman.

**Platform bug found and fixed en route (ticket 58953b66):** repo-root
`foundry.yaml` had NEVER been read on this deployment — `_fetch_foundry_yaml`
fetched over the external git host, whose ingress only routes `/v2`,
`/api/packages` and `*.git`, so every lookup 404'd and silently fell back to
container defaults (the app crashed with `exit 0`, no command). Now fetched via
the in-cluster Forgejo service; re-provision records `config_source=foundry_yaml`.

Known gotcha hit: a terminated Application keeps its subdomain, so re-using
`titanic` needed the tombstone row's subdomain cleared first.

## Follow-on: App Launcher at apps.foundry.<domain> (2026-08-02)

An Okta-style wall of every deployed Application, live at
**https://apps.foundry.atom.splittingatom.io** (same portal deployment, `/`
rewritten to the `/apps` route; also reachable as Apps in the top nav).

- `GET /bff/apps` returns the grid in ONE request, with each app's favicon
  already inlined as a data URI. Icons are fetched **in-cluster** through the
  workspace Service — the public app hosts sit behind forward-auth, so the
  browser could never load them. `/favicon.ico` first, then whatever
  `<link rel=icon>` the page declares; 2s timeout, 96 KB cap, TTL cache.
- Tiles: favicon or a deterministic monogram, app name, workspace/project
  subtitle; hibernated/error apps are dimmed and unclickable with the status
  as a tooltip. Search filters by name, project or subdomain.
- Dedicated cert `apps-foundry-tls` (two-label host, outside the wildcard) —
  ACME issuance takes a couple of minutes, and Traefik serves the default
  wildcard until the secret exists.
- Gave the Titanic Flask app an SVG favicon so a first-party tile shows a real
  icon; icon MISSES now expire after 60s (not the 10-min hit TTL), or a
  just-deployed app stays a monogram for ten minutes after it starts serving.

Verified in-browser: 4 apps listed, 2 real favicons, search filters, and
clicking the Titanic tile opens the running app.

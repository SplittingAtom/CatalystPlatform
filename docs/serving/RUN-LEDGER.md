# Model Serving — Run Ledger

Single source of truth for the Model Serving build (spec `fb278c86-c283-4f04-b19c-421c82676116`).
Agent: `serving-builder`. Hadron project: WS (`http://192.168.1.30:18881/api/v1/projects/WS`, X-API-Key auth — key in memory `workspaces-hadron-project`).

## Current state

- **Branch:** `ModelServing` (off `main` @ 15e41c1)
- **Phase:** 1 (Deploy & serve)
- **Ticket in flight:** ticket 3 (`10e43c8e` catalyst-mlserver + model type) — code committed (9d4a6e3), platform deployed (api digest `sha256:b3d188b5…` on api/scheduler-worker/compute; serving restarted), DB migration applied (enum + catalyst-mlserver Container `a3a198d7-3681-409a-b6b6-6653a563b6f7`). REMAINING: mlserver image build/push to Forgejo (xgboost pin bumped 2.1.4→3.3.0 AFTER first build started — must rsync + REBUILD), then E2E: provision model runtime with real toy artifact.
- **Last commit:** 9d4a6e3
- **E2E test coordinates:** model `showcase/getting-started/toy-survival` (id 478f7974), version 1 id `785978d3-42a8-458b-a760-ad25de014d32` (real xgb 3.3 booster, bare-booster path). Expected preds: 3rd-male ≈0.458, 1st-female ≈0.884. Local toy artifacts in scratchpad.
- **Live state:** `serving` Deployment Running; BFF digest-pinned `sha256:f4c57e3e…` with /serving proxy; `serving` bucket in MinIO; `serving` schema live.
- **Pull-token contract:** HMAC-SHA256(internal_token, "artifact:{version_id}") hex — compute inside serving pod via services.serving.pull_tokens.pull_token_for.

## Planned tickets (filed 2026-08-02, all with spec_id fb278c86…)

| # | Ticket | Hadron ID | Status |
|---|--------|-----------|--------|
| 1 | P1: serving schema + registry API | de830bb9-74ca-4dd8-8214-3074909c93b4 | ✅ in_review (51b3e7a) |
| 2 | P1: upload validation | b047ef1b-c74d-4e3f-a88b-387219e1d44f | backlog |
| 3 | P1: catalyst-mlserver Container + `model` Runtime type | 10e43c8e-4c8b-41ca-a6a0-6a901f038419 | backlog |
| 4 | P1: serving router | 33da7ffe-fac6-45bd-9bdd-f382ec6d0eca | backlog |
| 5 | P1: keys | 640f814a-780a-4a44-a566-f30bb88d5357 | backlog |
| 6 | P1: deploy orchestration | 3281c63f-3fe3-450b-8055-d9f5a6395465 | backlog |
| 7 | P1: Deploy wizard + Models tab | 2b74f1f7-0c5b-4765-a855-b04932f4db3f | backlog |
| 8 | P1: model page | 342bbc50-a199-4827-bee5-2d9bbcb2fb2b | backlog |
| 9 | P2: metrics | 561e25dc-70bd-4a13-92ad-ae1815f07d93 | backlog |
| 10 | P2: inference logging | 2e7ce014-d379-47b0-beec-7a4305d6c868 | backlog |
| 11 | P2: events wiring | 9566720e-1cac-461d-8efd-17a10eb468c3 | backlog |
| 12 | P3: instance-bound serving tokens | 970bc6c6-d6a0-4bb1-94b9-d9c0ba6d7733 | backlog |
| 13 | P3: hibernate toggle | 37c2de23-1c1f-4f4d-8871-a8df9970235f | backlog |
| 14 | P3: MCP tool exposure | d03431c4-2c8e-47d8-995d-7024751129c2 | backlog |

## Gate status

| Gate | Status | Evidence |
|------|--------|----------|
| Gate 1 (tickets 1–8) | ⬜ not started | |
| Gate 2 (tickets 9–11) | ⬜ not started | |
| Gate 3 (tickets 12–14) | ⬜ not started | |
| Titanic Gate | ⬜ not started | |

## Open issue tickets

| Ticket | Status | Note |
|--------|--------|------|
| 57922e2a serve.foundry cert gap | OPEN (backlog) | wildcard cert does NOT cover two-label host; add cert-manager Certificate in ticket 4 |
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
- `serve.foundry.<domain>` rides the existing wildcard cert — Traefik route + DNS only.

---
type: run-ledger
project: Catalyst Foundry
spec: WS e369bd69-4fca-4b05-b312-bd68614b4b5b "Foundry MCP — A Separate MCP Server for Catalyst Foundry" (approved 2026-10-23)
branch: feat/foundry-mcp (from feat/mcp-apps-picker-query @ 4955686)
hadron: project WS, tickets F0 30eec213 · F1 0d019777 · F2 3c06df8f · F3 4c550d42 · F4 df4430da · F5 a69ab40e
agent: claude-foundry-mcp
---

# Foundry MCP — Run Ledger

Re-entry: read this file top to bottom, then `GET $BASE/ignite?agent=claude-foundry-mcp`
(WS project, key in memory `workspaces-hadron-project`). One ticket in flight at a time;
inside a ticket up to 4 agents fan out on disjoint files. Commit per ticket. Gates below
pause the run for the owner.

## Owner decisions (spec §8, 2026-10-23)

1. Dedicated host `mcp.foundry.atom.splittingatom.io` (DNS already resolves via the *.atom wildcard record → 192.168.1.80, verified 2026-10-23 with dig; TLS needs its own Certificate — the existing `app-foundry-wildcard-tls` covers `*.app.foundry` only).
2. `list_workspaces` stays.
3. Phase 2 (mutations) in scope and ships enabled; `MCP_FOUNDRY_ENABLE_MUTATIONS` is the kill switch.
4. Log tail cap 500 lines / 256 KB.
5. **2026-10-23, G1+G2 answers.** (1) membership-enforced compute endpoint: **approved**; (2) 8 Phase-1 tools, amend ac-4: **approved**; (3) apply the public Certificate + IngressRoute: **approved**; (4) runtime-image rebuild: **DO NOT DO** — and **the Foundry MCP server must have nothing related to Foundry Agents**: `list_reactions` removed, `agent` Runtimes hidden from every Runtime tool (not listed; `get_runtime`/logs/metrics report them not found; `type=agent` is not an accepted filter), agent-only fields dropped (`agent_state`, `agent_exit_code`, `agent_output*`, usage `state`/`exit_code`/`tokens`, quota `agent`). Phase 1 is therefore **7 tools**. F3 loses the opencode/Pi image work; F4 `create_runtime` must reject `type=agent`; (5) `pk_live_` + JWT scope: **approved**.

## Gates (pause for the owner)

| Gate | Before | Why |
|---|---|---|
| **G1** | F1 build of `list_workspaces` + shared-visibility `list_runtimes` | The compute service's `GET /runtimes` is ownership-scoped; workspace membership checks live in the BFF, which accepts GoTrue JWTs only (not API keys). Serving these honestly needs a membership-enforced read endpoint **in the compute service** (it already has `ForgejoAuthz`). That is a compute (api image) change + compute-only digest deploy — not in the spec's file list. Recommendation: add `services/compute/foundry_read.py` (`GET /foundry/workspaces`, `GET /foundry/workspaces/{ref}/runtimes`). |
| **G2** | F3 applying the public IngressRoute (~~+ rebuilding/pushing agent runtime images~~ — dropped by the owner 2026-10-23) | Outward-facing. |
| **G3** | F5 deploying with mutations enabled + sending the rollout notice | Public mutation capability; owner approves notice wording. |

## Log

- 2026-10-23 — Spec approved, F0–F5 filed (F0 ready). Branch `feat/foundry-mcp` created on top of the committed picker work (4955686). F0 claimed. Three agents: Go binary (`cmd/foundry-mcp`, config profile, foundrytools skeleton, Dockerfile BINARY arg, wire tests), k8s (`k8s/system/foundry-mcp.yaml`, `k8s/ingress/foundry-mcp.yaml`, `k8s/observability/prometheus-foundry-mcp-job.yaml`, README section), research (`docs/mcp/foundry/upstream-contract.md`).
  - k8s agent decisions: `MCP_ALLOWED_HOSTS` = public host + the four in-cluster service names (handler checks Host only on `/mcp`; probes/metrics exempt; port-forward needs `-H 'Host: …'`).
  - Research done: `docs/mcp/foundry/upstream-contract.md` (1102 lines; §13 redaction cheat-sheet, §14 fixture checklist, §15 open questions). Findings that change the build:
    - `GET /runtimes?all=true` returns every tenant's runtimes for ANY authenticated caller (`runtimes.py:75`) — the MCP never sends `all=true`; this is also a compute authz hole to flag to the owner (G1).
    - "Workloads" are Runtimes (no `/workloads` route anywhere) → recommend collapsing `list_workloads` into `list_runtimes(type=…)` (Phase 1 = 9 tools, not 10; spec ac-4 wording to adjust) — owner call at G1.
    - `GET /runtimes/{id}/metrics` has no authorization and 500s on non-UUID → `get_runtime_metrics` must call `GET /runtimes/{id}` first (R-access) and validate the UUID.
    - `sk_live_` keys have no Forgejo identity (email `<name>@service-account.local`) → `list_workspaces` is empty for them; Phase 1 targets `pk_live_` + JWT.
    - `/logs` returns "No pod running." / "Failed to read logs" as HTTP 200; upstream clamps 1–5000 lines, no byte cap → the MCP enforces 500 lines / 256 KB on request and response.
    - `/capacity` returns 200 with zeros when Prometheus is down; 30 s compute timeout → 504 with extra body keys.
  - Plan: F0 → F1 without `list_workspaces` (parked on G1) → F2 (without `list_workloads`) → pause at G1+G2 with the owner questions, before anything public.
- 2026-10-23 — **F0 DONE** (commit 26b677a; evidence `evidence/f0.md`). foundry-mcp deployed internal-only, digest `d2eec646…`, 2/2 Ready, Prometheus scraping. Both binaries pass conformance (foundry has its own baseline `mcp/conformance/expected-failures-foundry.yaml`; two TEMPORARY no-tools entries to delete in F1). Gotchas: the catalyst baseline YAML repeats its top-level year keys three times — only the LAST `'2026-07-28':` section is effective (yaml last-key-wins); 2026-07-28 stateless calls need `Mcp-Method` + `_meta` protocolVersion/clientCapabilities, so quick probes use the 2025-11-25 flow; prometheus.yml is subPath-mounted → ConfigMap edit + pod delete, ~70 s gap.
- 2026-10-23 — **F1 started** (claimed). Live fixture check (admin@ sees 25 runtimes, claude@ sees 1): every `type: agent` runtime has `project_ref: null` (names `agent--<workspace>--<principal>--<hash>`, generated by `core/compute/agent_pods.py`); dev/app/model runtimes carry `project_ref` (`ml-lab/diabetes-automl`, `showcase/getting-started`, …); two legacy dev runtimes are project-less. The DB has `workspace_ref` but the list serializer (`services/compute/runtimes.py:104-128`) does not emit it. Attribution rule adopted: row `workspace_ref` → `project_ref` org → agent-name pattern (type agent only) → unattributed (excluded). Adding `workspace_ref` to the compute list serializer is a one-line change but needs a compute image deploy → folded into G1. Allowlist excludes ssh_nodeport, namespace, owner_id, app_* fields.
  - Agents: foundation (redact + call helpers + list_runtimes/get_runtime + frozen fixture + harness; removes the two TEMPORARY conformance entries) and the in-cluster probe harness (`scripts/mcp/foundry_probe.py` + `foundry-probe.sh`). Stage 2 (logs, metrics tools) follows.
- 2026-10-23 — **F1 DONE** (commit faa676c; evidence `evidence/f1.md`; image `b9f53cb9…` live, 2/2). 4 tools (list_runtimes, get_runtime, get_runtime_logs, get_runtime_metrics); live suites 14/14 admin + 7/7 member via `scripts/mcp/foundry-probe.sh suite docs/mcp/foundry/suites/f1-*.json`. Review fixes applied (owner_name, ScrubText shapes, Strip normalisation, 4 KB detail cap, Cf chars). Gotchas: fixture regen = `FOUNDRY_WRITE_FIXTURE=1 go test -run TestWriteFrozenFixture`; `tail` over cap is clamped not rejected; the SDK reports a wrong-typed input as an isError result (not -32602); local port-forward via non-interactive ssh does not survive — verify in-cluster with the probe wrapper instead.
- 2026-10-23 — **F2 started**: list_containers, get_capacity, get_quota, list_reactions (two agents). `list_workloads` not built (Runtimes; owner decision at G1).
- 2026-10-23 — **F2 built + deployed** (commit fdb3bb8; image `d4cb38a2…` live 2/2; evidence `evidence/f2.md`). tools/list = **8** read-only tools. Live suites 6/6 admin + 4/4 member. Review of F2 (+ logs/metrics) pending → then Hadron completion and the **G1+G2 pause**.
- 2026-10-23 — **F2 DONE** (724f1eb; image `de076235…` live 2/2; evidence `evidence/f2.md`). Review fixes applied; F1+F2 suites all PASS on the final image (31 live steps). **PAUSED at G1+G2** — owner questions below; nothing public has been applied (no IngressRoute, no runtime-image rebuilds).

- 2026-10-23 — **G1+G2 answered** (decision 5 above). Agent surface removed from the server (commit below): `reactions.go` deleted, `hiddenRuntime` gate in `listRuntimes`/`fetchRuntime`, attribution reduced to `workspace_ref` → `project_ref` org (the lossy agent-name rule is gone with the agents), usage = `runtime_minutes` only, quota without `agent`. Frozen fixture regenerated (**7 tools**), Go tests + conformance (both revisions) PASS. Live suites rewritten: the member's only foundry-demo Runtime is an agent pod, so `list_runtimes foundry-demo` → 0 and get_runtime/logs/metrics of it → 404-shaped; `list_reactions` → -32602 unknown tool. Evidence addendum in `evidence/f2.md`.

- 2026-10-24 — Agentless image **live**: `foundry-mcp@sha256:059dc3d887c9ef3e20d59f344882d2413afa6336fa2f2d30cda7a54fa3d018a4` (2/2). Live suites on it: f1-admin **15/15**, f1-member **8/8**, f2-admin **6/6**, f2-member **4/4** (33 steps; the member's only foundry-demo Runtime is an agent pod → list 0, get/logs/metrics 404-shaped). Gotcha: the api login limiter (429 per IP) trips when four suites log in back to back — space the runs or reuse one token. **F3 started** (claimed; re-scoped per decision 5): `k8s/ingress/foundry-mcp.yaml` **applied** (Certificate `mcp-foundry-tls` Ready, IngressRoute live) — public check as claude@: initialize → serverInfo `foundry`, tools/list → 7 read-only tools; unauth → 401; `/healthz` → 404. Compute authz hole filed as WS **c17e48c1**. Two agents running: compute `services/compute/foundry_read.py` (+ `workspace_ref` in the list serializer, compute-only digest deploy) and Go `list_workspaces` + membership-scoped Runtime routes.

- 2026-10-24 — **F3 DONE** (evidence `docs/mcp/evidence/foundry-mcp-phase1.md`; notice draft `NOTICE-phase1.md`). Compute: `foundry_read.py` routes live compute-only (`api@sha256:011df13a…`, commits f5b65ab + 308d4c1; review fixes: reduced non-owner projection, agent rows dropped at compute, attribution precedence, no event-loop refresh). Go: `list_workspaces` + membership-scoped list/get (a1cf526, 6b73376, 7b39371), fixture **8 tools**, conformance PASS, `foundry-mcp@sha256:12458ada…` live 2/2. Live suites **39/39** (16+6+13+4). Public host: 8 read-only tools as admin@. Findings: claude@ is NOT a Forgejo member of foundry-demo (its agent pod only carries the ref) — member suite rebuilt on demo-ws/featureset-demos/identity-ws; compute answers 404 "Workspace not found" for a non-owner's logs. Tickets filed: WS c17e48c1 (`all=true` hole), WS be5f708e (shadow-username collision, pre-existing). **F4 started** (agent; deployed dark: manifest sets `MCP_FOUNDRY_ENABLE_MUTATIONS=false` until G3; `run_workload` dropped — Workloads are Runtimes, no run endpoint — Phase 2 = 4 tools, 12 total).

## G1 + G2 — questions for the owner (2026-10-23) — ANSWERED, see decision 5

1. **Membership-enforced compute endpoint (G1).** `list_workspaces` cannot be served today (no compute route; the BFF route is JWT-only) and `list_runtimes` can only show the caller's own + group-granted runtimes (compute's `GET /runtimes?all=true` returns every tenant's runtimes to ANY caller — an authz hole in compute worth its own ticket). Recommendation: add `services/compute/foundry_read.py` with `GET /foundry/workspaces` (orgs via a new `ForgejoAuthz.list_user_orgs`) and `GET /foundry/workspaces/{ref}/runtimes` (membership via the existing `_is_workspace_member`, filtered on `project_ref`/`workspace_ref`), plus `workspace_ref` in the list serializer. Cost: one compute-only digest deploy of the shared api image. Approve / defer to a follow-up spec?
2. **Tool count (G1).** Phase 1 is 8 tools, not 10: `list_workspaces` parked (above) and `list_workloads` dropped (Workloads are Runtimes; `list_runtimes(type=…)` covers it). OK to amend spec ac-4?
3. **Public exposure (G2).** Apply `k8s/ingress/foundry-mcp.yaml` (Certificate + IngressRoute on `mcp.foundry.atom.splittingatom.io`)? Rollback = delete the IngressRoute.
4. **Runtime images (G2).** F3 wires `CATALYST_FOUNDRY_MCP_URL` as MCP server `foundry` into the opencode and Pi agent images (rebuild + push, every new agent pod picks it up). Proceed as part of F3?
5. **Credential scope.** `sk_live_` service-account keys have no Forgejo identity (email `<name>@service-account.local`); Phase 1 targets `pk_live_` + JWT. Acceptable?

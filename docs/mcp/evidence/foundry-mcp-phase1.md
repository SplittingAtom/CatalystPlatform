# Foundry MCP Phase 1 (GA) — evidence (F3, WS 4c550d42)

Branch `feat/foundry-mcp`. Per-ticket evidence: `docs/mcp/foundry/evidence/{f0,f1,f2}.md`; ledger `docs/mcp/foundry/RUN-LEDGER.md`.

## Scope as shipped (owner decisions 2026-10-23)
- Dedicated public host `mcp.foundry.atom.splittingatom.io`, `/mcp` only.
- **Foundry Agents out of scope**: no Reactions tool; `agent` Runtimes hidden from every tool; the opencode/Pi agent images were **not** changed (the spec's ac-2/ac-3 agent-wiring criteria were withdrawn by the owner).
- 8 read-only tools: `get_capacity, get_quota, get_runtime, get_runtime_logs, get_runtime_metrics, list_containers, list_runtimes, list_workspaces` (spec ac-4 "10 tools" amended: `list_workloads` dropped — Workloads are Runtimes).
- Credential scope: `pk_live_` + JWT (`sk_live_` has no Forgejo identity).

## ac-1 — public host
- 2026-10-24: `k8s/ingress/foundry-mcp.yaml` applied; Certificate `mcp-foundry-tls` (letsencrypt-prod, DNS-01) Ready in ~3 min.
- `POST /mcp` unauthenticated → **401**; `/healthz` → **404** (not routed, in-cluster only); valid TLS (curl, no `-k`).
- As claude@ (JWT): `initialize` → `serverInfo.name = foundry`; `tools/list` → read-only tools (7 before the F3 image, 8 after — see below).
- Neighbouring hosts unaffected (200): `foundry.atom`, `apps.foundry.atom`, `catalyst.atom`, `catalyst-api.atom/health`.

## Compute membership routes (G1, approved)
- Commits `f5b65ab` (routes) + `308d4c1` (review fixes). New `services/compute/foundry_read.py` (router `/foundry`): `GET /foundry/workspaces` (identity `super_admin` → every org via admin token, paginated; `member` → `GET /user/orgs` with `Sudo`, new `ForgejoAuthz.list_user_orgs`; `none` + reason for service accounts / Forgejo off), `GET /foundry/workspaces/{ref}/runtimes` (403 non-member, 422 bad ref; every owner's Runtimes attributed to the workspace — row `workspace_ref` wins, else `project_ref` org; **agent rows dropped**; non-owner rows get a reduced projection without ssh_nodeport/namespace/owner_id/app_*/agent_* fields), `GET /foundry/workspaces/{ref}/runtimes/{id}` (404 for ids outside the workspace, terminated or agent — no existence oracle). Shared `services/compute/workspace_membership.py` (moved `_is_workspace_member`, existing callers intact) and `services/compute/runtime_rows.py` (one row serializer for `/runtimes` and the new routes; `/runtimes` rows now carry `workspace_ref`). The opportunistic transitional-status refresh is skipped on the new routes (it does blocking reads on the event loop); `/runtimes` unchanged.
- Tests: `tests/unit/test_foundry_read.py` 41 pass; full unit suite 3508 pass (local Python 3.12; image Python 3.11.17 imports clean).
- Deploy: compute-only (ancestor check: live `6157e1a` ⊂ HEAD), `api@sha256:011df13adc2275463771045a9ffd1bd95dc6357b7a9ecdb76b8ad94221882a6e`, 3/3; `api` and `scheduler-worker` untouched (`88d36533…`).
- In-cluster shapes: admin@ → `super_admin`, 7 workspaces, `/runtimes` 25 rows all with `workspace_ref`, foundry-demo lists 0 (its 8 Runtimes are agents), agent id → 404, bad ref → 422. claude@ → `member` of demo-ws, featureset-demos, identity-ws (it is **not** a Forgejo member of foundry-demo although its agent pod carries that `workspace_ref`); foundry-demo → 403; featureset-demos shows a teammate's Runtime in the reduced shape.
- Review (security-reviewer, Opus): no CRITICAL/HIGH; MEDIUM ×2 fixed in `308d4c1` (full model to non-owners; description promise), LOW: attribution precedence fixed, refresh off the loop (skipped), pre-existing shadow-username collision filed as WS **be5f708e**, description wording fixed.

## Go: list_workspaces + membership-scoped Runtime routes
- Commits `a1cf526` (tool + routes) + `6b73376`/`7b39371` (descriptions, suites). `list_runtimes` reads `GET /foundry/workspaces/{ref}/runtimes`; `fetchRuntime` (gate of get_runtime/logs/metrics) reads `GET /foundry/workspaces/{ref}/runtimes/{id}`; health/logs/metrics/usage keep `/runtimes/{id}/…` (owner-only upstream; refusals pass through — compute answers **404 "Workspace not found"** for a non-owner's logs). Agent Runtimes stay hidden (`hiddenRuntime`); rows attributed elsewhere dropped; `all=true` never sent.
- `go test -race ./...` all packages ok (foundrytools coverage 95%); conformance foundry-mcp PASS 2026-07-28 + 2025-11-25; frozen fixture = **8 tools**.
- Deploy: `foundry-mcp@sha256:12458adabc93cb5190238f8e0f1f463657e8a4ea68b9de9608c21875efa27bfc` (GIT_SHA 7b39371), 2/2.
- Live suites on the final images (compute `011df13a…` + foundry-mcp `12458ada…`): **f1-admin 16/16, f2-admin 6/6, f1-member 13/13, f2-member 4/4** (39 steps). Member suite now exercises real memberships: list_workspaces = 3, a teammate's Runtime visible and redacted in featureset-demos, detail readable, metrics readable with `usage_error`, logs refused upstream, ml-lab / foundry-demo / showcase → 403.
- Public host (admin@, JWT): initialize → `foundry` 7b39371; tools/list → the 8 tools above, all `readOnlyHint: true`.

## ac-4 — notice + consent
- Notice draft: `docs/mcp/foundry/NOTICE-phase1.md` (owner approves wording at G3 together with Phase 2).
- Consent: tools/list over the public host shows the 8 read-only tools (recorded above). Spec ac-2/ac-3 (agent-runtime wiring, reserved env) withdrawn by the owner on 2026-10-23.

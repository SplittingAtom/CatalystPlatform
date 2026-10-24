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
_To be filled from the compute agent's report: files, tests, compute digest, in-cluster shapes for admin@ and claude@._

## Go: list_workspaces + membership-scoped Runtime routes
_To be filled: commit, fixture = 8 tools, conformance PASS, foundry-mcp digest, live suites._

## ac-4 — notice + consent
- Notice draft: `docs/mcp/foundry/NOTICE-phase1.md` (owner approves wording at G3 together with Phase 2).
- Consent: tools/list over the public host shows the 8 read-only tools (recorded above).

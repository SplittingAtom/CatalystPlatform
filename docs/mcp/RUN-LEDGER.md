# MCP Go Rebuild — Run Ledger

Spec: `docs/mcp/SPEC.md` (Hadron `0612ef17-bc24-40e4-a40d-c1bba08ca2ce`) · Brief: `docs/mcp/PROMPT.md` · Evidence: `docs/mcp/evidence/`
Agent id: `mcp-go-builder` · Branch: `feat/mcp-go` (from `main@32b6db7`)

## Current state

| Field | Value |
|---|---|
| Current ticket | CAT-218 (in_review) — next CAT-219 |
| Last commit | `098db06` (CAT-218 evidence) |
| Phase / gate | Phase A, Gate A not started |
| PR | not opened (opens at end of Phase A) |

## Ticket progress

| Ticket | Status | Commit | Notes |
|---|---|---|---|
| CAT-218 | in_review | `098db06` | skeleton; evidence `evidence/cat-218.md` |

## Open questions to the owner

| Date | Ticket | Question | Recommendation | Blocks |
|---|---|---|---|---|
| — | — | none open | | |

Answered 2026-10-18 (all as recommended): module path `github.com/SplittingAtom/CatalystPlatform/mcp`; CI = new `mcp` job in `tests.yml` (no path filter); Gate A access = I mint a 30-day `pk_live_` for claude@ and use admin@/claude@ for Foundry e2e, kubectl via `ssh claude@compute1`; PRs = one PR kept updated (CAT-234 removal separate).

## Decisions taken

- 2026-10-18 — Branch `feat/mcp-go` from `origin/main@32b6db7`. The untracked table-profiler skill files in the working tree are not part of this run and are never staged.

- 2026-10-18 — serverInfo name stays `catalyst` and `instructions` are copied verbatim from the Python server (wire identity unchanged); binary is `catalyst-mcp`.
- 2026-10-18 — SDK default response framing (SSE) kept, as FastMCP's default; Kobe's proxy reads both JSON and SSE.
- 2026-10-18 — Toolchain pinned `go1.26.9` (go directive 1.25.0) + builder `golang:1.26.9-alpine`: go1.26.2 stdlib had 19 govulncheck hits.
- 2026-10-18 — `MCP_ALLOWED_HOSTS` check applies to `/mcp` only, so kubelet probes on pod IP still reach `/healthz` `/readyz`. SDK localhost DNS-rebinding protection left on.
- 2026-10-18 — Resources capability declared static now (per CAT-218 text) even though `ui://` resources arrive in CAT-230; `resources/list` returns empty until then.
- 2026-10-18 — 2025-03-26 "refused" = handshake counter-offer of 2025-11-25 (lifecycle spec forbids erroring) + 400 on any request with that `Mcp-Protocol-Version`.

## Follow-ups

- CAT-219: give the upstream `http.Client` a `Transport` with dial/TLS/response-header timeouts; revisit the server-wide `WriteTimeout` (proxy timeout + 15 s) if any response ever streams longer than one tool call (go-reviewer M1/L7).
- GitHub Actions is billing-blocked (see memory `ci-billing-blocked`): CI job steps are also run locally and the output recorded as evidence.

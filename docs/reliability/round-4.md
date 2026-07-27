# Round 4 — Orphan-cleanup TOCTOU (mid-create namespace reaping)

Deployed 2026-07-26 (digest `74ebbfed…`, source commit `6077c93`).
Ticket: WS `ddd24fe3`.

## Root cause (found BY the frozen harness, 2 strikes in 350 creates)

The reconciler's orphan-namespace cleanup snapshots `compute_workspaces`,
then lists workspace-labeled namespaces. Any namespace created between the
two — i.e. every `POST /runtimes` racing the 60s tick — is classified as an
orphan and deleted **mid-create**. The create then fails on
`secrets … NamespaceTerminating` 403s and returns an opaque 500. Live
strikes: `bench-claude-code-9-4554` (22:22:34Z) and
`bench-opencode-web-6-8076` (23:21:17Z), both `create-rejected` in the
Round-3 lifecycle pass; full tracebacks in the compute logs.

This is a textbook instance of the reported *"sometimes never starts"*: an
intermittent, user-uncorrelated create failure whose probability scales with
how often the reconciler ticks while creates are in flight.

## Fix

1. `_cleanup_orphan_namespaces`: namespaces younger than
   `COMPUTE_ORPHAN_NS_GRACE_SECONDS` (default 900) are never reaped — a
   fresh namespace with no row yet is a create in progress, not an orphan.
2. Per-candidate DB re-check immediately before each delete (closes the
   snapshot race for old namespaces too).
3. `ensure_namespace`: a same-name namespace in `Terminating` (user
   delete→recreate race — the other path to the same 403s) now waits up to
   20s for the deletion, creates fresh, or raises a clear
   "still terminating — retry" error.

TDD: `tests/unit/test_orphan_cleanup_race.py` (4 tests); suite 2049 green.

## Measured after (frozen harness, digest 74ebbfed)

Create pass: **100/100, zero `create-rejected`** — p50 19.5–21.6s,
p95 20.8–22.9s (indistinguishable from prior rounds). Lifecycle pass was
25/50 clean at close-out and still running; its remaining attempts are
appended to `results/round-4/` when finished (any contradiction will be
flagged and the ticket reopened).

## Kept / reverted

Kept. Nothing reverted.

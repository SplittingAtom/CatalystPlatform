# Round 2 — Runtime construction fixes (images)

Deployed 2026-07-26: `workspace-claude-code:latest` → `sha256:21274a5a…`,
`workspace-opencode:latest` → `sha256:89fb0ec9…`, pushed to the Forgejo
`catalyst-containers` registry. Tickets: WS `f14c7956` (claude-code PATH),
WS `24b0277f` (ttyd fail-fast), WS `260faff4` (registry drift).

## Root causes fixed

1. **claude-code CLI unreachable in its own terminal.** The ttyd child is a
   login shell; Debian `/etc/profile` reassigns PATH (dropping the image's
   `/opt/claude-code` prefix) and the PVC shadows `~/.profile`, so the old
   `.bashrc` workaround never applied (and appended a line every boot).
   Fix: symlink into `/usr/local/bin` (survives the reset), `/etc/profile.d/`
   entry, `DISABLE_AUTOUPDATER=1`, honor `CATALYST_EDITOR_PORT`, drop the
   append.
2. **ttyd runtimes "ready" with a dead inner CLI.** The TCP probe can't see
   inside a terminal, so the readiness contract for terminal runtimes is now:
   the entrypoint verifies the inner command resolves BEFORE starting ttyd and
   exits non-zero otherwise — converting silent-broken into CrashLoopBackOff,
   which Round 1's error surfacing reports with a named cause.
3. **Registry drift.** `deploy-compute-module.sh` pushed rebuilds to the
   retired `localhost:30500`; now defaults to `catalyst-containers`
   (override: `RUNTIME_REGISTRY`).

## Live verification (results/round-2/verification.md)

- Fresh claude-code runtime: pod pulled the new digest; `bash -lc 'command -v
  claude'` → `/opt/claude-code/claude`, `claude --version` → 2.1.220;
  `.bashrc` clean; ttyd 200 via ingress. **The terminal now opens into a
  working claude.**
- Fresh opencode-tui runtime: new digest; guard present; `opencode` 1.18.5
  resolves; ttyd 200.

## Frozen-harness delta (R1 → R2)

Create pass, Ready/N and ttr p50/p95 (s):

| Runtime | R1 | R2 | R1 p50/p95 | R2 p50/p95 | Verdict |
|---|---|---|---|---|---|
| jupyterlab | 20/20 | 20/20 | 20.2/23.7 | 22.7/23.8 | keep (control, unchanged image) |
| claude-code | 20/20 | 20/20 | 20.3/20.8 | 20.5/21.9 | keep |
| code-server | 20/20 | 20/20 | 20.0/20.7 | 19.9/20.9 | keep (control) |
| opencode-tui | 20/20 | 20/20 | 19.6/20.9 | 19.9/20.9 | keep |
| opencode-web | 20/20 | 20/20 | 19.8/20.4 | 19.7/23.0 | keep |

Lifecycle pass: 50/50, resume p95 4.8–21.0s (all ≤ R1 tails). `max` outliers
(jupyterlab 34.6s, opencode-tui 43.1s create) are first cold pulls of the
rebuilt 2.2/3.1 GB images per node — single occurrences, inside budget.

Hang 0, fail 0 across 150 attempts. Unit suite 2042 green (unchanged).

## Kept / reverted

All kept. Nothing reverted.

## Round decision

The frozen-harness exit bar (≥95 % success, 0 hangs, p95 ≤ 120 s) is met for
every target runtime on BOTH passes in two consecutive rounds, and every
named fault path now terminates in an actionable `error`. Remaining items
from the stall-point list (UI grid's 60 s perceived lag because the list
endpoint doesn't reconcile; no `ready` event for SSE; reconciler serial sweep
at scale) are latency/UX improvements that cannot move the exit-bar metrics —
documented as follow-ups in the final report, not forced into another round.

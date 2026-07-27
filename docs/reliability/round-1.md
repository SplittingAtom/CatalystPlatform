# Round 1 — Deadline + error surfacing + Recreate strategy

Deployed 2026-07-25 (digest `c702b54d…`, source commit `2ef0d03`).
Tickets: WS `1f047daf` (RollingUpdate/RWO), WS `c580a1ab` (deadline/surfacing).

## Root causes fixed

1. **No provisioning deadline** — runtimes wedged in `provisioning` forever.
   Fix: `COMPUTE_PROVISIONING_DEADLINE_SECONDS` (600, 0=off), exempt while
   `installing_packages`; past deadline → `error` with best-known cause.
2. **Pod errors never surfaced** — ImagePullBackOff / CreateContainerConfigError /
   Unschedulable / FailedMount|FailedAttachVolume|FailedScheduling now map to
   actionable `status_message`s (events consulted only while pod absent/Pending
   and only if <10 min old).
3. **First-boot crash-loop invisible** — crash gate extended to
   `pending`/`provisioning`.
4. **Transient Deployment-read miss flipped `provisioning`→`stopped`** (permanent
   wedge) — early states now get the deadline instead.
5. **RollingUpdate over RWO PVC** — new workload Deployments use `Recreate`
   (old ones converge on next stop/start since resume rebuilds the Deployment).
6. Review follow-ups: resume stamps `last_started_at` at `STARTING` (prevents a
   stale deadline baseline flipping healthy resumes to `error` — closed a
   48h-delayed volume-purge path); READY clears stale `status_message`.

## Fault-path verification (the actual symptom fixes)

| Scenario | Round 0 (deployed old code) | Round 1 (same scenario) |
|---|---|---|
| Unpullable image (`fault-brokenimg-0`, same runtime before/after) | `provisioning` 19+ min, "Workload created; pulling image", forever | `error` — "Runtime did not become ready within 600s: Image pull failing (ImagePullBackOff)…" within one reconcile tick |
| First-boot crash loop (`fault-crashloop-0`) | `provisioning` forever (per gate analysis) | `error` — "Workspace container crashed: Completed (exit 0) after 3 restarts" in ~3 min |
| Fresh Deployment strategy | `RollingUpdate` (wedge class: live specimens 3d16h / 59m) | `Recreate` (verified via kubectl) |

## Frozen-harness delta (no-regression proof)

Create pass (N=20, conc 1, deadline 300s), Ready/N and ttr p50/p95:

| Runtime | R0 | R1 | R0 p50/p95 | R1 p50/p95 | Verdict |
|---|---|---|---|---|---|
| jupyterlab | 20/20 | 20/20 | 20.2/22.9 | 20.2/23.7 | keep |
| claude-code | 20/20 | 20/20 | 19.1/20.9 | 20.3/20.8 | keep |
| code-server | 20/20 | 20/20 | 19.0/20.7 | 20.0/20.7 | keep |
| opencode-tui | 20/20 | 20/20 | 20.4/21.0 | 19.6/20.9 | keep |
| opencode-web | 20/20 | 20/20 | 20.2/20.9 | 19.8/20.4 | keep |

Lifecycle pass (N=10), Ready/N and resume p50/p95:

| Runtime | R0 | R1 | R0 resume p50/p95 | R1 resume p50/p95 | Verdict |
|---|---|---|---|---|---|
| jupyterlab | 10/10 | 10/10 | 13.2/17.9 | 13.7/26.2 | keep¹ |
| claude-code | 10/10 | 10/10 | 11.2/16.0 | 11.4/15.9 | keep |
| code-server | 10/10 | 10/10 | 6.5/15.8 | 7.1/12.4 | keep |
| opencode-tui | 10/10 | 10/10 | 8.9/13.7 | 11.9/14.1 | keep |
| opencode-web | 10/10 | 10/10 | 4.3/4.6 | 4.7/7.9 | keep |

¹ jupyterlab resume p95 26.2s vs 17.9s: single-attempt tail at n=10 (p95 =
max of 10 samples); within Recreate's expected serialization (old pod must
terminate before the new one starts — the price of eliminating the wedge
class). Well inside the 120s budget; no hangs, no failures.

Hang rate 0, failure rate 0 in both rounds. All 2042 unit tests green.

## Kept / reverted

All Round-1 changes kept. Nothing reverted.

## Remaining failure modes (re-ranked for Round 2)

1. claude-code CLI unreachable on PATH inside the ttyd terminal (WS ticket
   filed; runtime is "ready" but useless — invisible to any probe).
2. ttyd runtimes report ready with a dead inner CLI (fail-fast entrypoints,
   built not yet pushed).
3. Registry drift in `deploy-compute-module.sh` (fix committed; needs a
   rebuild+push via the corrected script to prove ac-1).
4. (Observed, environmental) stale Longhorn global-mount wedge — mitigated by
   error surfacing (FailedMount now visible + deadline errors it); full fix
   is a Longhorn-level concern, documented in the runbook.

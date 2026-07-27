# Foundry Runtime Provisioning Reliability — Final Report

Effort window: 2026-07-25 → 2026-07-26 · Branch: `fix/runtime-provisioning`
(base `00f0070`) · Hadron WS tickets: 8 filed, 8 completed with evidence+cost
(rounds 1–4). Deployed artifacts: api image digest `74ebbfed…` (final; via
`c702b54d…`, `75429cdf…`) on api/scheduler-worker/compute, runtime images
`workspace-claude-code@21274a5a…`, `workspace-opencode@89fb0ec9…`.

## Headline

The reported symptoms — *"never starts"* and *"hangs trying to start"* — were
**not** steady-state create-path defects (Round 0 measured 100/100 clean
creates). They were **fault-path defects**: any failure (unpullable image,
first-boot crash, volume-mount race, wedged rollout) left the runtime in
`provisioning` forever with a misleading message, because the platform had no
provisioning deadline, never read pod events, and gated crash detection so
first boots were exempt. Rollouts over the RWO PVC additionally wedged by
construction (RollingUpdate surge). All of these are fixed and verified.

## Per-runtime scorecard: Round 0 → final

| Runtime | Construction verdict | What changed | Create (R0 → R2) | Lifecycle (R0 → R2) |
|---|---|---|---|---|
| JupyterLab | keep (control) | nothing (image untouched) | 20/20, p95 22.9s → 20/20, p95 23.8s | 10/10 → 10/10, resume p95 17.9→21.0s |
| Claude Code CLI | **change** | CLI symlinked to /usr/local/bin (was PATH-stripped in the ttyd login shell → `command not found`); profile.d; no per-boot .bashrc append; autoupdater off; port honored; fail-fast guard | 20/20, p95 20.9s → 20/20, p95 21.9s — and the terminal now contains a **working claude 2.1.220** (verified in-pod) | 10/10 → 10/10, resume p95 16.0→13.6s |
| VS Code Server | keep (control) | nothing (minor follow-ups noted below) | 20/20, p95 20.7s → 20/20, p95 20.9s | 10/10 → 10/10, resume p95 15.8→13.2s |
| Opencode tui/web | **change** | fail-fast guard before ttyd/serve (dead inner CLI → CrashLoop → surfaced error instead of green-but-dead) | tui 20/20 p95 21.0→20.9s; web 20/20 p95 20.9→23.0s | 10/10 → 10/10 both; resume p95 tui 13.7→16.0s, web 4.6→4.8s |

Exit bar (≥95 % success, 0 hangs, ttr p95 ≤ 120s): **met by every runtime in
every round on both passes** — 450/450 harness attempts across R0/R1/R2 ended
Ready with reachable endpoints. The reliability delta of this effort lives in
the fault paths, which the harness's fault injections measure:

## Fault-path delta (the actual fixes)

| Scenario | Round 0 (old code) | Final |
|---|---|---|
| Unpullable image | `provisioning` forever, "Workload created; pulling image" (19 min observed, unbounded) | `error` — "Runtime did not become ready within 600s: Image pull failing (ImagePullBackOff)…" |
| First-boot crash loop | `provisioning` forever (crash gate excluded first boot) | `error` — "Workspace container crashed: … after 3 restarts" in ~3 min |
| Rollout/update over RWO PVC | Wedged forever (live: 3d16h Init:0/1; 59m mount-busy) | New Deployments `strategy: Recreate` — surge wedge impossible |
| FailedMount / FailedAttachVolume / Unschedulable / CreateContainerConfigError | invisible | surfaced into `status_message` (events gated by pod-phase + 10-min recency) |
| Transient Deployment-read miss during provisioning | flipped to `stopped` = permanent wedge | left alone until the deadline governs |
| Healthy resume with stale start timestamp | (new-risk found in review) would flap to `error` → 48h reaper purge | `STARTING` stamps `last_started_at`; READY clears stale messages |
| **Orphan-cleanup TOCTOU** (Round 4) | reconciler reaped namespaces mid-create → opaque 500 (2/350 creates observed) | age grace (15 min) + per-candidate DB re-check; terminating-namespace creates wait-or-clear-error. Post-fix create pass 100/100, zero create-rejected |
| **Perceived readiness lag** (Round 3) | UI grid showed `provisioning` up to 60s after actual ready (list endpoint never reconciled) | list refreshes transitional rows; perceived ttr p50 36–46s → ~20s; `compute.runtime.ready` now published for SSE |

## Failure-taxonomy shrink

Round-0 stall-point list: 22 silent stall points (path-map.md). Fixed across
rounds 1–4: #2, #3, #4, #5(partial: surfaced), #6, #7, #15 (list refresh),
#20 (`ready` event), #22, the RollingUpdate wedge, the orphan-cleanup TOCTOU
(a 23rd stall point the harness itself uncovered), and 3 construction
defects. Remaining (documented, outside the exit bar): reconciler serial
sweep at scale (#17), fail-soft key-mint silence (#10/#11), `pending` orphan
sweep (#1), batch-agent `ready`-at-submission (#21).

## Changes kept vs reverted

Kept: everything (commits `efb1787…` onward on the branch). Reverted:
nothing — no change regressed any frozen-harness metric, lifecycle behavior,
or unit test (suite 2029 → 2049 green, 20 tests added). 600 harness attempts
recorded across rounds 0–4; the only 2 non-ready outcomes (rounds 0–3) were
the TOCTOU strikes that became Round 4's fix.

## Environmental / residual notes

- Stale Longhorn globalmount ("already mounted or mount point busy") is a
  node-level condition; it is now *visible* (FailedMount surfaced + deadline
  errors it) but not *prevented* here. Runbook covers remediation.
- Cross-node resume pays Longhorn detach/reattach lag (~45s; measured and
  attributed on opencode-web in rounds 3–4: `Multi-Attach` until the old
  node releases, then serving in ~3s). Placement-dependent, within budget,
  pre-existing; same-node resumes stay 5–15s.
- Live runtime `6249780e4e` (n8n) still carries a pre-fix wedged RollingUpdate
  surge pod (old pod serving fine). Its next stop/start rebuilds the
  Deployment with Recreate; not force-bounced since the workload is in use.
- Round-0's exit-bar numbers were already green for steady-state paths — the
  honest reading is that this effort's value is fault-path determinism (wedge
  → actionable terminal error) plus the claude-code terminal actually working.

## Artifacts

- Harness: `scripts/bench/provision-reliability/harness.py` (create +
  lifecycle modes, strict Ready, self-cleaning incl. volume-tombstone purge,
  401 auto-relogin).
- Raw data: `docs/reliability/results/round-{0,1,2}/` (300 attempt records,
  fault injections, live specimens).
- Docs: `baseline.md` (path map + scorecard + frozen contract), `path-map.md`
  (22 stall points), `round-1.md` … `round-4.md`,
  `docs/operations/runtime-provisioning-runbook.md`.
- Hadron WS: 1f047daf, c580a1ab, f14c7956, 24b0277f, 260faff4, a57c4a44,
  e943a2ab, ddd24fe3 — all completed with commit SHAs, verification, and
  numeric cost.

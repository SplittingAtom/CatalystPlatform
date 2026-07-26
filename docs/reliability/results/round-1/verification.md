# Round 1 — On-cluster verification (2026-07-25, image digest c702b54d...)

Deployed: api/scheduler-worker/compute digest-pinned to
`localhost:30500/catalyst/api@sha256:c702b54ddbba763351daa1cbdc70a149f89507b0645bd95dbf90483c0e1a1782`
(source at branch commit 2ef0d03, fixes 07ca6c7 + 4993267).

## Fault specimen (before/after on the SAME runtime)

Runtime `fault-brokenimg-0` (unpullable image), created pre-deploy:

| | status | status_message |
|---|---|---|
| Old code, +19 min | `provisioning` | "Workload created; pulling image" (would persist forever) |
| New code, ≤1 reconcile tick after rollout | `error` | "Runtime did not become ready within 600s: Image pull failing (ImagePullBackOff) — the runtime image cannot be pulled from the registry" |

## Recreate strategy

Fresh code-server runtime `bench-stratcheck`:
`kubectl get deploy -o jsonpath='{.items[0].spec.strategy.type}'` → **`Recreate`**.
(Pre-existing runtimes keep RollingUpdate until their next stop/start —
each resume rebuilds the Deployment, so the fleet converges organically.)

## Frozen harness re-run

Create pass N=20×5 + lifecycle N=10×5 chained; results land in this
directory as `create-*.jsonl` / `lifecycle-*.jsonl` when complete.

## Crashloop fault injection (first boot)

Runtime `fault-crashloop-0` (image whose entrypoint exits immediately —
python3 REPL with no tty):

| | status | status_message |
|---|---|---|
| Old code (per path map) | `provisioning` forever | "Workload created; pulling image" |
| New code, ~3 restarts (~3 min) | `error` | "Workspace container crashed: Completed (exit 0) after 3 restarts" |

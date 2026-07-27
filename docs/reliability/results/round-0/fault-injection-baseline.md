# Round 0 — Fault-injection baseline (deployed code, pre-Round-1)

Scenario: development runtime created from a catalog row whose image does not
exist (`catalyst-containers/does-not-exist:latest`). Runtime id
`8374cd9e-d8ee-4190-b9b2-579a389d5c1a`, slug `fault-brokenimg-0`, created
2026-07-25T21:13:56Z.

Observed (2026-07-25T21:33Z, +19 min, including a detail-GET which triggers
the opportunistic refresh):

```
API:  status=provisioning  status_message="Workload created; pulling image"
Pod:  ws-fault-brokenimg-0-...  0/1  ImagePullBackOff  19m
```

- No provisioning deadline fired (none exists in the deployed code).
- ImagePullBackOff never surfaced — the message still claims a healthy pull.
- Per the path map this state persists indefinitely (stall points 2+3).

Round-1 acceptance on this same specimen: after deploying the fix, the
reconciler must transition it to `error` with a status_message naming the
image-pull failure (deadline 600s long exceeded). The specimen is left
wedged on the cluster for exactly that verification.

# Round 0 — Live failure specimens (pre-baseline, observed 2026-07-25)

Captured before any harness run or code change. These are runtimes wedged on the
live cluster at the moment the investigation started, i.e. organic occurrences of
the reported symptoms.

## Specimen 1 — `ws-dad9ef16ad` (opencode-tui): "hangs in provisioning", Longhorn mount busy

- DB row: `status=provisioning`, `status_message="Workload recreated"`, stuck ≥ 59 min.
- Pod `ws-dad9ef16ad-6ccc8d46fd-b7svm`: `ContainerCreating` for 59 min on compute1.
- Events (verbatim):
  ```
  Warning  FailedMount  2m20s (x36 over 59m)  kubelet
  MountVolume.MountDevice failed for volume "pvc-51486d2c-..." : rpc error: code = Internal
  desc = mount failed: exit status 32
  Output: .../globalmount: /dev/longhorn/pvc-51486d2c-... already mounted or mount point busy.
  ```
- VolumeAttachment for the PVC: attached to compute1 (same node the pod scheduled to),
  yet the ext4 mount fails "busy" — stale globalmount left by a previous pod incarnation.
- No provisioning timeout fired; no error surfaced to the user. Status message is
  "Workload recreated" — misleading.

## Specimen 2 — `ws-6249780e4e` (n8n): wedged Deployment rollout, DB says `ready`

- Two pods for one Deployment: old ReplicaSet pod `1/1 Running` (3d16h), new
  ReplicaSet pod `0/1 Init:0/1` for **3d16h**.
- DB row: `status=ready`, `status_message="Workload created; pulling image"` (stale).
- Deployment strategy (both specimens): `RollingUpdate maxSurge=25% maxUnavailable=25%`
  over an **RWO Longhorn PVC** — the surged pod can never mount the volume the old pod
  holds; rollout wedges forever.
- Init container `clone-repo` (alpine/git) clones `https://github.com/...` into
  `/home/workspace` — external network dependency inside the startup critical path.

## Cluster preconditions at capture time

- 4 nodes (compute1–4), 8 CPU / 16 GB each, 14–37 % memory utilization.
- StorageClass `longhorn` (default), RWO, `Immediate` binding, reclaim `Delete`.
- Runtime images: Forgejo registry `git.atom.splittingatom.io/catalyst-containers/*`;
  anonymous pull = 401; pods use per-namespace `forgejo-registry` dockerconfigjson secret;
  `imagePullPolicy: Always` with `:latest` tags (jupyterlab pinned `v2`).
- Registry manifest fetch with creds: 110–230 ms (fast, healthy at capture time).
- Only compute1 had a cached workspace image (`workspace-opencode`, 780 MB); all other
  nodes cold — first provision on any other node pays the full pull.
- compute DB: 17 stopped / 2 ready / 1 provisioning (= specimen 1).
- Unit suite green at baseline: 2029 passed (commit at branch point of
  `fix/runtime-provisioning`).

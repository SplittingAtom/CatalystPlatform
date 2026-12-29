# Troubleshooting

Issues encountered during the migration and their solutions.

## PostgreSQL: "directory exists but is not empty"

**Error:**
```
initdb: error: directory "/var/lib/postgresql/data" exists but is not empty
initdb: detail: It contains a lost+found directory, perhaps due to it being a mount point.
```

**Cause:** Longhorn PVCs contain a `lost+found` directory at the root. PostgreSQL refuses to init into a non-empty directory.

**Fix:** Add `subPath: pgdata` to the volume mount in the StatefulSet:
```yaml
volumeMounts:
  - name: data
    mountPath: /var/lib/postgresql/data
    subPath: pgdata
```

This mounts the PVC at a subdirectory instead of the root, avoiding the `lost+found` conflict.

## API: "No module named 'cryptography'"

**Error:** `ModuleNotFoundError: No module named 'cryptography'`

**Cause:** Several Python packages are imported by the codebase but not listed in `requirements.txt`:
- `email-validator` (required by Pydantic)
- `cryptography` (used by Fernet encryption in catalog backup)
- `websockets` (terminal proxy)
- `numpy` and `pandas` (data processing)

**Fix:** Added explicit pip installs to the Dockerfile:
```dockerfile
RUN pip install --no-cache-dir --prefix=/install -r requirements.txt && \
    pip install --no-cache-dir --prefix=/install \
      email-validator cryptography websockets numpy pandas
```

## API: "invalid literal for int()" on FLIGHT_RUST_PORT

**Error:**
```
ValueError: invalid literal for int() with base 10: 'tcp://10.43.103.121:8816'
```

**Cause:** Kubernetes automatically injects environment variables for every Service in the namespace. A service named `flight-rust` generates env vars like:
```
FLIGHT_RUST_PORT=tcp://10.43.103.121:8816
FLIGHT_RUST_SERVICE_HOST=10.43.103.121
```

The Python `config/settings.py` reads `FLIGHT_RUST_PORT` expecting an integer, but gets the k8s-injected TCP URL instead.

**Fix:** Explicitly set the env vars in the API and scheduler-worker deployments to override the k8s-injected values:
```yaml
env:
  - name: FLIGHT_RUST_HOST
    value: flight-rust
  - name: FLIGHT_RUST_PORT
    value: "8816"
  - name: FLIGHT_HTTP_PORT
    value: "8817"
```

**Prevention:** Be aware that any k8s Service name that matches an env var prefix used by your app will cause collisions. The k8s naming convention is `{SERVICE_NAME}_PORT`, `{SERVICE_NAME}_SERVICE_HOST`, etc. (with hyphens converted to underscores and uppercased).

## Terminal: "read-only file system" on /run/secrets

**Error:**
```
unable to start container process: error mounting ... to rootfs at "/var/run/secrets/kubernetes.io/serviceaccount":
create mountpoint: read-only file system
```

**Cause:** The terminal container's security context (`capabilities.drop: ALL`) combined with mounting a secret at `/run/secrets` conflicted with Kubernetes trying to mount the service account token at `/var/run/secrets/kubernetes.io/serviceaccount`.

**Fix:** 
1. Changed the API key mount path from `/run/secrets` to `/home/catalyst/.secrets`
2. Simplified the security context (removed `cap_drop: ALL` with selective adds, kept `allowPrivilegeEscalation: false` and `runAsNonRoot: true`)

## Shield: "go.mod requires go >= 1.24.0"

**Error:** `go: go.mod requires go >= 1.24.0 (running go 1.22.12)`

**Cause:** `shield/go.mod` specifies `go 1.24.0` but the Dockerfile used `golang:1.22-alpine`.

**Fix:** Updated `shield/Dockerfile` from `golang:1.22-alpine` to `golang:1.24-alpine`.

## Next.js: "Error occurred prerendering page"

**Error:** `Error occurred prerendering page "/". Export encountered an error on /page`

**Cause:** Next.js standalone build tries to prerender pages. Client-side pages using `useSearchParams` fail during prerendering because there's no API available at build time.

**Fix:** Added `export const dynamic = "force-dynamic"` to `ui/src/app/layout.tsx` to skip prerendering for all routes. This is appropriate since all pages are client-rendered (`"use client"`).

## compute1 DiskPressure → eviction storm → wedged kubelet

**Symptom:** Pods on `compute1` show `Evicted`; freshly-scheduled pods sit
`Pending` with no container activity; the node reports `DiskPressure=True`; a
large backlog of `Evicted`/`Failed` pod records accumulates (thousands). Knock-on
effects: Longhorn control-plane pods on compute1 evicted, Longhorn volume
deletions stuck terminating.

**Cause:** Until 2026-12-27 the deploy workflow built images **on compute1**
(`docker build` in `~/catalyst-src`); builds now run on compute5, which has a
455G root disk. k3s runs pods via **containerd**, so these Docker images are
pure build leftovers that never get cleaned and fill compute1's small root LV
(`/dev/mapper/ubuntu--vg-ubuntu--lv`, ~57G). `/var/lib/longhorn` is a separate
458G disk and is unaffected — it's the **root fs** that fills.

**Fix:**
```bash
# reclaim Docker build leftovers (safe: containerd/running pods unaffected)
sudo docker builder prune -af && sudo docker image prune -af
# clear the dead pod-record backlog
sudo kubectl delete pods -A --field-selector=status.phase=Failed
# if kubelet stays wedged (stale DiskPressure, pods stuck Pending):
sudo systemctl restart k3s        # control-plane node — API blips ~30-60s, running pods survive
```

**Prevention:** build on compute5, never on compute1. On compute5, run
`sudo docker builder prune -af && sudo docker image prune -af` periodically;
its root disk is large but still shared with the kubelet.

## Longhorn: volumes stuck "terminating" / orphaned replica data

**Symptom:** `kubectl -n longhorn-system get volumes.longhorn.io` shows volumes
with a `deletionTimestamp` that never complete; `orphans.longhorn.io` CRDs
accumulate.

**Cause:** When a workspace namespace/PVC is torn down, Longhorn deletes the
volume — but the cascade can wedge on the `longhorn.io` finalizer (often
alongside the compute1 issue above), leaving `PV=Released` volumes and orphaned
replica data behind.

**Fix (only for volumes whose PVC + namespace are truly gone):**
```bash
# 1. CONFIRM orphaned: PV Released AND its PVC/namespace gone. Detached volumes
#    with a Bound PVC are HIBERNATED runtimes — never delete those.
sudo kubectl get pv <pvc-...> -o jsonpath='{.status.phase} {.spec.claimRef.namespace}'
# 2. remove finalizers on the volume AND its engines/replicas, then drop the PV
K="sudo kubectl -n longhorn-system"
for R in $($K get engines.longhorn.io,replicas.longhorn.io -l longhornvolume=<pvc-...> -o name); do
  $K patch $R -p '{"metadata":{"finalizers":[]}}' --type=merge; done
$K patch volumes.longhorn.io <pvc-...> -p '{"metadata":{"finalizers":[]}}' --type=merge
sudo kubectl delete pv <pvc-...> --wait=false
# delete orphan CRDs (blocks synchronously — always use --wait=false + timeout)
timeout 8 $K delete orphan.longhorn.io <name> --wait=false
```
**Enable auto-cleanup going forward:**
`kubectl -n longhorn-system patch settings.longhorn.io orphan-auto-deletion --type=merge -p '{"value":"true"}'`

## Foundry Storage page: "orphaned volumes" won't clear

**Symptom:** foundry.atom.splittingatom.io/storage lists many volumes tagged
**orphaned** that never disappear, even after clicking delete.

**Cause:** The Storage page flags a volume `orphaned` when its
`compute.compute_workspaces` row has status `terminated`/`error` (a DB
tombstone — unrelated to Longhorn orphans). These accumulate because a runtime's
namespace/Longhorn volume is reclaimed but the DB row remains.

**Fix:** `services/compute/native.py` `delete_volume` now hard-deletes the
workspace row after tearing down the namespace, so the trash button clears the
volume for good (FKs are CASCADE on `compute_workspace_access`, SET NULL on
`compute_audit_log`). To clear a pre-existing backlog directly:
```bash
sudo kubectl -n catalyst exec supabase-db-0 -- \
  psql -U supabase -d supabase -c \
  "DELETE FROM compute.compute_workspaces WHERE status IN ('terminated','error');"
```
Never delete `stopped` rows — those are **hibernated** runtimes (their Longhorn
volumes show detached, but the PVC is still Bound).

## General Debugging Commands

```bash
# Pod logs
sudo kubectl logs <pod-name> -n catalyst --tail=50
sudo kubectl logs <pod-name> -n catalyst --previous  # Previous crash

# Pod events
sudo kubectl describe pod <pod-name> -n catalyst

# Exec into a pod
sudo kubectl exec -it <pod-name> -n catalyst -- /bin/sh

# Check DB connectivity
sudo kubectl exec postgres-0 -n catalyst -- pg_isready -U catalyst -d iceberg_catalog
sudo kubectl exec supabase-db-0 -n catalyst -- pg_isready -U supabase -d supabase

# Restart a deployment
sudo kubectl rollout restart deployment/<name> -n catalyst

# Watch rollout
sudo kubectl rollout status deployment/<name> -n catalyst
```

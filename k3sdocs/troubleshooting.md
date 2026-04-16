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

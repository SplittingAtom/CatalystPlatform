# Workspace Runtime Images

Container images used as Compute-module workspace runtimes.

Each image:

- Runs a user-facing application (JupyterLab, code-server, Marimo, Langflow, or Claude Code CLI) on an HTTP port.
- Exposes an SSH daemon on port 22.
- Provides a non-root `workspace` user (UID 1000) and `/home/workspace` as the working directory (mounted from the workspace's PVC at runtime).
- Runs unprivileged — all Catalyst-specific configuration (SSH password, user tokens) is injected at pod-creation time by the provisioner via environment variables loaded from a per-workspace Kubernetes Secret.

## SSH access contract

Images ship with SSH password auth disabled (`PasswordAuthentication no`)
and `PermitRootLogin no` — access is **pubkey-only**:

- The provisioner writes the workspace owner's registered public keys
  (Foundry → Settings → SSH keys) to `/home/workspace/.ssh/authorized_keys`
  via pod exec on every READY transition and whenever keys change. The home
  dir is the PVC, so keys survive restarts and resumes.
- The same exec pass fixes `StrictModes` hazards (fsGroup leaves the home dir
  group-writable) and normalizes a `!`-locked shadow entry to `*` so pubkey
  auth works on PAM-less (Alpine) images.
- The entrypoints still honor `$WORKSPACE_SSH_PASSWORD` (sets the password
  and re-enables password auth) as a legacy/dev hook, but the platform never
  injects it.
- **Dockerfile-managed platform containers** (built via the Foundry
  Containers admin API, not from this directory) must follow the same
  contract when they can run as development Runtimes: install
  `openssh-server` + `gosu`, bake host keys (`ssh-keygen -A`), and start
  sshd from a root entrypoint before dropping to the app user. Precedents:
  `workspace-jupyterlab-ai:v9`, `workspace-marimo-ai:v5` (their Dockerfiles
  live on `compute_builds.dockerfile`).

## Build & publish

These images are built by Kaniko and pushed to the in-cluster registry (`registry.catalyst.svc.cluster.local:5000`) — see `k8s/system/compute-wildcard-ingress.yaml` for the registry Deployment.

Manual build (outside the cluster, for dev):

```bash
cd docker/compute-runtimes/jupyterlab
docker build -t registry.catalyst.svc.cluster.local:5000/workspace-jupyterlab:latest .
docker push registry.catalyst.svc.cluster.local:5000/workspace-jupyterlab:latest
```

## Image list

| Slug          | Base             | Primary app port | Description                         |
|---------------|------------------|------------------|-------------------------------------|
| `jupyterlab`  | python:3.12-slim | 8888             | JupyterLab                          |
| `code-server` | python:3.12-slim | 8080             | Browser-based VS Code               |
| `marimo`      | python:3.12-slim | 2718             | Marimo reactive notebook            |
| `langflow`    | python:3.12-slim | 7860             | Langflow visual LLM builder         |
| `claude-code` | debian:bookworm  | 7681             | ttyd + Claude Code CLI              |

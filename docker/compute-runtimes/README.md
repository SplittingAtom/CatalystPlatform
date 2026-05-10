# Workspace Runtime Images

Container images used as Compute-module workspace runtimes.

Each image:

- Runs a user-facing application (JupyterLab, code-server, Marimo, Langflow, or Claude Code CLI) on an HTTP port.
- Exposes an SSH daemon on port 22.
- Provides a non-root `workspace` user (UID 1000) and `/home/workspace` as the working directory (mounted from the workspace's PVC at runtime).
- Runs unprivileged — all Catalyst-specific configuration (SSH password, user tokens) is injected at pod-creation time by the provisioner via environment variables loaded from a per-workspace Kubernetes Secret.

## Difference from CribPOC

CribPOC hardcoded `workspace:0310` as the SSH password in every image. That's replaced here with **runtime injection**:

- The image ships with SSH password auth disabled (`PasswordAuthentication no`).
- The entrypoint reads `$WORKSPACE_SSH_PASSWORD` (provided via a mounted k8s Secret) and sets the password, then enables password auth.
- If no password is provided, only SSH key auth works (keys must be added via `/home/workspace/.ssh/authorized_keys`).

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

# deploy/forgejo — Headless Forgejo (forge engine)

Stock, unmodified Forgejo deployed as a pinned dependency (same category as
Postgres/MinIO/Valkey — see ADR "Repo & Project Organization"). No fork, no
Forgejo source in this repo; config only. It provides git hosting, the OCI
container registry + package registries, LFS-on-S3, Actions, webhooks, and
the admin API that the Workspaces BFF drives via Sudo impersonation.

## Surfaces

| Hostname | What | Audience |
|----------|------|----------|
| `git.atom.splittingatom.io` | git smart-HTTP (`/{owner}/{repo}.git/**`), OCI registry (`/v2/**`), package APIs (`/api/packages/**`), LFS | git/docker/pip clients |
| `git.atom.splittingatom.io:2222` | git over SSH (LoadBalancer, klipper-lb on every node) | git clients |
| `git-admin.atom.splittingatom.io` | full Forgejo web UI | **operators only** — never linked from product UI |

The web UI is structurally unreachable on `git.atom` — the IngressRoute
only matches the machine paths. Users never see a second app.

## Files

- `helmchart.yaml` — k3s helm-controller `HelmChart` CR: chart
  `oci://code.forgejo.org/forgejo-helm/forgejo` (version pinned), image
  pinned by LTS tag **and** multi-arch digest, app.ini via `gitea.config`.
- `ingress.yaml` — Traefik `IngressRoute`s (path-filtered external + operator).

## Out-of-band prerequisites (not in git)

| Thing | Where | Content |
|-------|-------|---------|
| `secret/forgejo-secrets` | ns `catalyst` | `DB_PASSWD`, `MINIO_ACCESS_KEY`, `MINIO_SECRET_KEY` |
| `secret/forgejo-admin` | ns `catalyst` | `username`, `password`, `email` (operator login) |
| Postgres | `postgres-0` | database `forgejo` owned by user `forgejo` |
| MinIO | `192.168.1.5:9000` | bucket `forgejo` (attachments/LFS/avatars/packages) |

Git repositories themselves live on a 30Gi Longhorn PVC (filesystem storage
is required for git), everything blob-like goes to MinIO.

## Deploy / upgrade

```bash
sudo kubectl apply -f deploy/forgejo/helmchart.yaml -f deploy/forgejo/ingress.yaml
sudo kubectl get pods -n catalyst -l app.kubernetes.io/name=forgejo
```

Upgrading: bump `spec.version` (chart) and/or `image.tag` + `image.digest`
**together** (`docker buildx imagetools inspect
code.forgejo.org/forgejo/forgejo:<tag>-rootless` for the digest), re-apply.
Track the Forgejo LTS line (currently 15.0.x).

## Hardening choices

- self-registration off (`DISABLE_REGISTRATION`), anonymous browsing off
  (`REQUIRE_SIGNIN_VIEW`)
- repo units trimmed to code/releases/pulls — issues/wiki/projects are the
  portal's job
- password sign-in form intentionally **left enabled** until the identity
  ticket delivers Traefik forward-auth; disabling it now would lock
  operators out (no OAuth source exists yet)
- Actions and Packages enabled (Actions is the v1 jobs story)
- webhooks may target in-cluster (private) receivers: `ALLOWED_HOST_LIST: private`

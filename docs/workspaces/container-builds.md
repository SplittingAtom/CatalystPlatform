# Container Builds — How Runtime Images Get Built

How a Foundry **Container** (runtime image) goes from a Dockerfile in a text
box to a versioned, provisionable image — and how the build machinery is
configured, pinned, and refreshed.

## The model

A **Container** is a named, versioned image definition stored in the compute
service (`compute_runtimes` + `compute_builds`). Each build produces an
immutable **version** (`v1, v2, …`) with its own image tag; a successful
build auto-activates. Runtimes (instances) launch from the active version.

Four ways a Container comes to exist:

| Path | API | What happens |
|---|---|---|
| **Import** | `POST /compute/runtimes/import` | Wraps an existing registry image: a synthesized `FROM <image>` Dockerfile is stored and built, re-tagging it into the platform registry as v1 |
| **Build** | `POST /compute/runtimes/build` | A user-supplied Dockerfile becomes v1 |
| **Fork** | `POST /compute/runtimes/{id}/fork` | Copies an existing Container's current Dockerfile, app port, and supported types into a new independent Container; builds v1 with a "Forked from …" note |
| **Builtin seed** | startup | `core/compute/dockerfile_seed.py` backfills Dockerfiles for the images shipped in `docker/compute-runtimes/` |

Edits go through `PUT /compute/runtimes/{id}/dockerfile` (`rebuild: true`
builds a new version). The BFF proxies all of this under
`/bff/admin/containers/*`; the Foundry UI's **Settings → Containers** page is
the human front end.

## The build pipeline

1. **Submit** — `KanikoBuilder.build_runtime()` reserves the next version
   number, computes the destination tags (`workspace-<slug>:v<N>` plus
   `:latest`), and calls `K8sClient.submit_kaniko_build()`.
2. **Dockerfile → ConfigMap** — the Dockerfile text is written to a
   ConfigMap in the build namespace (`catalyst-compute-builds`). **This is
   the entire build context** — there is no directory of files.
3. **Kaniko Job** — a one-shot k8s Job runs the Kaniko executor
   (image from `COMPUTE_KANIKO_IMAGE`, see below) with the ConfigMap mounted
   at `/workspace` and registry credentials from the
   `forgejo-registry-dockercfg` Secret mounted at `/kaniko/.docker`. The pod
   is unprivileged — no Docker daemon, no host mounts.
4. **Push** — Kaniko pushes the version tag and `:latest` to the build
   registry (`COMPUTE_BUILD_REGISTRY`, the in-cluster Forgejo registry).
5. **Reconcile** — the compute service polls the Job
   (`refresh_build`), captures logs, and on success marks the build
   `complete` and activates it (`active_version_id`); failures store the
   error and logs for the UI.

```
Dockerfile (UI/API) ──▶ ConfigMap ──▶ Kaniko Job (catalyst-compute-builds)
                                          │ push v<N> + latest
                                          ▼
                          Forgejo registry (catalyst-containers/*)
                                          │ on success
                                          ▼
                          build row: complete → auto-activate vN
```

## Dockerfile rules (the no-context constraint)

Because the Dockerfile is the only build input:

- **`COPY`/`ADD` from context always fail** (`lstat /workspace/<file>: no
  such file or directory`). Materialize files in the Dockerfile itself:
  inline them with `RUN printf '%s\n' … > /path`, or fetch at build time
  with `curl`/`pip`/`apt-get`.
- Some **builtin seeded Dockerfiles** still contain `COPY` lines (they were
  backfilled verbatim from `docker/compute-runtimes/`, where the files sit
  next to the Dockerfile). Rebuilding or forking those versions fails until
  the `COPY` is inlined — the build log names the missing file.
- The persistent volume mounts over `/home/workspace` at runtime — bake
  config into `/etc` or `/opt`, never the home dir.
- 128 KB Dockerfile limit; one build per Container at a time.

## The builder image: provenance & pinning

Upstream Kaniko (`gcr.io/kaniko-project/executor`) was archived by Google —
no more CVE or compatibility fixes. Catalyst runs a **maintained build of
the Chainguard fork** ([chainguard-forks/kaniko](https://github.com/chainguard-forks/kaniko)),
published by the GitLab CI Utils project
(`registry.gitlab.com/gitlab-ci-utils/container-images/kaniko:debug`,
entrypoint `/kaniko/executor`, CLI-compatible with upstream).

The executor image is configuration, not a hardcode:

| Setting | Env | Value |
|---|---|---|
| `kaniko_image` | `COMPUTE_KANIKO_IMAGE` | Default: `registry.gitlab.com/gitlab-ci-utils/container-images/kaniko:debug`; **our deployment pins a digest of an in-cluster mirror** (`k8s/system/compute.yaml`) |

Mirroring + digest-pinning means builds don't depend on an external registry
being up, and the executor can't drift underneath us.

### Refreshing the pinned executor

```bash
# on compute1
sudo docker pull registry.gitlab.com/gitlab-ci-utils/container-images/kaniko:debug
sudo docker run --rm registry.gitlab.com/gitlab-ci-utils/container-images/kaniko:debug version
sudo docker tag  registry.gitlab.com/gitlab-ci-utils/container-images/kaniko:debug \
                 localhost:30500/catalyst/kaniko-executor:chainguard-fork
sudo docker push localhost:30500/catalyst/kaniko-executor:chainguard-fork

# ⚠️ Pin the digest the IN-CLUSTER registry reports — docker push can
# rewrite the manifest, so the source digest may NOT match:
curl -sI -H "Accept: application/vnd.oci.image.manifest.v1+json, application/vnd.docker.distribution.manifest.v2+json" \
  http://localhost:30500/v2/catalyst/kaniko-executor/manifests/chainguard-fork \
  | grep -i docker-content-digest
```

Put that digest in `COMPUTE_KANIKO_IMAGE` in `k8s/system/compute.yaml`,
`kubectl apply` it, and verify with a throwaway build
(`POST /bff/admin/containers/build` with a `FROM alpine` Dockerfile — should
complete in seconds; check the Job pod's `image:` shows the new digest).

## Configuration reference

| Env | Purpose | Live value |
|---|---|---|
| `COMPUTE_IMAGE_REGISTRY` | Registry pods pull runtime images from | `git.atom.splittingatom.io/catalyst-containers` |
| `COMPUTE_BUILD_REGISTRY` | Registry Kaniko pushes to (pod-reachable name) | `git.atom.splittingatom.io/catalyst-containers` |
| `COMPUTE_BUILD_NAMESPACE` | Namespace for build Jobs + Dockerfile ConfigMaps | `catalyst-compute-builds` |
| `COMPUTE_KANIKO_IMAGE` | Kaniko executor image | digest-pinned in-cluster mirror |

## Troubleshooting

| Symptom | Cause & fix |
|---|---|
| Build fails: `failed to get fileinfo for /workspace/<file>` | Dockerfile uses `COPY`/`ADD` — inline the file with `RUN printf` (see rules above) |
| Build pod `ImagePullBackOff` on the **kaniko** image | `COMPUTE_KANIKO_IMAGE` digest doesn't match what the in-cluster registry serves — re-run the refresh procedure and pin the registry-reported digest |
| Build pod evicted (ephemeral storage) | Node disk pressure — prune Docker build cache on compute1 first (`sudo docker builder prune -f`); build large images sequentially |
| Build stuck `building` forever | Check `kubectl get pods -n catalyst-compute-builds` and the Job logs; the reconciler only flips status when the Job reaches a terminal state |
| Fork of a builtin fails at v1 | The seeded Dockerfile has `COPY` lines — edit the fork's Dockerfile tab and inline them |

Future direction (multi-distro portability, pluggable BuildKit driver):
see the "Portable Runtime Image Builds" spec in Hadron — WS project,
spec `e9583115-21b4-4c05-84c4-5826f0db5938`.

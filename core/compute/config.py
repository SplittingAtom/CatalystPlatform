"""Environment-driven configuration for the Compute module."""

from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache


@dataclass(frozen=True)
class ComputeSettings:
    """Runtime configuration for workspace provisioning.

    Values resolved from env vars at startup; never mutated at runtime.
    """

    # DNS domain for workspace ingress: ``ws-<slug>.<domain>``.
    # Must match the wildcard cert in k8s/system/compute-wildcard-ingress.yaml.
    ingress_domain: str

    # Image pull registry (what pods reference) and Kaniko push target.
    # These differ because in-cluster registries are often reachable at
    # different hostnames from pod vs. node perspective.
    image_registry: str
    build_registry: str

    # Kaniko executor image the build Jobs run. Upstream
    # gcr.io/kaniko-project is archived/unmaintained; deployments should pin
    # a digest of a maintained build of the Chainguard fork (ours is
    # mirrored into the in-cluster registry — see
    # docs/workspaces/container-builds.md).
    kaniko_image: str

    # Registry-backed layer caching for RUN instructions: repeated builds of
    # heavy layers (the AI images' pip installs) hit the cache repo instead
    # of re-executing. Cache layers push with the same registry creds.
    kaniko_cache_enabled: bool
    kaniko_cache_repo: str

    # Kubernetes namespaces.
    workspace_namespace_prefix: str        # e.g. "catalyst-ws-" → catalyst-ws-<slug>
    build_namespace: str                   # Kaniko jobs live here
    system_namespace: str                  # Catalyst system namespace

    # Traefik entrypoint used for workspace ingress.
    traefik_entrypoint: str

    # Hostname users SSH to for workspace access. NodePorts answer on every
    # cluster node, so any node's name works; advertised via the /ssh API,
    # never hardcoded in the UI.
    ssh_host: str

    # Name of the TLS secret (in ``system_namespace``) that covers
    # ``<anything>.<ingress_domain>``. The provisioner copies it into each
    # workspace namespace so the per-workspace Ingress can reference it.
    tls_secret_name: str

    # Application type (v1.3): apps serve at ``<sub>.<apps_base_domain>`` behind
    # the wildcard cert ``apps_tls_secret_name`` (copied per-namespace like
    # ``tls_secret_name``). ``apps_allow_public`` is the Helm side of the D9
    # public double-gate.
    apps_base_domain: str
    apps_tls_secret_name: str
    apps_allow_public: bool

    # StorageClass for PVCs.
    storage_class: str

    # Default resource bounds applied when the caller doesn't specify.
    default_cpus: float
    default_memory_mb: int
    default_storage_gb: int

    # Per-user cap of concurrently RUNNING instances (0 = unlimited).
    # Hibernated (stopped) instances do not count.
    max_running_per_user: int

    # Per-user concurrent workspace cap (0 = unlimited). Legacy total cap.
    max_workspaces_per_user: int

    # Per-Workspace caps for the not-yet-live Runtime types (D3). Scaffolding
    # only in v1 — enforced when Application (v1.3) / Agent (v1.4) light up.
    max_application_runtimes: int
    max_agent_runtimes: int

    # Model pod backstop (spec fb278c86). The real quota
    # (max_model_deployments, counting deployments) is enforced by the serving
    # control plane; this per-user pod cap includes surge headroom.
    max_model_runtimes: int

    # Headless Agent Runtime wall-clock budget (spec 0caa3c5e P1). A batch
    # agent is killed at ``CATALYST_AGENT_TIMEOUT`` (defaults to
    # ``agent_default_timeout_seconds``); the request value is clamped to
    # ``agent_max_timeout_seconds``.
    agent_default_timeout_seconds: int
    agent_max_timeout_seconds: int

    # Auto-hibernate an idle READY instance after this many seconds of
    # inactivity (0 = never). PV persists; resume is fast.
    idle_hibernate_seconds: int

    # A runtime still in pending/provisioning/starting after this many
    # seconds transitions to ERROR with the best-known cause instead of
    # hanging forever (0 = no deadline). Must comfortably exceed the k8s
    # startup-probe budget (~180s) plus a cold image pull.
    provisioning_deadline_seconds: int
    # Auto-hibernate a Workload left PAUSED this long (spec e9523fa8 D12).
    # Pause holds RAM, so an abandoned pause parks memory indefinitely without
    # this escape valve. 0 disables the timer.
    pause_max_minutes: int

    # Per-Workspace-namespace ResourceQuota ceilings.
    ns_quota_cpu: str
    ns_quota_memory: str
    ns_quota_pods: int
    ns_quota_storage: str

    # Dry-run mode: skip actual k8s calls. Used in tests / CI where we don't
    # have a live cluster. Set via COMPUTE_DRY_RUN=1.
    dry_run: bool

    # Name of the docker-registry pull secret for the Forgejo OCI registry
    # (copied into each workspace namespace at provision).
    registry_pull_secret: str

    # Base URL a running container uses to reach the Catalyst API (lake
    # queries / iceberg REST) as the provisioning user.
    api_internal_url: str

    # Fernet key for encrypting workspace bootstrap tokens (Jupyter token,
    # code-server password). If empty, tokens are stored plaintext with a
    # warning — OK for self-hosted single-tenant, not OK for production.
    token_encryption_key: str

    # Model Gateway integration (WS 29c90b93). The adapter mints/rotates/
    # revokes per-instance virtual keys; the gateway URL is what containers
    # target for model calls. If models_adapter_url/token are empty, the
    # model-key lifecycle is skipped (fail-soft) and containers spin up
    # without model env.
    models_adapter_url: str
    models_internal_token: str
    models_gateway_url: str

    # Model Serving integration (spec fb278c86 phase 3): instance-bound
    # serving tokens minted via the serving control plane's internal API,
    # injected as CATALYST_SERVING_URL/CATALYST_SERVING_TOKEN. Empty token =
    # lifecycle skipped (fail-soft), matching the gateway-key behaviour.
    serving_url: str
    serving_internal_token: str
    serving_gateway_url: str

    # Environment Variables — Hierarchical Injection (WS spec 2e20b90c).
    # Wrapping key for AES-256-GCM envelope encryption of env-var secrets,
    # sourced from a Helm-provisioned k8s Secret (base64/hex/raw 32 bytes).
    # Empty => secret storage is disabled and creating a type=secret var
    # fails loudly rather than storing plaintext.
    env_wrapping_key: str

    # Validation / capacity limits. These are Helm values (not code
    # constants) so operators can tune them without a rebuild.
    env_key_max_len: int          # max env key length (chars)
    env_value_max_bytes: int      # max per-value size (UTF-8 bytes)
    env_per_level_cap: int        # max rows per (scope_level, scope_ref)
    env_total_max_bytes: int      # max merged effective-set size at spin-up
    env_audit_retention_hours: int  # env-var audit-log retention

    # Forgejo admin-token client used ONLY for env-var authorization: the
    # compute service owns all authz decisions (WS spec 2e20b90c decision),
    # so it checks workspace-admin (org 'Owners' team) and project-admin
    # (repo .permissions.admin) itself. Empty admin token => those two tiers
    # deny (platform super-admin still works without Forgejo).
    forgejo_url: str
    forgejo_admin_token: str
    # Basic-auth admin credential (Forgejo refuses token auth for token
    # management): mints the short-lived read-only clone tokens Runtimes use
    # to clone private Projects (WS b4378503). Empty => no clone token.
    forgejo_admin_user: str
    forgejo_admin_password: str
    # Hosts a Project clone URL may name for a clone token to be minted: the
    # token must never travel to a foreign host (security review 2026-11-07).
    forgejo_public_host: str

    # Agent runtimes (opencode) — API awareness endpoints injected at spin-up.
    # mcp_url: the platform MCP server (mounted at /mcp on the API). Empty =>
    # derive as ``{api_internal_url}/mcp``. foundry_api_url: the Foundry
    # compute service, injected READ-ONLY for agent self-context.
    mcp_url: str
    foundry_api_url: str


def _env_int(key: str, default: int) -> int:
    raw = os.environ.get(key)
    if raw is None or raw.strip() == "":
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _env_float(key: str, default: float) -> float:
    raw = os.environ.get(key)
    if raw is None or raw.strip() == "":
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def _env_bool(key: str, default: bool) -> bool:
    raw = os.environ.get(key, "").strip().lower()
    if raw in ("1", "true", "yes", "on"):
        return True
    if raw in ("0", "false", "no", "off"):
        return False
    return default


@lru_cache(maxsize=1)
def get_compute_settings() -> ComputeSettings:
    """Resolve compute settings from environment (cached)."""
    build_registry = os.environ.get(
        "COMPUTE_BUILD_REGISTRY",
        # Where Kaniko pushes from inside a pod — uses cluster DNS since
        # ``localhost`` from a pod refers to the pod itself.
        "git.atom.splittingatom.io/catalyst-containers",
    )
    return ComputeSettings(
        ingress_domain=os.environ.get(
            "COMPUTE_INGRESS_DOMAIN",
            # Default matches the existing wildcard-atom-tls cert scope so
            # workspaces get HTTPS automatically without a new DNS-01 cert.
            "atom.splittingatom.io",
        ),
        image_registry=os.environ.get(
            "COMPUTE_IMAGE_REGISTRY",
            # What the pod spec puts in `image:` — must be a CRI-resolvable
            # registry on every node (see /etc/rancher/k3s/registries.yaml).
            "git.atom.splittingatom.io/catalyst-containers",
        ),
        build_registry=build_registry,
        kaniko_image=os.environ.get(
            "COMPUTE_KANIKO_IMAGE",
            # Maintained build of the Chainguard kaniko fork (entrypoint
            # /kaniko/executor, same CLI as upstream). Fresh installs pull
            # this directly; our k8s manifest overrides it with a
            # digest-pinned in-cluster mirror.
            "registry.gitlab.com/gitlab-ci-utils/container-images/kaniko:debug",
        ),
        kaniko_cache_enabled=_env_bool("COMPUTE_KANIKO_CACHE", True),
        kaniko_cache_repo=os.environ.get(
            "COMPUTE_KANIKO_CACHE_REPO",
            f"{build_registry}/kaniko-cache",
        ),
        workspace_namespace_prefix=os.environ.get(
            "COMPUTE_WORKSPACE_NS_PREFIX", "catalyst-ws-"
        ),
        build_namespace=os.environ.get(
            "COMPUTE_BUILD_NAMESPACE", "catalyst-compute-builds"
        ),
        system_namespace=os.environ.get(
            "COMPUTE_SYSTEM_NAMESPACE", "catalyst"
        ),
        traefik_entrypoint=os.environ.get(
            "COMPUTE_TRAEFIK_ENTRYPOINT", "websecure"
        ),
        ssh_host=os.environ.get(
            "COMPUTE_SSH_HOST", "compute1.atom.splittingatom.io"
        ),
        tls_secret_name=os.environ.get(
            "COMPUTE_TLS_SECRET_NAME", "wildcard-atom-tls"
        ),
        apps_base_domain=os.environ.get(
            "COMPUTE_APPS_BASE_DOMAIN", "app.foundry.atom.splittingatom.io"
        ),
        apps_tls_secret_name=os.environ.get(
            "COMPUTE_APPS_TLS_SECRET_NAME", "app-foundry-wildcard-tls"
        ),
        apps_allow_public=_env_bool("COMPUTE_APPS_ALLOW_PUBLIC", False),
        storage_class=os.environ.get(
            "COMPUTE_STORAGE_CLASS", "longhorn"
        ),
        default_cpus=_env_float("COMPUTE_DEFAULT_CPUS", 1.0),
        default_memory_mb=_env_int("COMPUTE_DEFAULT_MEMORY_MB", 1024),
        default_storage_gb=_env_int("COMPUTE_DEFAULT_STORAGE_GB", 5),
        max_running_per_user=_env_int("COMPUTE_MAX_RUNNING_PER_USER", 3),
        max_workspaces_per_user=_env_int("COMPUTE_MAX_WORKSPACES_PER_USER", 0),
        max_application_runtimes=_env_int("COMPUTE_MAX_APPLICATION_RUNTIMES", 5),
        max_agent_runtimes=_env_int("COMPUTE_MAX_AGENT_RUNTIMES", 5),
        max_model_runtimes=_env_int("COMPUTE_MAX_MODEL_RUNTIMES", 12),
        agent_default_timeout_seconds=_env_int("COMPUTE_AGENT_DEFAULT_TIMEOUT_SECONDS", 900),
        agent_max_timeout_seconds=_env_int("COMPUTE_AGENT_MAX_TIMEOUT_SECONDS", 86_400),
        idle_hibernate_seconds=_env_int("COMPUTE_IDLE_HIBERNATE_SECONDS", 7200),
        provisioning_deadline_seconds=_env_int(
            "COMPUTE_PROVISIONING_DEADLINE_SECONDS", 600),
        pause_max_minutes=_env_int("COMPUTE_PAUSE_MAX_MINUTES", 60),
        ns_quota_cpu=os.environ.get("COMPUTE_NS_QUOTA_CPU", "16"),
        ns_quota_memory=os.environ.get("COMPUTE_NS_QUOTA_MEMORY", "32Gi"),
        ns_quota_pods=_env_int("COMPUTE_NS_QUOTA_PODS", 10),
        ns_quota_storage=os.environ.get("COMPUTE_NS_QUOTA_STORAGE", "200Gi"),
        dry_run=_env_bool("COMPUTE_DRY_RUN", False),
        token_encryption_key=os.environ.get(
            "COMPUTE_TOKEN_ENCRYPTION_KEY", ""
        ),
        api_internal_url=os.environ.get(
            "COMPUTE_API_INTERNAL_URL", "http://api.catalyst.svc.cluster.local:8000"
        ),
        registry_pull_secret=os.environ.get(
            "COMPUTE_REGISTRY_PULL_SECRET", "forgejo-registry"
        ),
        models_adapter_url=os.environ.get(
            "MODELS_ADAPTER_URL", "http://models:8000"
        ),
        models_internal_token=os.environ.get("MODELS_INTERNAL_TOKEN", ""),
        serving_url=os.environ.get("SERVING_SERVICE_URL", "http://serving:8000"),
        serving_internal_token=os.environ.get("SERVING_INTERNAL_TOKEN", ""),
        serving_gateway_url=os.environ.get(
            "COMPUTE_SERVING_GATEWAY_URL",
            "http://catalyst-serving.catalyst.svc.cluster.local"),
        models_gateway_url=os.environ.get(
            "COMPUTE_MODELS_GATEWAY_URL",
            "http://catalyst-models.catalyst.svc.cluster.local",
        ),
        env_wrapping_key=os.environ.get("COMPUTE_ENV_WRAPPING_KEY", ""),
        env_key_max_len=_env_int("COMPUTE_ENV_KEY_MAX_LEN", 128),
        env_value_max_bytes=_env_int("COMPUTE_ENV_VALUE_MAX_BYTES", 32768),
        env_per_level_cap=_env_int("COMPUTE_ENV_PER_LEVEL_CAP", 100),
        env_total_max_bytes=_env_int("COMPUTE_ENV_TOTAL_MAX_BYTES", 1048576),
        env_audit_retention_hours=_env_int(
            "COMPUTE_ENV_AUDIT_RETENTION_HOURS", 720
        ),
        forgejo_url=os.environ.get(
            "FORGEJO_URL", "http://forgejo-http.catalyst.svc.cluster.local:3000"
        ),
        forgejo_admin_token=os.environ.get("FORGEJO_ADMIN_TOKEN", ""),
        forgejo_admin_user=os.environ.get("FORGEJO_ADMIN_USER", ""),
        forgejo_admin_password=os.environ.get("FORGEJO_ADMIN_PASSWORD", ""),
        forgejo_public_host=os.environ.get("FORGEJO_PUBLIC_HOST", "git.atom.splittingatom.io"),
        mcp_url=os.environ.get("COMPUTE_MCP_URL", ""),
        foundry_api_url=os.environ.get(
            "COMPUTE_FOUNDRY_API_URL",
            "http://compute.catalyst.svc.cluster.local:8000",
        ),
    )


def reset_compute_settings_cache() -> None:
    """Test helper: drop cached settings."""
    get_compute_settings.cache_clear()
